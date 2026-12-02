"""Preprocess PMSM logs for a NanoEdge AI model of the temperature rise.

Second preprocessing, next to ``preprocess_logs_ewma.py``. The first one trains
the model on the absolute D6T temperature with the DS18B20 ambient
temperature as an input. NanoEdge AI scales each input by a narrow quantile
range and may square it, so the model extrapolates badly as soon as the room
leaves the ambient range seen during training.

This script removes the ambient temperature from the inputs and changes the
target:

* target (first column): ``delta_t_c = d6t_temp_c - ds18b20_temp_c``, the
  temperature rise caused by the motor losses;
* features: the 50 electrical features of the embedded vector (the 55-feature
  vector of ``preprocess_logs_ewma.py`` without its first five DS18B20
  columns), computed with exactly the same code;
* the firmware, built with ``APP_NEAI_TARGET = APP_NEAI_TARGET_DELTA``, feeds those 50
  features to the model and outputs ``ds18b20_temp_c + delta_t_c``.

Rows without a finite D6T or DS18B20 temperature are dropped after the EWMAs
are computed, as the board computes them on every sample. Output files keep
the input file names in ``pretraitement/logs_processed_delta`` together with
``feature_order_delta.txt``. Paths can be given on the command line, in a YAML
file (``-c``), or through ``PMSM_DELTA_*`` environment variables.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import configargparse
import numpy as np
import pandas as pd

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import preprocess_logs_ewma as base  # noqa: E402  (same EWMA code as the 55-feature model)

PROJECT_ROOT = SCRIPT_DIR.parent
INPUT_DIR = base.INPUT_DIR
OUTPUT_DIR = SCRIPT_DIR / "logs_processed_delta"
INPUT_PATTERN = base.INPUT_PATTERN
FEATURE_ORDER_FILE_NAME = "feature_order_delta.txt"

TARGET_COLUMN = "delta_t_c"
D6T_COLUMN = base.TARGET_COLUMN
AMBIENT_COLUMN = "ds18b20_temp_c"
TIME_COLUMN = base.TIME_COLUMN

# Ambient block of the 55-feature vector: raw value + one EWMA per span. It is
# first in the embedded vector, so the firmware skips it with an offset.
AMBIENT_FEATURE_COUNT = 1 + len(base.REFERENCE_SPANS)
DELTA_FEATURE_COUNT = len(base.EWM_COLUMNS) * (1 + len(base.REFERENCE_SPANS)) - AMBIENT_FEATURE_COUNT

# Below this ambient spread the training set only covers one room condition.
NARROW_AMBIENT_SPREAD_C = 4.0


def path_from_arg(value):
    path = Path(os.path.expandvars(str(value))).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def parse_args(argv=None):
    parser = configargparse.ArgParser(
        description=(
            "Preprocess PMSM logs for a NanoEdge AI model of the temperature rise "
            "(D6T - ambient) from the 50 electrical EWMA features."
        ),
        config_file_parser_class=configargparse.YAMLConfigFileParser,
    )
    parser.add_argument("-c", "--config", is_config_file=True, help="Optional YAML configuration file.")
    parser.add_argument(
        "--input-dir", type=path_from_arg, default=INPUT_DIR, env_var="PMSM_DELTA_INPUT_DIR",
        help="Directory containing raw dashboard CSV files.",
    )
    parser.add_argument(
        "--output-dir", type=path_from_arg, default=OUTPUT_DIR, env_var="PMSM_DELTA_OUTPUT_DIR",
        help="Output directory for the preprocessed CSV files.",
    )
    parser.add_argument(
        "--pattern", default=INPUT_PATTERN, env_var="PMSM_DELTA_PATTERN",
        help="Glob pattern of the CSV files to process in input-dir.",
    )
    parser.add_argument(
        "--frequency-hz", type=float, default=None,
        help="Set the acquisition rate instead of deriving it from stm32_time_ms.",
    )
    parser.add_argument(
        "--header", dest="write_header", action="store_true", default=False,
        help="Write column names (leave off for NanoEdge AI).",
    )
    parser.add_argument(
        "--include-time", dest="include_time_ms", action="store_true", default=False,
        help="Keep stm32_time_ms right after the target.",
    )
    parser.add_argument(
        "--include-temperatures", dest="include_temperatures", action="store_true", default=False,
        help=(
            "Append d6t_temp_c and ds18b20_temp_c after the 50 features, for analysis "
            "only (never import these files into NanoEdge AI)."
        ),
    )
    args = parser.parse_args(argv)
    args.input_dir = path_from_arg(args.input_dir)
    args.output_dir = path_from_arg(args.output_dir)
    return args


def delta_feature_columns(spans):
    """The 50 model inputs: the 55-feature contract without its ambient block."""
    columns = base.model_feature_columns(spans)
    ambient_block = columns[:AMBIENT_FEATURE_COUNT]
    if not all(name.startswith(AMBIENT_COLUMN) for name in ambient_block):
        raise RuntimeError(
            f"The first {AMBIENT_FEATURE_COUNT} features are no longer the ambient block: "
            f"{ambient_block}; update AppAiModel_SelectInputs in app_ai_model.c."
        )
    delta_columns = columns[AMBIENT_FEATURE_COUNT:]
    if any(name.startswith(AMBIENT_COLUMN) for name in delta_columns):
        raise RuntimeError("An ambient feature remains among the delta model inputs.")
    return delta_columns


def output_columns(spans, include_time_ms=False, include_temperatures=False):
    columns = [TARGET_COLUMN]
    if include_time_ms:
        columns.append(TIME_COLUMN)
    columns.extend(delta_feature_columns(spans))
    if include_temperatures:
        # After the features so their positions do not change.
        columns.extend([D6T_COLUMN, AMBIENT_COLUMN])
    return columns


def process_file(
    csv_file,
    output_dir,
    write_header=False,
    include_time_ms=False,
    forced_frequency_hz=None,
    include_temperatures=False,
):
    """Write the delta file for one log and return its summary."""
    print(f"Processing {csv_file.name}")

    df = pd.read_csv(csv_file, sep=";", keep_default_na=False)
    base.require_columns(df, [TIME_COLUMN] + base.INPUT_COLUMNS, csv_file)

    for column in [TIME_COLUMN, D6T_COLUMN] + base.FEATURE_INPUT_COLUMNS:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    frequency_hz = base.detect_acquisition_frequency_hz(df, forced_frequency_hz)
    spans = base.scaled_spans(frequency_hz)
    print(f"  Frequency: {frequency_hz:.3f} Hz | EWMA spans: {', '.join(map(str, spans))}")

    base.add_physical_features(df)
    df = pd.concat([df, base.build_ewma_features(df, spans)], axis=1)

    features = delta_feature_columns(spans)
    sanitize = features + ([TIME_COLUMN] if include_time_ms else [])
    # Same rule as the board: an invalid feature becomes 0.
    df[sanitize] = df[sanitize].replace([np.inf, -np.inf], np.nan).fillna(0.0)

    d6t = df[D6T_COLUMN].replace([np.inf, -np.inf], np.nan)
    ambient = df[AMBIENT_COLUMN].replace([np.inf, -np.inf], np.nan)
    df[TARGET_COLUMN] = d6t - ambient

    # EWMAs cover every sample; only rows with both temperatures are kept.
    valid = np.isfinite(df[TARGET_COLUMN])
    dropped = int((~valid).sum())
    if dropped:
        print(f"  Rows dropped (missing D6T or ambient temperature): {dropped}")

    df_out = df.loc[valid, output_columns(spans, include_time_ms, include_temperatures)]
    assert not df_out[features].isna().any().any()

    output_file = output_dir / csv_file.name
    df_out.to_csv(output_file, sep=";", index=False, header=write_header, float_format="%.6f")

    kept_ambient = ambient[valid]
    summary = {
        "file": csv_file.name,
        "rows": int(valid.sum()),
        "spans": spans,
        "ambient_min": float(kept_ambient.min()) if len(kept_ambient) else float("nan"),
        "ambient_max": float(kept_ambient.max()) if len(kept_ambient) else float("nan"),
        "delta_min": float(df_out[TARGET_COLUMN].min()) if len(df_out) else float("nan"),
        "delta_max": float(df_out[TARGET_COLUMN].max()) if len(df_out) else float("nan"),
    }
    print(
        f"  Rows: {summary['rows']} | ambient {summary['ambient_min']:.2f}–"
        f"{summary['ambient_max']:.2f} °C | delta_t {summary['delta_min']:+.2f}–"
        f"{summary['delta_max']:+.2f} °C"
    )
    return summary


def write_feature_order(output_dir, spans):
    path = output_dir / FEATURE_ORDER_FILE_NAME
    path.write_text("\n".join(delta_feature_columns(spans)) + "\n", encoding="utf-8")
    return path


def print_summary(summaries):
    valid = [s for s in summaries if s["rows"] > 0]
    if not valid:
        print("No usable row.")
        return
    rows = sum(s["rows"] for s in valid)
    ambient_min = min(s["ambient_min"] for s in valid)
    ambient_max = max(s["ambient_max"] for s in valid)
    print(
        f"\n{len(valid)} file(s), {rows} rows, {DELTA_FEATURE_COUNT} features | "
        f"ambient covered: {ambient_min:.2f}–{ambient_max:.2f} °C"
    )
    if ambient_max - ambient_min < NARROW_AMBIENT_SPREAD_C:
        print(
            "  Note: the logs cover a narrow ambient range. The delta model does not take "
            "the ambient temperature as input, but logs at other room temperatures "
            "still check that the temperature rise does not depend on it."
        )
    spans = {tuple(s["spans"]) for s in valid}
    if len(spans) > 1:
        print(
            f"  Warning: the files use different EWMA spans {sorted(spans)}; the firmware "
            "uses one set: record every log at the same rate."
        )


def main(argv=None):
    args = parse_args(argv)
    input_dir = base.require_input_directory(args.input_dir)
    output_dir = base.prepare_output_directory(args.output_dir)

    if not args.pattern.strip():
        raise ValueError("The CSV file pattern cannot be empty.")
    csv_files = sorted(input_dir.glob(args.pattern))
    if not csv_files:
        raise FileNotFoundError(f"No file found in {input_dir} matching {args.pattern!r}")

    summaries = [
        process_file(
            csv_file,
            output_dir,
            write_header=args.write_header,
            include_time_ms=args.include_time_ms,
            forced_frequency_hz=args.frequency_hz,
            include_temperatures=args.include_temperatures,
        )
        for csv_file in csv_files
    ]
    feature_order = write_feature_order(output_dir, summaries[0]["spans"])
    print_summary(summaries)
    print(f"Feature order: {feature_order}")
    print("Done.")


if __name__ == "__main__":
    main()
