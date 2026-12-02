"""Compare the embedded preprocessing (float32 signals, double EWMA state) with pandas.

Checks the 55-feature contract of ``preprocess_logs_ewma.py`` and the 20
features plus ambient reference of ``preprocess_logs_thermal.py``, and that the
firmware signal order and thermal input table match the Python scripts.
"""

from __future__ import annotations

import argparse
import importlib.util
import math
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[2]
REFERENCE_SCRIPT = PROJECT_ROOT / "pretraitement" / "preprocess_logs_ewma.py"
FIRMWARE_ROOT = PROJECT_ROOT / "firmware_validation"
FEATURE_ORDER_FILE = FIRMWARE_ROOT / "AI_Model" / "feature_order.txt"
PREPROCESS_HEADER = FIRMWARE_ROOT / "Inc" / "preprocess_ewma.h"
AI_MODEL_HEADER = FIRMWARE_ROOT / "Inc" / "app_ai_model.h"
AI_MODEL_SOURCE = FIRMWARE_ROOT / "STM32CubeIDE" / "Application" / "User" / "app_ai_model.c"
DEFAULT_LOGS = PROJECT_ROOT / "datalogging" / "logs"
# Covers float32 signals and output rounding; the EWMA state itself is double.
MAX_SCALED_RELATIVE_ERROR = 1.0e-6


if str(PROJECT_ROOT / "pretraitement") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "pretraitement"))

import preprocess_logs_thermal as thermal  # noqa: E402


