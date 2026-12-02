"""Build the NanoEdge AI validation report for one or more test sessions.

Reads the CSV files written by ``validation/test/temperature_validation_gui.py``
(``validation_ia_YYYYMMDD_HHMMSS_microseconds.csv``) and writes, for each
session, a folder ``validation/outputs/<session>/`` containing:

* ``validation_ia_report.png`` / ``.pdf``: one-page figure (KPIs, measured vs
  predicted temperature, signed error, rolling MAE, load setpoint, parity
  plot, error distribution, error classes, MAE per temperature band);
* ``metrics.json``: every number shown on the figure.

Usage (from the repository root)::

    python validation/plot_validation_ia.py              # latest session
    python validation/plot_validation_ia.py --all        # every session
    python validation/plot_validation_ia.py path/to/validation_ia_xxx.csv
    python validation/plot_validation_ia.py --window 120 --out other_folder
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LogNorm  # noqa: E402
from matplotlib.gridspec import GridSpec  # noqa: E402

VALIDATION_DIR = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = VALIDATION_DIR / "outputs"
CSV_PATTERN = "validation_ia_*.csv"
SESSION_RE = re.compile(r"validation_ia_(\d{8})_(\d{6})")
FAULT_RE = re.compile(r"_fault_(\d{6})\.txt$")

REQUIRED_COLUMNS = (
    "elapsed_s",
    "d6t_temp_c",
    "predicted_temp_c",
    "signed_error_c",
    "absolute_error_c",
    "cumulative_mae_c",
    "load_setpoint_a",
)

# TB-200S brake command: 0.05 A while stopped and during launch, 0.10-0.25 A
# once the profile runs. Above this value the motor is counted as running.
LOAD_RUNNING_THRESHOLD_A = 0.075

# Error classes used by the validation GUI (absolute error, deg C).
ERROR_CLASSES = (
    ("Excellent", "< 1.0 °C", 0.0, 1.0, "#0aac23"),
    ("Good", "1.0–2.0 °C", 1.0, 2.0, "#257de0"),
    ("Needs attention", "2.0–3.0 °C", 2.0, 3.0, "#fbb315"),
    ("High error", "> 3.0 °C", 3.0, np.inf, "#dc3c3d"),
)

# Colors (validated reference palette, light mode).
C_MEASURED = "#257de0"  # categorical slot 1
C_PREDICTED = "#f47230"  # categorical slot 2
C_TEXT = "#191919"
C_TEXT_2 = "#666666"
C_GRID = "#e6e6e6"
C_RAW = "#c4c4c4"
C_TREND = "#1b64be"
C_RUNNING = "#f1f1f1"
C_FAULT = "#dc3c3d"
SEQ_CMAP = matplotlib.colors.LinearSegmentedColormap.from_list(
    "seq_blue", ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]
)

plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 9.5,
        "axes.edgecolor": "#bdbdbd",
        "axes.labelcolor": C_TEXT_2,
        "axes.titlesize": 11,
        "axes.titleweight": "bold",
        "axes.titlecolor": C_TEXT,
        "axes.titlelocation": "left",
        "axes.titlepad": 8,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": C_GRID,
        "grid.linewidth": 0.7,
        "xtick.color": C_TEXT_2,
        "ytick.color": C_TEXT_2,
        "legend.frameon": False,
        "savefig.facecolor": "white",
    }
)


# --------------------------------------------------------------------------- data


def load_session(csv_path: Path) -> pd.DataFrame:
    """Read a validation CSV and add a uniform time axis."""
    df = pd.read_csv(csv_path, sep=";")
    missing = [c for c in REQUIRED_COLUMNS[:3] if c not in df.columns]
    if missing:
        raise ValueError(f"{csv_path.name}: missing columns {missing}")
    if "load_setpoint_a" not in df.columns:
        df["load_setpoint_a"] = np.nan
    df = df.dropna(subset=["d6t_temp_c", "predicted_temp_c"]).reset_index(drop=True)
    if df.empty:
        raise ValueError(f"{csv_path.name}: no valid sample")
    # Recompute errors from the two temperatures so the report never depends on
    # the GUI's own arithmetic.
    df["signed_error_c"] = df["predicted_temp_c"] - df["d6t_temp_c"]
    df["absolute_error_c"] = df["signed_error_c"].abs()
    df["cumulative_mae_c"] = df["absolute_error_c"].expanding().mean()

    # The GUI timestamps samples when a serial batch is read, so elapsed_s
    # advances in steps. Samples arrive at a fixed rate: spread them evenly
    # between the first and last timestamp.
    duration = float(df["elapsed_s"].iloc[-1] - df["elapsed_s"].iloc[0])
    n = len(df)
    if duration > 0 and n > 1:
        df["time_s"] = np.linspace(0.0, duration, n)
        sample_rate = (n - 1) / duration
    else:
        df["time_s"] = np.arange(n, dtype=float)
        sample_rate = float("nan")
    df.attrs["sample_rate_hz"] = sample_rate
    df.attrs["duration_s"] = duration
    return df


def session_start(csv_path: Path) -> datetime | None:
    match = SESSION_RE.search(csv_path.name)
    if not match:
        return None
    return datetime.strptime("".join(match.groups()), "%Y%m%d%H%M%S")


def fault_times(csv_path: Path, start: datetime | None) -> list[float]:
    """Elapsed times (s) of the fault reports saved next to the session CSV."""
    if start is None:
        return []
    times = []
    for report in csv_path.parent.glob(f"{csv_path.stem}_fault_*.txt"):
        match = FAULT_RE.search(report.name)
        if not match:
            continue
        hms = datetime.strptime(match.group(1), "%H%M%S").time()
        elapsed = (datetime.combine(start.date(), hms) - start).total_seconds()
        if elapsed < 0:  # session crossed midnight
            elapsed += 86400
        times.append(elapsed)
    return sorted(times)


def running_spans(time_s: np.ndarray, load: np.ndarray) -> list[tuple[float, float]]:
    """Time intervals where the brake command shows a running profile."""
    running = np.nan_to_num(load, nan=0.0) > LOAD_RUNNING_THRESHOLD_A
    if not running.any():
        return []
    edges = np.flatnonzero(np.diff(running.astype(int)))
    starts = list(edges[~running[edges]] + 1)
    ends = list(edges[running[edges]] + 1)
    if running[0]:
        starts.insert(0, 0)
    if running[-1]:
        ends.append(len(running) - 1)
    return [(time_s[s], time_s[min(e, len(time_s) - 1)]) for s, e in zip(starts, ends)]


def compute_metrics(df: pd.DataFrame, window_s: float) -> dict:
    err = df["signed_error_c"].to_numpy()
    abs_err = np.abs(err)
    measured = df["d6t_temp_c"].to_numpy()
    predicted = df["predicted_temp_c"].to_numpy()
    load = df["load_setpoint_a"].to_numpy()
    has_load = bool(np.isfinite(load).any())
    running = np.nan_to_num(load, nan=0.0) > LOAD_RUNNING_THRESHOLD_A

    ss_res = float(np.sum(err**2))
    ss_tot = float(np.sum((measured - measured.mean()) ** 2))

    def mae(mask: np.ndarray) -> float | None:
        return float(abs_err[mask].mean()) if mask.any() else None

    classes = {}
    for name, _, low, high, _ in ERROR_CLASSES:
        classes[name] = float(np.mean((abs_err >= low) & (abs_err < high)) * 100)

    bands = temperature_bands(measured, abs_err)

    return {
        "samples": int(len(df)),
        "duration_s": round(df.attrs["duration_s"], 3),
        "sample_rate_hz": round(df.attrs["sample_rate_hz"], 3),
        "rolling_window_s": window_s,
        "mae_c": float(abs_err.mean()),
        "rmse_c": float(np.sqrt(np.mean(err**2))),
        "bias_c": float(err.mean()),
        "error_std_c": float(err.std()),
        "p95_abs_error_c": float(np.percentile(abs_err, 95)),
        "max_abs_error_c": float(abs_err.max()),
        "r2": float(1 - ss_res / ss_tot) if ss_tot > 0 else None,
        "within_0_5_c_pct": float(np.mean(abs_err < 0.5) * 100),
        "within_1_0_c_pct": float(np.mean(abs_err < 1.0) * 100),
        "measured_range_c": [float(measured.min()), float(measured.max())],
        "predicted_range_c": [float(predicted.min()), float(predicted.max())],
        "has_load_data": has_load,
        "running_share_pct": float(running.mean() * 100) if has_load else None,
        "mae_motor_running_c": mae(running) if has_load else None,
        "mae_motor_stopped_c": mae(~running) if has_load else None,
        "error_classes_pct": classes,
        "mae_per_temperature_band": bands,
    }


def temperature_bands(measured: np.ndarray, abs_err: np.ndarray, width: float = 5.0) -> list[dict]:
    low = np.floor(measured.min() / width) * width
    high = np.ceil(measured.max() / width) * width
    if high <= low:
        high = low + width
    edges = np.arange(low, high + width / 2, width)
    bands = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        mask = (measured >= lo) & (measured < hi if hi < edges[-1] else measured <= hi)
        if mask.sum() == 0:
            continue
        bands.append(
            {
                "band_c": [float(lo), float(hi)],
                "samples": int(mask.sum()),
                "mae_c": float(abs_err[mask].mean()),
            }
        )
    return bands


# -------------------------------------------------------------------------- figure


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h} h {m:02d} min" if h else f"{m} min {s:02d} s"


def time_axis(seconds: np.ndarray, duration: float) -> tuple[np.ndarray, str, float]:
    if duration >= 2 * 3600:
        return seconds / 3600, "Elapsed time (h)", 3600
    if duration >= 120:
        return seconds / 60, "Elapsed time (min)", 60
    return seconds, "Elapsed time (s)", 1


def draw_kpis(ax, metrics: dict) -> None:
    ax.axis("off")
    tiles = [
        ("MAE", f"{metrics['mae_c']:.2f} °C"),
        ("RMSE", f"{metrics['rmse_c']:.2f} °C"),
        ("Bias (pred − D6T)", f"{metrics['bias_c']:+.2f} °C"),
        ("Max |error|", f"{metrics['max_abs_error_c']:.2f} °C"),
        ("|error| < 1 °C", f"{metrics['within_1_0_c_pct']:.1f} %"),
        ("R²", f"{metrics['r2']:.3f}" if metrics["r2"] is not None else "n/a"),
    ]
    if metrics["has_load_data"]:
        run = metrics["mae_motor_running_c"]
        stop = metrics["mae_motor_stopped_c"]
        tiles.append(("MAE motor running", f"{run:.2f} °C" if run is not None else "n/a"))
        tiles.append(("MAE motor stopped", f"{stop:.2f} °C" if stop is not None else "n/a"))
    n = len(tiles)
    gap = 0.012
    width = (1 - gap * (n - 1)) / n
    for i, (label, value) in enumerate(tiles):
        x = i * (width + gap)
        ax.add_patch(
            matplotlib.patches.FancyBboxPatch(
                (x, 0.05), width, 0.9,
                boxstyle="round,pad=0,rounding_size=0.04",
                transform=ax.transAxes, facecolor="#f6f7f9", edgecolor="#e3e5e8", lw=0.8,
            )
        )
        ax.text(x + width / 2, 0.66, label, transform=ax.transAxes, ha="center",
                va="center", fontsize=9, color=C_TEXT_2)
        ax.text(x + width / 2, 0.32, value, transform=ax.transAxes, ha="center",
                va="center", fontsize=15, fontweight="bold", color=C_TEXT)


def shade_running(ax, spans, scale, faults) -> None:
    for start, end in spans:
        ax.axvspan(start / scale, end / scale, color=C_RUNNING, lw=0, zorder=0)
    for t in faults:
        ax.axvline(t / scale, color=C_FAULT, lw=1.2, ls=(0, (4, 2)), zorder=4)


def rolling(series: pd.Series, samples: int) -> pd.Series:
    return series.rolling(samples, center=True, min_periods=max(1, samples // 4)).mean()


def build_figure(csv_path: Path, df: pd.DataFrame, metrics: dict, window_s: float):
    start = session_start(csv_path)
    faults = fault_times(csv_path, start)
    duration = df.attrs["duration_s"]
    t, t_label, scale = time_axis(df["time_s"].to_numpy(), duration)
    spans = running_spans(df["time_s"].to_numpy(), df["load_setpoint_a"].to_numpy())
    rate = df.attrs["sample_rate_hz"]
    win = max(1, int(round(window_s * rate))) if np.isfinite(rate) else 1

    fig = plt.figure(figsize=(16, 20))
    gs = GridSpec(
        6, 3, figure=fig,
        height_ratios=[0.55, 2.4, 1.5, 1.3, 1.0, 2.6],
        hspace=0.42, wspace=0.26, left=0.055, right=0.95, top=0.925, bottom=0.045,
    )

    started = start.strftime("%Y-%m-%d %H:%M:%S") if start else "unknown start"
    fig.text(0.055, 0.972, "NanoEdge AI temperature model – on-board validation",
             fontsize=19, fontweight="bold", color=C_TEXT)
    fig.text(
        0.055, 0.952,
        f"Session {csv_path.stem}  ·  started {started}  ·  {fmt_duration(duration)}"
        f"  ·  {metrics['samples']:,} samples at {rate:.1f} Hz"
        f"  ·  D6T (measured) vs STM32 NanoEdge AI prediction",
        fontsize=10.5, color=C_TEXT_2,
    )

    draw_kpis(fig.add_subplot(gs[0, :]), metrics)

    # 1. Temperatures -----------------------------------------------------------
    ax_t = fig.add_subplot(gs[1, :])
    shade_running(ax_t, spans, scale, faults)
    ax_t.plot(t, df["d6t_temp_c"], color=C_MEASURED, lw=1.6, label="Measured (D6T)")
    ax_t.plot(t, df["predicted_temp_c"], color=C_PREDICTED, lw=1.6, label="Predicted (NanoEdge AI)")
    ax_t.set_title("Measured vs predicted motor temperature")
    ax_t.set_ylabel("Temperature (°C)")
    handles, labels = ax_t.get_legend_handles_labels()
    handles.append(matplotlib.patches.Patch(
        color=C_RUNNING, label=f"Motor running (load > {LOAD_RUNNING_THRESHOLD_A:g} A)"))
    if faults:
        handles.append(matplotlib.lines.Line2D([], [], color=C_FAULT, ls="--", label="Motor fault"))
    ax_t.legend(handles=handles, loc="upper left", ncol=len(handles), fontsize=9.5)
    for col, color in (("d6t_temp_c", C_MEASURED), ("predicted_temp_c", C_PREDICTED)):
        ax_t.annotate(
            f"{df[col].iloc[-1]:.1f} °C", xy=(t[-1], df[col].iloc[-1]),
            xytext=(6, 0), textcoords="offset points", va="center", fontsize=9,
            color=C_TEXT, annotation_clip=False,
        )
        ax_t.plot(t[-1], df[col].iloc[-1], "o", ms=5, color=color, mec="white", mew=1.5)

    # 2. Signed error -------------------------------------------------------------
    ax_e = fig.add_subplot(gs[2, :], sharex=ax_t)
    shade_running(ax_e, spans, scale, faults)
    ax_e.plot(t, df["signed_error_c"], color=C_RAW, lw=0.6, label="Per sample")
    ax_e.plot(t, rolling(df["signed_error_c"], win), color=C_TREND, lw=2,
              label=f"{window_s:g} s rolling mean")
    for level, style in ((0.5, (0, (2, 2))), (1.0, (0, (6, 3)))):
        for sign in (1, -1):
            ax_e.axhline(sign * level, color="#8a8a8a", lw=0.9, ls=style, zorder=1)
        ax_e.text(1.002, level, f"±{level:g} °C", transform=ax_e.get_yaxis_transform(),
                  va="center", fontsize=8.5, color=C_TEXT_2)
    ax_e.axhline(0, color="#8a8a8a", lw=0.8)
    lim = max(1.6, float(np.percentile(np.abs(df["signed_error_c"]), 99.9)) * 1.1)
    ax_e.set_ylim(-lim, lim)
    ax_e.set_title("Signed error (prediction − D6T): above 0 = model over-estimates")
    ax_e.set_ylabel("Error (°C)")
    ax_e.legend(loc="upper left", ncol=2, fontsize=9.5)

    # 3. Absolute error --------------------------------------------------------
    ax_a = fig.add_subplot(gs[3, :], sharex=ax_t)
    shade_running(ax_a, spans, scale, faults)
    ax_a.plot(t, rolling(df["absolute_error_c"], win), color=C_TREND, lw=1.8,
              label=f"{window_s:g} s rolling MAE")
    ax_a.plot(t, df["cumulative_mae_c"], color=C_TEXT, lw=1.6, ls=(0, (5, 2)),
              label="Cumulative MAE")
    ax_a.set_ylim(bottom=0)
    ax_a.set_title("Mean absolute error over time")
    ax_a.set_ylabel("MAE (°C)")
    ax_a.legend(loc="upper left", ncol=2, fontsize=9.5)
    ax_a.annotate(f"{metrics['mae_c']:.2f} °C", xy=(t[-1], df["cumulative_mae_c"].iloc[-1]),
                  xytext=(6, 0), textcoords="offset points", va="center", fontsize=9,
                  color=C_TEXT, annotation_clip=False)

    # 4. Load setpoint ------------------------------------------------------------
    ax_l = fig.add_subplot(gs[4, :], sharex=ax_t)
    shade_running(ax_l, spans, scale, faults)
    if metrics["has_load_data"]:
        load = df["load_setpoint_a"].to_numpy()
        ax_l.fill_between(t, 0, load, step="post", color="#d9d9d9", lw=0)
        ax_l.step(t, load, where="post", color="#555555", lw=1.0)
        ax_l.set_ylim(0, max(0.27, float(np.nanmax(load)) * 1.07))
    else:
        ax_l.text(0.5, 0.5, "No load setpoint in this session (two-field frames)",
                  transform=ax_l.transAxes, ha="center", va="center", color=C_TEXT_2)
    ax_l.set_title("TB-200S brake setpoint (0.05 A = motor stopped or launching)")
    ax_l.set_ylabel("Brake (A)")
    ax_l.set_xlabel(t_label)
    ax_l.set_xlim(t[0], t[-1])
    for ax in (ax_t, ax_e, ax_a):
        plt.setp(ax.get_xticklabels(), visible=False)

    # 5. Parity plot ------------------------------------------------------------
    ax_p = fig.add_subplot(gs[5, 0])
    lo = float(min(df["d6t_temp_c"].min(), df["predicted_temp_c"].min())) - 0.5
    hi = float(max(df["d6t_temp_c"].max(), df["predicted_temp_c"].max())) + 0.5
    hb = ax_p.hexbin(df["d6t_temp_c"], df["predicted_temp_c"], gridsize=60,
                     extent=(lo, hi, lo, hi), cmap=SEQ_CMAP, norm=LogNorm(), mincnt=1, lw=0)
    ax_p.plot([lo, hi], [lo, hi], color=C_TEXT, lw=1.2, label="Ideal (y = x)")
    ax_p.fill_between([lo, hi], [lo - 1, hi - 1], [lo + 1, hi + 1], color="#9c9c9c",
                      alpha=0.15, lw=0, label="±1 °C")
    ax_p.set_xlim(lo, hi)
    ax_p.set_ylim(lo, hi)
    ax_p.set_aspect("equal")
    ax_p.set_title("Predicted vs measured")
    ax_p.set_xlabel("Measured D6T temperature (°C)")
    ax_p.set_ylabel("Predicted temperature (°C)")
    ax_p.legend(loc="upper left", fontsize=9)
    cbar = fig.colorbar(hb, ax=ax_p, fraction=0.046, pad=0.03)
    cbar.set_label("Samples per cell", color=C_TEXT_2)
    cbar.outline.set_visible(False)
    ax_p.text(0.97, 0.04, f"R² = {metrics['r2']:.3f}" if metrics["r2"] is not None else "",
              transform=ax_p.transAxes, ha="right", fontsize=10, color=C_TEXT)

    # 6. Error distribution -----------------------------------------------------
    ax_h = fig.add_subplot(gs[5, 1])
    err = df["signed_error_c"].to_numpy()
    edge = max(1.6, float(np.ceil(np.abs(err).max() * 10) / 10))
    bins = np.arange(-edge, edge + 1e-9, 0.1)
    counts, edges = np.histogram(err, bins=bins)
    centers = (edges[:-1] + edges[1:]) / 2
    share = counts / counts.sum() * 100
    colors = [next(c[4] for c in ERROR_CLASSES if c[2] <= abs(x) < c[3]) for x in centers]
    ax_h.bar(centers, share, width=0.1 - 0.012, color=colors, lw=0)
    ax_h.axvline(metrics["bias_c"], color=C_TEXT, lw=1.2, ls=(0, (5, 2)))
    ax_h.text(metrics["bias_c"], share.max() * 1.04, f" bias {metrics['bias_c']:+.2f} °C",
              fontsize=9, color=C_TEXT, ha="left" if metrics["bias_c"] < 0 else "right")
    ax_h.set_ylim(0, share.max() * 1.15)
    ax_h.set_title("Error distribution")
    ax_h.set_xlabel("Signed error, prediction − D6T (°C)")
    ax_h.set_ylabel("Share of samples (%)")
    ax_h.grid(axis="x", visible=False)

    # 7. Error classes + MAE per temperature band -------------------------------
    sub = gs[5, 2].subgridspec(2, 1, height_ratios=[1, 2.2], hspace=0.75)
    ax_c = fig.add_subplot(sub[0])
    left = 0.0
    for name, rng, _, _, color in ERROR_CLASSES:
        value = metrics["error_classes_pct"][name]
        if value <= 0:
            continue
        ax_c.barh(0, value, left=left, color=color, height=0.6, edgecolor="white", lw=2)
        if value >= 10:
            ax_c.text(left + value / 2, 0, f"{value:.0f} %", ha="center", va="center",
                      fontsize=9.5, color="white" if color != "#fbb315" else C_TEXT,
                      fontweight="bold")
        left += value
    ax_c.set_xlim(0, 100)
    ax_c.set_ylim(-0.5, 0.5)
    ax_c.axis("off")
    ax_c.set_title("Samples per error class (|error|)")
    ax_c.legend(
        handles=[matplotlib.patches.Patch(color=c[4],
                 label=f"{c[0]} {c[1]}: {metrics['error_classes_pct'][c[0]]:.1f} %")
                 for c in ERROR_CLASSES],
        loc="upper center", bbox_to_anchor=(0.5, -0.05), ncol=2, fontsize=8.5,
        handlelength=1, columnspacing=1.2,
    )

    ax_b = fig.add_subplot(sub[1])
    bands = metrics["mae_per_temperature_band"]
    labels = [f"{b['band_c'][0]:.0f}–{b['band_c'][1]:.0f}\nn={b['samples']:,}" for b in bands]
    values = [b["mae_c"] for b in bands]
    x = np.arange(len(bands))
    ax_b.bar(x, values, width=0.7, color=C_TREND, lw=0)
    for xi, b in zip(x, bands):
        ax_b.text(xi, b["mae_c"], f"{b['mae_c']:.2f}", ha="center", va="bottom",
                  fontsize=8.5, color=C_TEXT)
    ax_b.set_xticks(x, labels)
    ax_b.tick_params(axis="x", labelsize=7.5)
    ax_b.set_ylim(0, max(values) * 1.2 if values else 1)
    ax_b.set_title("MAE per measured temperature band")
    ax_b.set_xlabel("D6T temperature band (°C) and sample count")
    ax_b.set_ylabel("MAE (°C)")
    ax_b.grid(axis="x", visible=False)

    fig.text(
        0.055, 0.012,
        "Errors are recomputed from the logged temperatures. Time axis: samples spread evenly "
        "over the session (the GUI timestamps serial batches). Grey bands = motor running. "
        f"Generated by validation/plot_validation_ia.py on {datetime.now():%Y-%m-%d %H:%M}.",
        fontsize=8.5, color=C_TEXT_2,
    )
    return fig


# ---------------------------------------------------------------------------- main


def process(csv_path: Path, out_root: Path, window_s: float) -> Path:
    df = load_session(csv_path)
    metrics = compute_metrics(df, window_s)
    out_dir = out_root / csv_path.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    fig = build_figure(csv_path, df, metrics, window_s)
    fig.savefig(out_dir / "validation_ia_report.png", dpi=150)
    fig.savefig(out_dir / "validation_ia_report.pdf")
    plt.close(fig)
    metrics["source_csv"] = csv_path.name
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return out_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("csv", nargs="*", type=Path, help="session CSV file(s); default: latest")
    parser.add_argument("--all", action="store_true", help="process every session in validation/")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="output root folder")
    parser.add_argument("--window", type=float, default=60.0,
                        help="rolling window in seconds (default: 60)")
    args = parser.parse_args(argv)

    if args.csv:
        files = args.csv
    else:
        found = sorted(VALIDATION_DIR.glob(CSV_PATTERN), key=lambda p: p.stat().st_mtime)
        if not found:
            print(f"No {CSV_PATTERN} file in {VALIDATION_DIR}", file=sys.stderr)
            return 1
        files = found if args.all else found[-1:]

    status = 0
    for csv_path in files:
        try:
            out_dir = process(csv_path.resolve(), args.out.resolve(), args.window)
        except (OSError, ValueError) as exc:
            print(f"[skip] {csv_path}: {exc}", file=sys.stderr)
            status = 1
            continue
        print(f"[ok] {csv_path.name} -> {out_dir}")
    return status


if __name__ == "__main__":
    sys.exit(main())
