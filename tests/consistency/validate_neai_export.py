"""Check that a NanoEdge AI export is structurally compatible with the firmware."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
FIRMWARE_ROOT = PROJECT_ROOT / "firmware_validation"
MODEL_DIR = FIRMWARE_ROOT / "AI_Model"
APP_CONFIG = FIRMWARE_ROOT / "Inc" / "app_config.h"
PREPROCESS_FEATURE_COUNT = 55
# ds18b20_temp_c and its 4 EWMAs, skipped by the rise model (APP_NEAI_TARGET_DELTA).
AMBIENT_FEATURE_COUNT = 5
AMBIENT_COLUMN = "ds18b20_temp_c"
DELTA_FEATURE_ORDER = "feature_order_delta.txt"
THERMAL_FEATURE_ORDER = "feature_order_thermal.txt"
# Spans of the firmware (10 Hz), used to name the thermal inputs.
FIRMWARE_FREQUENCY_HZ = 10.0

TARGET_ABSOLUTE = 0
TARGET_DELTA = 1
TARGET_THERMAL = 2
TARGET_NAMES = {
    TARGET_ABSOLUTE: "absolute D6T (APP_NEAI_TARGET_ABSOLUTE)",
    TARGET_DELTA: "rise D6T - DS18B20 (APP_NEAI_TARGET_DELTA)",
    TARGET_THERMAL: "rise D6T - EWMA DS18B20 (APP_NEAI_TARGET_THERMAL)",
}

if str(PROJECT_ROOT / "pretraitement") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "pretraitement"))

import preprocess_logs_ewma as ewma  # noqa: E402
import preprocess_logs_thermal as thermal  # noqa: E402


def selected_target() -> int:
    """Value of APP_NEAI_TARGET in app_config.h (a number or a target macro)."""
    text = APP_CONFIG.read_text(encoding="utf-8")
    match = re.search(r"^#define\s+APP_NEAI_TARGET\s+(\w+)\s*$", text, re.MULTILINE)
    if match is None:
        raise AssertionError("APP_NEAI_TARGET missing from app_config.h")
    value = match.group(1)
    macros = {"APP_NEAI_TARGET_ABSOLUTE": 0, "APP_NEAI_TARGET_DELTA": 1, "APP_NEAI_TARGET_THERMAL": 2}
    target = macros[value] if value in macros else int(value.rstrip("uU"), 0)
    if target not in TARGET_NAMES:
        raise AssertionError(f"APP_NEAI_TARGET = {value} is not a known target")
    return target


def read_lines(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def header_define(header: str, name: str) -> str:
    match = re.search(rf"^#define\s+{re.escape(name)}\s+(.+?)\s*$", header, re.MULTILINE)
    if match is None:
        raise AssertionError(f"Macro {name} missing from NanoEdgeAI.h")
    return match.group(1).strip().strip('"')


def required_order_file(name: str, source_dir: str, target: int) -> list[str]:
    path = MODEL_DIR / name
    if not path.is_file():
        raise FileNotFoundError(
            f"{TARGET_NAMES[target]} needs AI_Model/{name} (copy it from pretraitement/{source_dir})"
        )
    return read_lines(path)


def model_feature_order(target: int, preprocess_order: list[str]) -> list[str]:
    """Input order of the selected model, checked against the preprocessing scripts."""
    if target == TARGET_ABSOLUTE:
        return preprocess_order

    if target == TARGET_DELTA:
        # The preprocessing vector without its DS18B20 block, in the order of
        # pretraitement/preprocess_logs_delta.py.
        order = required_order_file(DELTA_FEATURE_ORDER, "logs_processed_delta", target)
        assert all(name.startswith(AMBIENT_COLUMN) for name in preprocess_order[:AMBIENT_FEATURE_COUNT])
        assert order == preprocess_order[AMBIENT_FEATURE_COUNT:], (
            f"{DELTA_FEATURE_ORDER} does not match feature_order.txt without its DS18B20 block"
        )
        return order

    order = required_order_file(THERMAL_FEATURE_ORDER, "logs_processed_thermal", target)
    expected = thermal.thermal_feature_columns(ewma.scaled_spans(FIRMWARE_FREQUENCY_HZ))
    assert order == expected, (
        f"{THERMAL_FEATURE_ORDER} does not match preprocess_logs_thermal.py at 10 Hz: {expected}"
    )
    return order


def main() -> None:
    library = MODEL_DIR / "libneai.a"
    header_path = MODEL_DIR / "NanoEdgeAI.h"
    metadata_path = MODEL_DIR / "metadata.json"
    feature_order_path = MODEL_DIR / "feature_order.txt"

    required = [library, header_path, metadata_path, feature_order_path]
    missing = [str(path.relative_to(FIRMWARE_ROOT)) for path in required if not path.is_file()]
    if missing:
        raise FileNotFoundError("Missing model files: " + ", ".join(missing))

    target = selected_target()
    preprocess_order = read_lines(feature_order_path)
    assert len(preprocess_order) == PREPROCESS_FEATURE_COUNT
    model_order = model_feature_order(target, preprocess_order)
    expected_count = len(model_order)

    header = header_path.read_text(encoding="utf-8")
    metadata = load_json(metadata_path)

    neai_id = header_define(header, "NEAI_ID")
    signal_length = int(header_define(header, "NEAI_INPUT_SIGNAL_LENGTH"), 0)
    axis_count = int(header_define(header, "NEAI_INPUT_AXIS_NUMBER"), 0)

    assert metadata["algorithm_type"] == "regression"
    assert metadata["mcu_type"] == "cortex-m4"
    assert metadata["compilation_flags"]["float_abi"] == "hard"
    assert metadata["library_id"] == neai_id
    mode = TARGET_NAMES[target]
    if metadata["data"]["nb_cols"] != expected_count or axis_count != expected_count:
        raise AssertionError(
            f"The library takes {axis_count} features but app_config.h selects the {mode} "
            f"model ({expected_count} features): check APP_NEAI_TARGET"
        )
    assert signal_length == 1

    library_bytes = library.read_bytes()
    for symbol in (b"neai_extrapolation_init", b"neai_extrapolation"):
        assert symbol in library_bytes, f"Symbol {symbol.decode()} missing from libneai.a"

    validate_ridge_artifacts(metadata, axis_count)

    print(
        f"Export NanoEdge compatible: id={neai_id}, "
        f"input={signal_length}x{axis_count} ({mode}), model={metadata['mcu_type']}/hard-float."
    )


# Statistics each normalization method of the NanoEdge Ridge export carries.
NORMALIZE_STATS = {
    "zscore": ("mean_val", "std_val"),
    "robust": ("q_low_val", "q_high_val"),
    "minmax": ("min_val", "max_val"),
}

# Below this Ridge penalty an export extrapolated badly (sister Shinano bench,
# alpha 0.0018: 3.5 degC off at a speed outside its training range).
LOW_RIDGE_ALPHA = 0.1


def warn_low_ridge_alpha(metadata: dict) -> None:
    match = re.search(r"'alpha'\s*:\s*([0-9.eE+-]+)", metadata.get("compilation_str", ""))
    if match is not None and float(match.group(1)) < LOW_RIDGE_ALPHA:
        print(
            f"WARNING: Ridge alpha {float(match.group(1)):.4g} < {LOW_RIDGE_ALPHA}: almost no "
            "regularization; replay the export on a log kept out of the training before flashing."
        )


def validate_ridge_artifacts(metadata: dict, axis_count: int) -> None:
    if re.search(r"'name'\s*:\s*'RIDGE'", metadata.get("compilation_str", "")) is None:
        return

    model_path = MODEL_DIR / "artifacts" / "ridge_model_params.json"
    preprocessing_path = MODEL_DIR / "artifacts" / "ridge_preprocessing_params.json"

    if not model_path.is_file() or not preprocessing_path.is_file():
        raise FileNotFoundError("Missing Ridge artifacts in AI_Model/artifacts")

    warn_low_ridge_alpha(metadata)
    model = load_json(model_path)
    preprocessing = load_json(preprocessing_path)
    steps = [(name, params) for step in preprocessing for name, params in step.items()]
    if not steps:
        raise AssertionError("Empty Ridge preprocessing chain")

    # The Ridge input size depends on the exported chain (for example,
    # quadratic_expansion doubles it); the last step's output gives it.
    final_dimension = steps[-1][1]["output_dimension"]
    expected_input_size = final_dimension["n_features"] * final_dimension["n_channels"]

    assert model["signal_len"] == 1
    assert model["dimension"] == axis_count
    assert final_dimension["n_channels"] == axis_count
    assert model["input_size"] == expected_input_size
    assert len(model["weights"]) == model["input_size"]
    assert len(model["intercepts"]) == model["num_targets"] == 1

    normalize_steps = [params for name, params in steps if name == "normalize"]
    if len(normalize_steps) != 1:
        raise AssertionError("The Ridge chain must contain exactly one normalize step")
    normalize = normalize_steps[0]
    method = normalize["method"]
    if method not in NORMALIZE_STATS:
        raise AssertionError(f"Unknown Ridge normalization {method!r}")
    stats = normalize["context"]["stats"]
    for key in NORMALIZE_STATS[method]:
        assert len(stats[key][0]) == axis_count, f"{method} statistic {key} has the wrong size"


if __name__ == "__main__":
    main()