def load_reference_module():
    spec = importlib.util.spec_from_file_location("preprocess_logs_ewma", REFERENCE_SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {REFERENCE_SCRIPT}")

    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def firmware_feature_names() -> list[str]:
    return [
        line.strip()
        for line in FEATURE_ORDER_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def float32_signals(frame: pd.DataFrame, reference) -> list[np.ndarray]:
    base = {
        column: pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=np.float32)
        for column in reference.FEATURE_INPUT_COLUMNS
    }

    with np.errstate(over="ignore", invalid="ignore"):
        u_s = np.sqrt(
            np.float32(base["motor_ud_v"] * base["motor_ud_v"])
            + np.float32(base["motor_uq_v"] * base["motor_uq_v"])
        )
        i_s = np.sqrt(
            np.float32(base["motor_id_a"] * base["motor_id_a"])
            + np.float32(base["motor_iq_a"] * base["motor_iq_a"])
        )
        apparent_power = np.float32(np.float32(1.5) * u_s * i_s)
        speed_current = np.float32(base["motor_speed_mech_rpm"] * i_s)
        speed_power = np.float32(base["motor_speed_mech_rpm"] * apparent_power)
        i_s2 = np.float32(i_s * i_s)

    return [
        *(base[column] for column in reference.FEATURE_INPUT_COLUMNS),
        u_s,
        i_s,
        apparent_power,
        speed_current,
        speed_power,
        i_s2,
    ]


def simulate_embedded(frame: pd.DataFrame, spans: list[int], reference) -> np.ndarray:
    output_columns: list[np.ndarray] = []

    for values in float32_signals(frame, reference):
        output_columns.append(
            np.nan_to_num(values, nan=0.0, posinf=0.0, neginf=0.0)
        )

        for span in spans:
            # Python floats are IEEE doubles, like the firmware's EWMA state.
            alpha = 2.0 / (span + 1.0)
            old_weight_factor = 1.0 - alpha
            mean = 0.0
            old_weight = 0.0
            initialized = False
            result = np.empty(values.size, dtype=np.float32)

            for index, value in enumerate(values.tolist()):
                value_is_valid = math.isfinite(value)

                if initialized:
                    old_weight *= old_weight_factor

                    if value_is_valid:
                        if mean != value:
                            mean = (old_weight * mean + alpha * value) / (old_weight + alpha)
                        old_weight = 1.0
                elif value_is_valid:
                    mean = value
                    old_weight = 1.0
                    initialized = True

                result[index] = mean if initialized else 0.0

            output_columns.append(result)

    return np.column_stack(output_columns).astype(np.float64)


def firmware_signal_names(reference) -> list[str]:
    """Signals of the firmware vector: the 55-feature contract, then i_s2."""
    return reference.EWM_COLUMNS + [thermal.I_S2_COLUMN]


def firmware_index(reference, signal: str, span_index: int) -> int:
    """Column of the EWMA number span_index of signal (PREPROCESS_EWMA_INDEX)."""
    names = [name.lower() for name in firmware_signal_names(reference)]
    return names.index(signal.lower()) * (1 + len(reference.REFERENCE_SPANS)) + 1 + span_index


def c_identifiers(text: str, pattern: str) -> list[str]:
    match = re.search(pattern, text, re.DOTALL)
    if match is None:
        raise AssertionError(f"Pattern not found: {pattern}")
    return re.findall(r"PREPROCESS_EWMA_SIGNAL_(\w+)", match.group(1))


def validate_firmware_tables(reference) -> None:
    """The C signal enum and thermal table follow the Python column names."""
    signals = c_identifiers(
        PREPROCESS_HEADER.read_text(encoding="utf-8"),
        r"typedef enum\s*\{(.*?)\}\s*PreprocessEwmaSignal_t;",
    )
    if signals[-1] != "COUNT":
        raise AssertionError("PREPROCESS_EWMA_SIGNAL_COUNT must close the signal enum")
    expected = [name.lower() for name in firmware_signal_names(reference)]
    if [name.lower() for name in signals[:-1]] != expected:
        raise AssertionError(f"Firmware signal order {signals[:-1]} differs from {expected}")

    table = c_identifiers(
        AI_MODEL_SOURCE.read_text(encoding="utf-8"),
        r"app_ai_model_thermal_signals\[[^\]]*\]\s*=\s*\{(.*?)\};",
    )
    if [name.lower() for name in table] != [name.lower() for name in thermal.MODEL_SIGNALS]:
        raise AssertionError(
            f"app_ai_model_thermal_signals {table} differs from MODEL_SIGNALS {thermal.MODEL_SIGNALS}"
        )

    match = re.search(
        r"^#define\s+APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX\s+(\d+)U?\s*$",
        AI_MODEL_HEADER.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if match is None or int(match.group(1)) != thermal.AMBIENT_REF_SPAN_INDEX:
        raise AssertionError("APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX differs from AMBIENT_REF_SPAN_INDEX")


def thermal_reference(frame: pd.DataFrame, spans: list[int], reference) -> tuple[list[str], np.ndarray]:
    work = frame.copy()
    for column in reference.FEATURE_INPUT_COLUMNS:
        work[column] = pd.to_numeric(work[column], errors="coerce")
    work = thermal.build_thermal_frame(work, spans)
    names = thermal.thermal_feature_columns(spans) + [thermal.AMBIENT_REF_COLUMN]
    values = work[names].replace([np.inf, -np.inf], np.nan).fillna(0.0).to_numpy(dtype=np.float64)
    return names, values


def thermal_firmware_columns(reference) -> list[int]:
    """Firmware columns of the 20 thermal inputs, then of the ambient reference."""
    columns = [
        firmware_index(reference, signal, span_index)
        for signal in thermal.MODEL_SIGNALS
        for span_index in range(len(reference.REFERENCE_SPANS))
    ]
    columns.append(firmware_index(reference, thermal.AMBIENT_COLUMN, thermal.AMBIENT_REF_SPAN_INDEX))
    return columns


def scaled_error(actual: np.ndarray, expected: np.ndarray) -> np.ndarray:
    return np.abs(actual - expected) / np.maximum(np.abs(expected), 1.0)


def pandas_reference(frame: pd.DataFrame, spans: list[int], reference) -> tuple[list[str], np.ndarray]:
    work = frame.copy()
    for column in reference.FEATURE_INPUT_COLUMNS:
        work[column] = pd.to_numeric(work[column], errors="coerce")

    reference.add_physical_features(work)
    ewma = reference.build_ewma_features(work, spans)
    work = pd.concat([work, ewma], axis=1)
    names = reference.output_columns(spans, include_time_ms=False)[1:]
    values = (
        work[names]
        .replace([np.inf, -np.inf], np.nan)
        .fillna(0.0)
        .to_numpy(dtype=np.float64)
    )
    return names, values


def validate_file(csv_file: Path, reference) -> dict[str, float | int | str]:
    frame = pd.read_csv(csv_file, sep=";", keep_default_na=False)
    frequency_hz = reference.detect_acquisition_frequency_hz(frame)
    spans = reference.scaled_spans(frequency_hz)

    if spans != [6600, 16800, 31800, 47400]:
        raise AssertionError(f"{csv_file.name}: unexpected spans {spans}")

    names, expected = pandas_reference(frame, spans, reference)
    if firmware_feature_names() != names:
        raise AssertionError("Firmware feature order differs from the Python script")

    firmware = simulate_embedded(frame, spans, reference)
    actual = firmware[:, : len(names)]
    absolute_error = np.abs(actual - expected)
    scaled_relative_error = scaled_error(actual, expected)
    maximum_error = float(np.max(scaled_relative_error))

    if maximum_error > MAX_SCALED_RELATIVE_ERROR:
        row, column = np.unravel_index(np.argmax(scaled_relative_error), expected.shape)
        raise AssertionError(
            f"{csv_file.name}: error {maximum_error:.6g} on "
            f"{names[column]} at row {row}"
        )

    thermal_names, thermal_expected = thermal_reference(frame, spans, reference)
    thermal_actual = firmware[:, thermal_firmware_columns(reference)]
    thermal_error = scaled_error(thermal_actual, thermal_expected)
    thermal_maximum = float(np.max(thermal_error))
    if thermal_maximum > MAX_SCALED_RELATIVE_ERROR:
        row, column = np.unravel_index(np.argmax(thermal_error), thermal_expected.shape)
        raise AssertionError(
            f"{csv_file.name}: thermal error {thermal_maximum:.6g} on "
            f"{thermal_names[column]} at row {row}"
        )

    return {
        "file": csv_file.name,
        "rows": len(frame),
        "frequency_hz": frequency_hz,
        "max_absolute_error": float(np.max(absolute_error)),
        "max_scaled_relative_error": maximum_error,
        "thermal_max_scaled_relative_error": thermal_maximum,
    }


def write_synthetic_log(directory: Path, reference) -> Path:
    """10 Hz log in the DeWalt bench ranges, with empty cells."""
    rows = 3000
    rng = np.random.default_rng(1234)
    time_ms = np.arange(rows, dtype=np.float64) * 100.0
    frame = pd.DataFrame({
        reference.TIME_COLUMN: time_ms,
        reference.TARGET_COLUMN: 25.0 + 35.0 * (1.0 - np.exp(-time_ms / 120000.0)),
        "ds18b20_temp_c": 25.0 + 1.5 * np.sin(time_ms / 600000.0),
        "motor_ud_v": rng.uniform(-4.0, 4.0, rows),
        "motor_uq_v": rng.uniform(2.0, 16.0, rows),
        "motor_speed_mech_rpm": rng.uniform(3000.0, 4000.0, rows),
        "motor_id_a": rng.uniform(-0.3, 0.3, rows),
        "motor_iq_a": rng.uniform(4.0, 12.0, rows),
    })
    for column in reference.FEATURE_INPUT_COLUMNS:
        frame.loc[rng.choice(rows, 30, replace=False), column] = np.nan
    path = directory / "daq_log_synthetic.csv"
    frame.to_csv(path, sep=";", index=False)
    return path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--logs",
        type=Path,
        default=DEFAULT_LOGS,
        help="Directory containing reference daq_log_*.csv files.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    reference = load_reference_module()
    validate_firmware_tables(reference)
    csv_files = sorted(args.logs.resolve().glob("daq_log_*.csv"))
    temporary = None
    if not csv_files:
        # No log at hand: still check the algorithm on a synthetic log.
        temporary = tempfile.TemporaryDirectory()
        csv_files = [write_synthetic_log(Path(temporary.name), reference)]
        print(f"No log in {args.logs}; using a synthetic 10 Hz log.")

    for csv_file in csv_files:
        result = validate_file(csv_file, reference)
        print(
            "{file}: rows={rows}, frequency={frequency_hz:.6f} Hz, "
            "max_abs={max_absolute_error:.6g}, "
            "max_scaled_rel={max_scaled_relative_error:.6g}, "
            "thermal_max_scaled_rel={thermal_max_scaled_relative_error:.6g}".format(**result)
        )

    if temporary is not None:
        temporary.cleanup()
    print("Parity validation passed.")


if __name__ == "__main__":
    main()
