"""Preprocess PMSM logs for a NanoEdge AI model of the motor temperature rise.

Third preprocessing, after ``preprocess_logs_ewma.py`` (absolute D6T, 55
features) and ``preprocess_logs_delta.py`` (D6T - DS18B20, 50 features). It
fixes the two faults these models showed in validation:

* **Ambient reference.** The DS18B20 follows the air within a minute, the
  motor within tens of minutes. Adding the raw ambient to the predicted rise
  makes the prediction jump with every change of the room or of the warm air
  around the bench, while the motor lags. The target is therefore the rise
  above a *lagged* ambient:
  ``rise_t_c = d6t_temp_c - ambient_ref_c`` with
  ``ambient_ref_c = EWMA(ds18b20_temp_c, span 31800 at 10 Hz, tau ~ 26 min)``,
  an EWMA the firmware already computes (``ds18b20_temp_c_ewma_31800``). On
  the sister Shinano bench, the leave-one-log-out error went from 0.43 to
  0.37 degC with span 31800 instead of the 14-minute span 16800.
* **Inputs.** Only the EWMAs (4 spans) of five loss-related signals are kept:
  ``motor_uq_v``, ``motor_speed_mech_rpm``, ``i_s``, ``S_el`` and ``i_s2``
  (``i_s ** 2``, proportional to the copper losses), 20 features. ``motor_id_a``
  (Id reference 0 A, ``APP_ID_TARGET_A``: its EWMAs are offset noise that the
  z-score turns into a strong input), ``motor_ud_v``, the redundant products
  and every instantaneous value (no thermal meaning at 10 Hz) are left out.

Rows are written every ``--output-period-s`` (1 s by default) after the EWMAs
are computed on every 10 Hz sample, so NanoEdge AI does not receive ten
near-identical rows per second. Rows without a finite D6T or DS18B20
temperature are dropped, as the firmware gives no prediction for them.

``--evaluate`` fits a Ridge regression (z-score, as the NanoEdge export) in
leave-one-log-out: each log is predicted by a model trained on the others.
This is the error to expect on a new session, unlike the NanoEdge AI score,
which mixes rows of the same session between training and test.

The firmware, built with ``APP_NEAI_TARGET = APP_NEAI_TARGET_THERMAL``, feeds
the same 20 features to the model and outputs ``ambient_ref_c + rise_t_c``.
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

import preprocess_logs_ewma as base  # noqa: E402  (same EWMA definition as the firmware)

PROJECT_ROOT = SCRIPT_DIR.parent
INPUT_DIR = base.INPUT_DIR
OUTPUT_DIR = SCRIPT_DIR / "logs_processed_thermal"
INPUT_PATTERN = base.INPUT_PATTERN
FEATURE_ORDER_FILE_NAME = "feature_order_thermal.txt"

TARGET_COLUMN = "rise_t_c"
D6T_COLUMN = base.TARGET_COLUMN
AMBIENT_COLUMN = "ds18b20_temp_c"
AMBIENT_REF_COLUMN = "ambient_ref_c"
TIME_COLUMN = base.TIME_COLUMN
LOAD_SETPOINT_COLUMN = base.LOAD_SETPOINT_COLUMN
SPEED_COLUMN = "motor_speed_mech_rpm"

# Copper-loss proxy, the only signal not in the 55-feature vector. The firmware
# appends it as the twelfth signal of its EWMA preprocessing.
I_S2_COLUMN = "i_s2"

# Model inputs: the 4 EWMAs of each signal, in this order (firmware table
# app_ai_model_thermal_signals in app_ai_model.c).
MODEL_SIGNALS = ["motor_uq_v", SPEED_COLUMN, "i_s", "S_el", I_S2_COLUMN]

# ambient_ref_c is the EWMA of ds18b20_temp_c with the third span (31800 at
# 10 Hz, time constant about 26 min). Keep APP_AI_MODEL_AMBIENT_REF_SPAN_INDEX
# in app_ai_model.h equal to it.
AMBIENT_REF_SPAN_INDEX = 2

DEFAULT_OUTPUT_PERIOD_S = 1.0
DEFAULT_RIDGE_ALPHA = 100.0

# Above this D6T - DS18B20 at the first valid row, the motor was still warm
# when the log started, while the EWMAs start from the first sample. A cold
# motor reads about 2 degC below the DS18B20 (sensor offset): not a warm start.
WARM_START_RISE_C = 2.0
# A motor running faster than this counts as started.
RUNNING_SPEED_RPM = 100.0
MIN_LOGS_FOR_EVALUATION = 2


def path_from_arg(value):
    path = Path(os.path.expandvars(str(value))).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def parse_args(argv=None):
    parser = configargparse.ArgParser(
        description=(
            "Preprocess PMSM logs for a NanoEdge AI model of the temperature rise "
            "above the lagged ambient (D6T - EWMA ambient) from 20 loss-related EWMAs."
        ),
        config_file_parser_class=configargparse.YAMLConfigFileParser,
    )
    parser.add_argument("-c", "--config", is_config_file=True, help="Optional YAML configuration file.")
    parser.add_argument(
        "--input-dir", type=path_from_arg, default=INPUT_DIR, env_var="PMSM_THERMAL_INPUT_DIR",
        help="Directory containing raw dashboard CSV files.",
    )
    parser.add_argument(
        "--output-dir", type=path_from_arg, default=OUTPUT_DIR, env_var="PMSM_THERMAL_OUTPUT_DIR",
        help="Output directory for the preprocessed CSV files.",
    )
    parser.add_argument(
        "--pattern", default=INPUT_PATTERN, env_var="PMSM_THERMAL_PATTERN",
        help="Glob pattern of the CSV files to process in input-dir.",
    )
    parser.add_argument(
        "--frequency-hz", type=float, default=None,
        help="Set the acquisition rate instead of deriving it from stm32_time_ms.",
    )
    parser.add_argument(
        "--output-period-s", type=float, default=DEFAULT_OUTPUT_PERIOD_S,
        help="Write one row every this many seconds (0: every sample). Default: 1 s.",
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
            "Append d6t_temp_c, ds18b20_temp_c and ambient_ref_c after the 20 features, "
            "for analysis only (never import these files into NanoEdge AI)."
        ),
    )
    parser.add_argument(
        "--evaluate", action="store_true", default=False,
        help="Print the leave-one-log-out error of a Ridge model on the processed rows.",
    )
    parser.add_argument(
        "--ridge-alpha", type=float, default=DEFAULT_RIDGE_ALPHA,
        help="Ridge penalty used by --evaluate (on z-scored features).",
    )
    args = parser.parse_args(argv)
    args.input_dir = path_from_arg(args.input_dir)
    args.output_dir = path_from_arg(args.output_dir)
    if args.output_period_s < 0.0:
        parser.error("--output-period-s must be positive or zero")
    if args.ridge_alpha < 0.0:
        parser.error("--ridge-alpha must be positive or zero")
    return args


def ewma_name(column, span):
    return f"{column}_ewma_{span}"


def ambient_ref_span(spans):
    return spans[AMBIENT_REF_SPAN_INDEX]


def thermal_feature_columns(spans):
    """The 20 model inputs: the EWMAs of each model signal, signal by signal."""
    return [ewma_name(column, span) for column in MODEL_SIGNALS for span in spans]


def output_columns(spans, include_time_ms=False, include_temperatures=False):
    columns = [TARGET_COLUMN]
    if include_time_ms:
        columns.append(TIME_COLUMN)
    columns.extend(thermal_feature_columns(spans))
    if include_temperatures:
        # After the features so their positions do not change.
        columns.extend([D6T_COLUMN, AMBIENT_COLUMN, AMBIENT_REF_COLUMN])
    return columns


def output_step(frequency_hz, output_period_s):
    """Number of acquisition samples between two written rows."""
    if output_period_s <= 0.0:
        return 1
    return max(1, int(round(output_period_s * frequency_hz)))


def build_thermal_frame(df, spans):
    """Add i_s2, the EWMAs of the model signals, and ambient_ref_c to ``df``.

    ``df`` holds the numeric raw columns. EWMAs use the definition of
    ``preprocess_logs_ewma.py`` (``adjust=False``, every sample), which the
    firmware reproduces.
    """
    base.add_physical_features(df)
    df[I_S2_COLUMN] = df["i_s"] ** 2
    features = {
        ewma_name(column, span): df[column].ewm(span=span, adjust=False).mean()
        for column in MODEL_SIGNALS
        for span in spans
    }
    features[AMBIENT_REF_COLUMN] = (
        df[AMBIENT_COLUMN].ewm(span=ambient_ref_span(spans), adjust=False).mean()
    )
    return pd.concat([df, pd.DataFrame(features, index=df.index)], axis=1)


def count_motor_starts(speed_rpm):
    running = (speed_rpm.fillna(0.0).abs() > RUNNING_SPEED_RPM).to_numpy()
    if running.size == 0:
        return 0
    return int(running[0]) + int(np.count_nonzero(running[1:] & ~running[:-1]))


def running_stats(df):
    """Mean speed, load and i_s while the motor runs, for the coverage summary."""
    running = df[SPEED_COLUMN].abs() > RUNNING_SPEED_RPM
    stats = {
        "running_s": float("nan"),
        "rpm_mean": float("nan"),
        "rpm_std": float("nan"),
        "load_mean": float("nan"),
        "load_std": float("nan"),
        "i_s_mean": float("nan"),
    }
    if not running.any():
        return stats
    stats["rpm_mean"] = float(df.loc[running, SPEED_COLUMN].mean())
    stats["rpm_std"] = float(df.loc[running, SPEED_COLUMN].std())
    stats["i_s_mean"] = float(df.loc[running, "i_s"].mean())
    if LOAD_SETPOINT_COLUMN in df.columns:
        load = pd.to_numeric(df.loc[running, LOAD_SETPOINT_COLUMN], errors="coerce")
        stats["load_mean"] = float(load.mean())
        stats["load_std"] = float(load.std())
    return stats


def process_file(
    csv_file,
    output_dir,
    write_header=False,
    include_time_ms=False,
    forced_frequency_hz=None,
    include_temperatures=False,
    output_period_s=DEFAULT_OUTPUT_PERIOD_S,
):
    """Write the thermal file for one log and return its summary and kept rows."""
    print(f"Processing {csv_file.name}")

    df = pd.read_csv(csv_file, sep=";", keep_default_na=False)
    base.require_columns(df, [TIME_COLUMN] + base.INPUT_COLUMNS, csv_file)

    numeric = [TIME_COLUMN, D6T_COLUMN] + base.FEATURE_INPUT_COLUMNS
    if LOAD_SETPOINT_COLUMN in df.columns:
        numeric.append(LOAD_SETPOINT_COLUMN)
    for column in numeric:
        df[column] = pd.to_numeric(df[column], errors="coerce")

    frequency_hz = base.detect_acquisition_frequency_hz(df, forced_frequency_hz)
    spans = base.scaled_spans(frequency_hz)
    step = output_step(frequency_hz, output_period_s)
    print(
        f"  Frequency: {frequency_hz:.3f} Hz | EWMA spans: {', '.join(map(str, spans))} | "
        f"ambient_ref span {ambient_ref_span(spans)} | one row every {step} sample(s)"
    )

    df = build_thermal_frame(df, spans)

    features = thermal_feature_columns(spans)
    sanitize = features + ([TIME_COLUMN] if include_time_ms else [])
    # Same rule as the board: an invalid feature becomes 0.
    df[sanitize] = df[sanitize].replace([np.inf, -np.inf], np.nan).fillna(0.0)

    d6t = df[D6T_COLUMN].replace([np.inf, -np.inf], np.nan)
    ambient = df[AMBIENT_COLUMN].replace([np.inf, -np.inf], np.nan)
    ambient_ref = df[AMBIENT_REF_COLUMN].replace([np.inf, -np.inf], np.nan)
    df[TARGET_COLUMN] = d6t - ambient_ref

    # The firmware gives no prediction without a fresh D6T and ambient reading.
    valid = np.isfinite(d6t) & np.isfinite(ambient) & np.isfinite(df[TARGET_COLUMN])
    dropped = int((~valid).sum())
    if dropped:
        print(f"  Rows dropped (missing D6T or DS18B20 temperature): {dropped}")

    # EWMAs cover every sample; only one row per output period is written.
    on_grid = pd.Series(np.arange(len(df)) % step == 0, index=df.index)
    kept = valid & on_grid

    df_out = df.loc[kept, output_columns(spans, include_time_ms, include_temperatures)]
    assert not df_out[features].isna().any().any()

    output_file = output_dir / csv_file.name
    df_out.to_csv(output_file, sep=";", index=False, header=write_header, float_format="%.6f")

    duration_s = float((df[TIME_COLUMN].max() - df[TIME_COLUMN].min()) / 1000.0)
    first_valid = df.index[valid]
    initial_rise = (
        float(d6t[first_valid[0]] - ambient[first_valid[0]]) if len(first_valid) else float("nan")
    )
    summary = {
        "file": csv_file.name,
        "rows": int(kept.sum()),
        "duration_s": duration_s,
        "spans": spans,
        "starts": count_motor_starts(df[SPEED_COLUMN]),
        "initial_rise": initial_rise,
        "ambient_min": float(ambient[valid].min()) if valid.any() else float("nan"),
        "ambient_max": float(ambient[valid].max()) if valid.any() else float("nan"),
        "rise_min": float(df_out[TARGET_COLUMN].min()) if len(df_out) else float("nan"),
        "rise_max": float(df_out[TARGET_COLUMN].max()) if len(df_out) else float("nan"),
        **running_stats(df),
    }
    print(
        f"  Rows: {summary['rows']} | {duration_s / 60.0:.0f} min | {summary['starts']} start(s) | "
        f"ambient {summary['ambient_min']:.2f}–{summary['ambient_max']:.2f} °C | "
        f"rise {summary['rise_min']:+.2f}–{summary['rise_max']:+.2f} °C"
    )
    if np.isfinite(initial_rise) and initial_rise > WARM_START_RISE_C:
        print(
            f"  Warning: D6T - DS18B20 = {initial_rise:+.2f} °C at the first row: the motor "
            "was not at room temperature when the log started, but the EWMAs start from "
            "the first sample. Start each log with a cold motor; record warm restarts "
            "inside a log that is already running."
        )

    evaluation_rows = df.loc[kept, features + [TARGET_COLUMN, D6T_COLUMN, AMBIENT_REF_COLUMN]]
    return summary, evaluation_rows


def write_feature_order(output_dir, spans):
    path = output_dir / FEATURE_ORDER_FILE_NAME
    path.write_text("\n".join(thermal_feature_columns(spans)) + "\n", encoding="utf-8")
    return path


def print_summary(summaries):
    valid = [s for s in summaries if s["rows"] > 0]
    if not valid:
        print("No usable row.")
        return
    rows = sum(s["rows"] for s in valid)
    print(
        f"\n{len(valid)} file(s), {rows} rows, {len(thermal_feature_columns(valid[0]['spans']))} features"
    )
    print("  Coverage while the motor runs:")
    print(f"    {'file':<28} {'min':>5} {'starts':>6} {'rpm':>11} {'load A':>11} {'i_s A':>6} {'ambient °C':>12}")
    for s in valid:
        print(
            f"    {s['file']:<28} {s['duration_s'] / 60.0:5.0f} {s['starts']:6d} "
            f"{s['rpm_mean']:6.0f}±{s['rpm_std']:<4.0f} {s['load_mean']:5.2f}±{s['load_std']:<5.2f} "
            f"{s['i_s_mean']:6.2f} {s['ambient_min']:5.1f}–{s['ambient_max']:<5.1f}"
        )
    spans = {tuple(s["spans"]) for s in valid}
    if len(spans) > 1:
        print(
            f"  Warning: the files use different EWMA spans {sorted(spans)}; the firmware "
            "uses one set: record every log at the same rate."
        )


def ridge_fit(features, target, alpha):
    """Ridge regression on z-scored features; returns a predict function."""
    mean = features.mean(axis=0)
    std = features.std(axis=0)
    std[std < 1e-12] = 1.0
    scaled = (features - mean) / std
    offset = target.mean()
    weights = np.linalg.solve(
        scaled.T @ scaled + alpha * np.eye(scaled.shape[1]),
        scaled.T @ (target - offset),
    )
    return lambda new: offset + ((new - mean) / std) @ weights


def evaluate_leave_one_log_out(rows_by_file, features, alpha=DEFAULT_RIDGE_ALPHA):
    """Error on the absolute D6T of each log predicted by a model fitted on the others."""
    names = [name for name, rows in rows_by_file if len(rows)]
    frames = [rows for _, rows in rows_by_file if len(rows)]
    if len(frames) < MIN_LOGS_FOR_EVALUATION:
        print(f"\nEvaluation skipped: at least {MIN_LOGS_FOR_EVALUATION} logs with rows are needed.")
        return []

    results = []
    for index, held_out in enumerate(frames):
        train = pd.concat([frame for j, frame in enumerate(frames) if j != index])
        model = ridge_fit(
            train[features].to_numpy(), train[TARGET_COLUMN].to_numpy(), alpha
        )
        predicted = held_out[AMBIENT_REF_COLUMN].to_numpy() + model(held_out[features].to_numpy())
        error = predicted - held_out[D6T_COLUMN].to_numpy()
        results.append({
            "file": names[index],
            "mae": float(np.mean(np.abs(error))),
            "bias": float(np.mean(error)),
            "max": float(np.max(np.abs(error))),
        })

    print(f"\nLeave-one-log-out Ridge (alpha {alpha:g}, z-score), error on D6T in °C:")
    print(f"    {'held-out log':<28} {'MAE':>6} {'bias':>7} {'max':>6}")
    for r in results:
        print(f"    {r['file']:<28} {r['mae']:6.2f} {r['bias']:+7.2f} {r['max']:6.2f}")
    print(f"    {'mean':<28} {np.mean([r['mae'] for r in results]):6.2f}")
    print(
        "  Each log is predicted by a model that never saw it: expect this error on a new "
        "session, not the NanoEdge AI score."
    )
    return results


def main(argv=None):
    args = parse_args(argv)
    input_dir = base.require_input_directory(args.input_dir)
    output_dir = base.prepare_output_directory(args.output_dir)

    if not args.pattern.strip():
        raise ValueError("The CSV file pattern cannot be empty.")
    csv_files = sorted(input_dir.glob(args.pattern))
    if not csv_files:
        raise FileNotFoundError(f"No file found in {input_dir} matching {args.pattern!r}")

    summaries = []
    rows_by_file = []
    for csv_file in csv_files:
        summary, rows = process_file(
            csv_file,
            output_dir,
            write_header=args.write_header,
            include_time_ms=args.include_time_ms,
            forced_frequency_hz=args.frequency_hz,
            include_temperatures=args.include_temperatures,
            output_period_s=args.output_period_s,
        )
        summaries.append(summary)
        rows_by_file.append((csv_file.name, rows))

    spans = summaries[0]["spans"]
    feature_order = write_feature_order(output_dir, spans)
    print_summary(summaries)
    if args.evaluate:
        if len({tuple(s["spans"]) for s in summaries}) > 1:
            print("\nEvaluation skipped: the logs use different EWMA spans.")
        else:
            evaluate_leave_one_log_out(rows_by_file, thermal_feature_columns(spans), args.ridge_alpha)
    print(f"Feature order: {feature_order}")
    print("Done.")


if __name__ == "__main__":
    main()
