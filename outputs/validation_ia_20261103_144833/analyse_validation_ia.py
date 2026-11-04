"""Plot the 3 November 2026 AI validation session started at 14:48 without changing its CSV file."""
from datetime import datetime, timedelta
from pathlib import Path
import csv
import json
import math
import statistics

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch
from matplotlib.ticker import FuncFormatter

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
SOURCE = ROOT / "validation" / "validation_ia_20261103_144833_216804.csv"
MODEL_METADATA = ROOT / "firmware_validation" / "AI_Model" / "metadata.json"

SESSION_START = datetime(2026, 11, 3, 14, 48, 33)  # from the CSV file name
LOAD_IDLE_A = 0.05
ERROR_BANDS_C = (0.5, 1.0, 1.5)  # same thresholds as temperature_validation_gui.py
COMPARISON_WINDOW_S = 1428.5  # motor duration of the 11:28 session, for a like-for-like window

# Ridge export copied to AI_Model at 14:45 and compiled into firmware_validation.elf at 14:47:16
# (the ELF contains only this ID); the session started at 14:48:33.
MODEL = {
    "library_id": "6ae8b8a9c2695a65a3885adf", "algorithm": "NanoEdge Ridge",
    "export_date": "2026-11-02T16:22:01.181886", "nanoedge_score": 0.9632, "nanoedge_main_kpi": 0.9884,
    "estimated_flash_bytes": 672, "estimated_ram_bytes": 464,
}

C_ACTUAL, C_PRED, C_LOAD = "#00877B", "#5368E8", "#C97816"
C_GREEN, C_BLUE, C_ORANGE, C_RED = "#198754", "#4062D6", "#B7791F", "#C63C52"
BAND_FILLS = ("#ECF8F2", "#EEF3FF", "#FFF7E8", "#FFF0F2")
PHASE_MOTOR, PHASE_COOL = "#FFF4E0", "#EAF1F8"
C_STOP = "#66758A"
INK, MUTED = "#24313c", "#586570"


def fr(value, digits=2, sign=False):
    text = f"{value:+.{digits}f}" if sign else f"{value:.{digits}f}"
    return text.replace("-", "\u2212").replace(".", ",")


def fr_int(value):
    return f"{int(value):,}".replace(",", "\u00a0")


def minsec(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60} min {seconds % 60:02d} s"


# AI_Model/metadata.json can be replaced later: only cross-check it while it still is this export.
if MODEL_METADATA.is_file():
    current = json.loads(MODEL_METADATA.read_text(encoding="utf-8"))
    if current["library_id"] == MODEL["library_id"]:
        assert current["performance"]["performance"]["score"] == MODEL["nanoedge_score"]
        assert current["performance"]["performance"]["main_kpi"] == MODEL["nanoedge_main_kpi"]
        assert current["performance"]["memory_usage"]["estimated_flash"] == MODEL["estimated_flash_bytes"]
        assert current["compilation_date"] == MODEL["export_date"]

fault_reports = sorted(SOURCE.parent.glob(f"{SOURCE.stem}_fault_*.txt"))
assert not fault_reports, f"This script assumes a session without #FAULT report: {fault_reports}"

data = pd.read_csv(SOURCE, sep=";").apply(pd.to_numeric, errors="raise")
if data.empty or not np.isfinite(data.to_numpy()).all():
    raise ValueError(f"Empty or nonfinite input: {SOURCE}")
if not data.elapsed_s.diff().dropna().ge(0).all():
    raise ValueError("Nonmonotonic elapsed_s")
assert np.allclose(data.predicted_temp_c - data.d6t_temp_c, data.signed_error_c, atol=1e-5)
assert np.allclose(data.signed_error_c.abs(), data.absolute_error_c, atol=1e-5)
assert np.allclose(data.absolute_error_c.expanding().mean(), data.cumulative_mae_c, atol=1e-5)

# The GUI stamps rows in packets (up to eleven rows share one timestamp): spread each packet
# linearly up to the next timestamp to get a regular time axis.
packet = (data.elapsed_s != data.elapsed_s.shift()).cumsum()
stamps = data.groupby(packet).elapsed_s.first().to_numpy()
counts = data.groupby(packet).size().to_numpy()
steps = np.append(np.diff(stamps), 0.1 * counts[-1])
data["t_s"] = np.concatenate([stamps[k] + np.arange(counts[k]) * steps[k] / counts[k] for k in range(len(stamps))])
assert data.t_s.diff().dropna().gt(0).all()
data["t_min"] = data.t_s / 60

# Motor phase = until the last load command above the 0.05 A idle value (motor stop).
driven = data.load_setpoint_a > LOAD_IDLE_A + 1e-4
first_drive_s = float(data.t_s[driven.idxmax()])
stop_index = int(driven[driven].index[-1])
assert not driven.iloc[stop_index + 1:].any()
t_stop_s = float(data.t_s.iloc[stop_index])
t_stop_min = t_stop_s / 60
stop_clock = SESSION_START + timedelta(seconds=t_stop_s)
motor = data.iloc[:stop_index + 1]
cool = data.iloc[stop_index + 1:]
load_low_a = float(motor.load_setpoint_a[driven.iloc[:stop_index + 1]].min())
load_high_a = float(motor.load_setpoint_a.max())


def summarize(frame):
    error = frame.signed_error_c
    return {
        "rows": int(len(frame)),
        "duration_s": float(frame.t_s.iloc[-1] - frame.t_s.iloc[0]),
        "mae_c": float(frame.absolute_error_c.mean()),
        "bias_c": float(error.mean()),
        "std_c": float(error.std(ddof=0)),
        "rmse_c": float(np.sqrt((error ** 2).mean())),
        "max_abs_error_c": float(frame.absolute_error_c.max()),
        "share_abs_le_c": {str(limit): float((frame.absolute_error_c <= limit).mean()) for limit in (*ERROR_BANDS_C, 2.0, 3.0)},
        "d6t_range_c": [float(frame.d6t_temp_c.min()), float(frame.d6t_temp_c.max())],
        "correlation_d6t_pred": float(np.corrcoef(frame.d6t_temp_c, frame.predicted_temp_c)[0, 1]),
    }


total, s_motor, s_cool = summarize(data), summarize(motor), summarize(cool)
settled = data[(data.t_s >= 60) & (data.index <= stop_index)]
comparison_window = data[data.t_s <= COMPARISON_WINDOW_S]
worst = data.absolute_error_c.idxmax()
peak = data.d6t_temp_c.idxmax()
temperature_bins = pd.cut(data.d6t_temp_c, [20, 30, 35, 40, 45, 50, 55, 60, 66])
by_temperature = {
    str(interval): {"rows": int(len(group)), "bias_c": float(group.signed_error_c.mean()), "mae_c": float(group.absolute_error_c.mean())}
    for interval, group in data.groupby(temperature_bins, observed=True)
}
since_stop_min = (cool.t_s - t_stop_s) / 60
by_cooling_time = {}
for low_min, high_min in ((0, 10), (10, 20), (20, 30), (30, 45), (45, 70)):
    window = cool[(since_stop_min >= low_min) & (since_stop_min < high_min)]
    by_cooling_time[f"{low_min}-{high_min} min after stop"] = {
        "rows": int(len(window)), "bias_c": float(window.signed_error_c.mean()), "mae_c": float(window.absolute_error_c.mean())}

# Independent check of the headline figures with csv/statistics only.
with SOURCE.open(encoding="utf-8-sig", newline="") as stream:
    raw = list(csv.DictReader(stream, delimiter=";"))
assert len(raw) == len(data)
assert abs(statistics.mean(abs(float(r["signed_error_c"])) for r in raw) - total["mae_c"]) < 1e-9
assert abs(statistics.mean(float(r["signed_error_c"]) for r in raw) - total["bias_c"]) < 1e-9
assert abs(float(raw[-1]["cumulative_mae_c"]) - total["mae_c"]) < 1e-5

summary = {
    "source": str(SOURCE),
    "model": MODEL,
    "session": {
        "start": SESSION_START.isoformat(), "end_estimate": (SESSION_START + timedelta(seconds=float(data.t_s.iloc[-1]))).isoformat(),
        "rows": total["rows"], "duration_s": float(data.t_s.iloc[-1]),
        "rows_per_second_gui_clock": float(len(data) / data.elapsed_s.iloc[-1]),
        "first_load_command_s": first_drive_s, "motor_stop_s": t_stop_s, "motor_stop_clock": stop_clock.isoformat(),
    },
    "all": total, "motor_phase": s_motor, "cooldown_phase": s_cool,
    "motor_phase_after_first_minute": summarize(settled),
    "first_window_same_duration_as_1128_session": {"window_s": COMPARISON_WINDOW_S, **summarize(comparison_window)},
    "max_error": {"t_s": float(data.t_s[worst]), "signed_c": float(data.signed_error_c[worst]), "d6t_c": float(data.d6t_temp_c[worst])},
    "d6t_peak": {"t_s": float(data.t_s[peak]), "d6t_c": float(data.d6t_temp_c[peak]), "pred_c": float(data.predicted_temp_c[peak])},
    "load": {"motor_phase_min_driven_a": load_low_a, "motor_phase_max_a": load_high_a,
             "motor_phase_mean_a": float(motor.load_setpoint_a.mean()), "cooldown_a": float(cool.load_setpoint_a.mean())},
    "bias_by_d6t_range": by_temperature,
    "bias_by_time_since_motor_stop": by_cooling_time,
    "notes": [
        "Error = predicted - D6T: a negative value means the AI underestimates the D6T reading.",
        "CSV timestamps are stamped in packets of one to eleven rows by the GUI; the time axis interpolates inside each packet.",
        "Rows arrive at about 10.03 per GUI second, 0.3 % above the nominal 10 Hz, so the GUI clock is used as time reference.",
        "No #FAULT report exists for this session: the motor stop is read from the load command returning to 0.05 A, its cause is not recorded in the CSV.",
        "Speed is not recorded in the CSV: only the 0.05 A load command identifies the motor phase.",
        "Before the first load command the prediction stays constant (+2.5 C above the D6T); the largest error occurs just before it, at the motor start.",
        "The model ID is pinned from the export copied to AI_Model at 14:45 and compiled at 14:47; the CSV itself does not store it.",
        "Error colour thresholds (0.5, 1.0, 1.5 C) are those of temperature_validation_gui.py.",
    ],
}
(OUT / "mesures_validation_ia_20261103_144833.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#b0bac3",
    "text.color": INK, "axes.labelcolor": INK, "grid.color": "#e1e6eb", "savefig.facecolor": "white"})

view = data.iloc[::10].reset_index(drop=True)  # 1 Hz for the line plots; statistics use all rows
smooth_error = data.signed_error_c.rolling(300, center=True, min_periods=1).mean().iloc[::10].to_numpy()
rolling_mae = data.absolute_error_c.rolling(3000, min_periods=300).mean().iloc[::10].to_numpy()
changed = data.load_setpoint_a.ne(data.load_setpoint_a.shift()) | data.load_setpoint_a.ne(data.load_setpoint_a.shift(-1))
load_view = data[changed]
x_end = float(data.t_min.iloc[-1])
x_ticks = range(0, int(x_end) + 1, 10)
clock_labels = [(SESSION_START + timedelta(minutes=m)).strftime("%H:%M") for m in x_ticks]
error_limit = math.ceil(total["max_abs_error_c"] * 2) / 2 + .4
comma = FuncFormatter(lambda value, _: fr(value, 2 if abs(value) < 1 and value != 0 else 1 if value != int(value) else 0))

fig = plt.figure(figsize=(15, 17.4))
grid = fig.add_gridspec(5, 3, height_ratios=[.78, 3.2, 1.15, 2.25, 2.7], hspace=.5, wspace=.26,
                        left=.065, right=.975, top=.915, bottom=.088)
fig.suptitle(f"Validation IA du 3 novembre 2026 (14:48) : MAE de {fr(total['mae_c'])} °C sur la session, {fr(s_motor['mae_c'])} °C moteur actif",
             x=.065, y=.985, ha="left", fontsize=17, fontweight="bold")
fig.text(.065, .965, f"Prédiction embarquée ({MODEL['algorithm']}, ID {MODEL['library_id']}) comparée au D6T. "
         f"Session du {SESSION_START:%H:%M} à {(SESSION_START + timedelta(seconds=float(data.t_s.iloc[-1]))):%H:%M}, {fr_int(total['rows'])} mesures à 10 Hz.", fontsize=10.5)
fig.text(.065, .948, f"Moteur actif pendant {minsec(t_stop_s)} (charge variable de {fr(load_low_a)} à {fr(load_high_a)} A), "
         f"arrêté à {stop_clock:%H:%M:%S} sans défaut enregistré, puis refroidissement passif.", fontsize=10.5)

# KPI cards
cards = fig.add_subplot(grid[0, :])
cards.axis("off")
cards.set_xlim(0, 1)
cards.set_ylim(0, 1)
signed_max = total["max_abs_error_c"] * np.sign(data.signed_error_c[worst])
kpis = (
    ("Durée de session", minsec(data.t_s.iloc[-1]), f"{fr_int(total['rows'])} mesures", INK),
    ("MAE sur la session", f"{fr(total['mae_c'])} °C", f"moteur {fr(s_motor['mae_c'])} · refroid. {fr(s_cool['mae_c'])}", C_ORANGE),
    ("Biais moyen (IA − D6T)", f"{fr(total['bias_c'], sign=True)} °C", f"moteur {fr(s_motor['bias_c'], sign=True)} · refroid. {fr(s_cool['bias_c'], sign=True)}", C_BLUE),
    ("RMSE", f"{fr(total['rmse_c'])} °C", f"moteur {fr(s_motor['rmse_c'])} · refroid. {fr(s_cool['rmse_c'])}", INK),
    ("Erreur ≤ 1,5 °C", f"{fr(100 * total['share_abs_le_c']['1.5'], 1)} %", f"moteur {fr(100 * s_motor['share_abs_le_c']['1.5'], 0)} % · refroid. {fr(100 * s_cool['share_abs_le_c']['1.5'], 0)} %", C_GREEN),
    ("Erreur maximale", f"{fr(signed_max, sign=True)} °C", f"à {minsec(data.t_s[worst])} (D6T {fr(data.d6t_temp_c[worst], 1)} °C)", C_RED),
)
width, gap = .157, .0116
for index, (label, value, detail, color) in enumerate(kpis):
    left = index * (width + gap)
    cards.add_patch(FancyBboxPatch((left, .04), width, .92, boxstyle="round,pad=0,rounding_size=.02", fc="#F8FAFC", ec="#DDE4EA", lw=1))
    cards.add_patch(FancyBboxPatch((left, .04), .006, .92, boxstyle="square,pad=0", fc=color, ec="none"))
    cards.text(left + .018, .78, label, fontsize=9, color=MUTED, va="center")
    cards.text(left + .018, .46, value, fontsize=17, fontweight="bold", color=color, va="center")
    cards.text(left + .018, .15, detail, fontsize=8, color=MUTED, va="center")

ax_t = fig.add_subplot(grid[1, :])
ax_l = fig.add_subplot(grid[2, :], sharex=ax_t)
ax_e = fig.add_subplot(grid[3, :], sharex=ax_t)
ax_s = fig.add_subplot(grid[4, 0])
ax_h = fig.add_subplot(grid[4, 1])
ax_m = fig.add_subplot(grid[4, 2])
for ax in (ax_t, ax_l, ax_e, ax_m):
    ax.set_xlim(0, x_end)
for ax in (ax_t, ax_l, ax_e):
    ax.axvspan(0, t_stop_min, color=PHASE_MOTOR, lw=0, zorder=0)
    ax.axvspan(t_stop_min, x_end, color=PHASE_COOL, lw=0, zorder=0)
    ax.axvline(t_stop_min, color=C_STOP, ls="--", lw=1.1, zorder=3)
    ax.grid(True, axis="y")
    ax.set_xticks(list(x_ticks))

# Temperatures
ax_t.plot(view.t_min, view.d6t_temp_c, color=C_ACTUAL, lw=1.9, label="D6T (mesure de référence)", zorder=4)
ax_t.plot(view.t_min, view.predicted_temp_c, color=C_PRED, lw=1.6, label="Prédiction IA embarquée", zorder=5)
ax_t.set(ylim=(16, 84), ylabel="Température (°C)")
ax_t.set_title("Température du bobinage : D6T et prédiction IA")
ax_t.legend(loc="lower right", frameon=False, fontsize=10)
ax_t.text(t_stop_min / 2, 16.8, "Moteur actif\ncharge variable", ha="center", va="bottom", fontsize=9, color=C_ORANGE, fontweight="bold")
ax_t.text(t_stop_min + 25, 16.8, "Moteur arrêté\nrefroidissement passif", ha="center", va="bottom", fontsize=9, color=C_BLUE, fontweight="bold")
ax_t.annotate(f"Arrêt moteur à {minsec(t_stop_s)}\n({stop_clock:%H:%M:%S}, aucun défaut)", xy=(t_stop_min, 70), xytext=(t_stop_min + 2.5, 81.5),
              fontsize=8.5, color=C_STOP, va="top", arrowprops=dict(arrowstyle="-", color=C_STOP, lw=.8))
ax_t.scatter([data.t_min[peak]], [data.d6t_temp_c[peak]], color=C_ACTUAL, s=26, zorder=6)
ax_t.annotate(f"Maximum D6T : {fr(data.d6t_temp_c[peak], 1)} °C", xy=(data.t_min[peak], data.d6t_temp_c[peak]), xytext=(28, 81.5),
              fontsize=8.5, color=C_ACTUAL, va="top", arrowprops=dict(arrowstyle="->", color=C_ACTUAL, lw=.8))
top = ax_t.secondary_xaxis("top")
top.set_xticks(list(x_ticks))
top.set_xticklabels(clock_labels, fontsize=8.5, color=MUTED)
top.tick_params(length=3, color="#b0bac3")
top.spines["top"].set_visible(False)
top.spines["bottom"].set_visible(False)
top.set_xlabel("Heure locale", fontsize=8.5, color=MUTED, labelpad=2)
ax_t.tick_params(labelbottom=False)

zoom = ax_t.inset_axes([.64, .60, .34, .33])
zoom.set_facecolor("white")
zone = view[view.t_min <= t_stop_min + 2]
zoom.plot(zone.t_min, zone.d6t_temp_c, color=C_ACTUAL, lw=1.6)
zoom.plot(zone.t_min, zone.predicted_temp_c, color=C_PRED, lw=1.4)
zoom.axvline(t_stop_min, color=C_STOP, ls="--", lw=1)
zoom.set(xlim=(0, t_stop_min + 2), ylim=(math.floor(zone.d6t_temp_c.min()) - 2, math.ceil(zone.d6t_temp_c.max()) + 3))
zoom.set_title("Zoom sur la phase moteur", fontsize=9, pad=3)
zoom.tick_params(labelsize=8)
zoom.grid(True, color="#e1e6eb", lw=.6)
for side in ("top", "right"):
    zoom.spines[side].set_visible(False)
zoom.set_xlabel("min", fontsize=8, labelpad=0)

# Load command
ax_l.step(load_view.t_min, load_view.load_setpoint_a, where="post", color=C_LOAD, lw=1.1)
ax_l.fill_between(load_view.t_min, LOAD_IDLE_A, load_view.load_setpoint_a, step="post", color=C_LOAD, alpha=.2, lw=0)
ax_l.axhline(LOAD_IDLE_A, color=MUTED, ls=":", lw=.9)
ax_l.set(ylim=(0, .25), ylabel="Consigne (A)")
ax_l.yaxis.set_major_formatter(comma)
ax_l.set_title("Consigne de charge TB-200S (0,05 A = repos)")
ax_l.tick_params(labelbottom=False)

# Error
for low, high, fill in zip((0, *ERROR_BANDS_C), (*ERROR_BANDS_C, 8), BAND_FILLS):
    ax_e.axhspan(low, high, color=fill, lw=0, zorder=1)
    ax_e.axhspan(-high, -low, color=fill, lw=0, zorder=1)
ax_e.axhline(0, color="#8996a3", lw=.9, zorder=2)
ax_e.plot(view.t_min, view.signed_error_c, color="#9aa7b3", lw=.5, alpha=.65, zorder=3, label="Erreur à 1 Hz")
ax_e.plot(view.t_min, smooth_error, color=INK, lw=1.8, zorder=4, label="Moyenne glissante 30 s")
ax_e.set(ylim=(-error_limit, error_limit), ylabel="IA − D6T (°C)", xlabel="Temps écoulé depuis le début du CSV (min)")
ax_e.set_title("Erreur signée (négative : l’IA sous-estime le D6T)")
ax_e.yaxis.set_major_formatter(comma)
band_handles = [Patch(fc=fill, ec="#c9d2da", label=label) for fill, label in zip(BAND_FILLS, ("|e| ≤ 0,5 °C", "≤ 1,0 °C", "≤ 1,5 °C", "> 1,5 °C"))]
line_handles, _ = ax_e.get_legend_handles_labels()
ax_e.legend(handles=line_handles + band_handles, loc="upper right", ncol=6, frameon=True, framealpha=.92, edgecolor="#dde4ea", fontsize=8.5, borderaxespad=.3)
start_note = " (démarrage moteur)" if abs(data.t_s[worst] - first_drive_s) <= 5 else ""
ax_e.annotate(f"Maximum {fr(data.signed_error_c[worst], sign=True)} °C{start_note}", xy=(data.t_min[worst], data.signed_error_c[worst]),
              xytext=(data.t_min[worst] + 5, np.sign(data.signed_error_c[worst]) * (error_limit - 1.15)), fontsize=8.5, color=C_RED, va="center",
              arrowprops=dict(arrowstyle="->", color=C_RED, lw=.8))

# Scatter prediction vs D6T
sample = data.iloc[::10]
motor_view, cool_view = sample[sample.t_s <= t_stop_s], sample[sample.t_s > t_stop_s]
low = math.floor(min(data.d6t_temp_c.min(), data.predicted_temp_c.min())) - 2
high = math.ceil(max(data.d6t_temp_c.max(), data.predicted_temp_c.max())) + 2
xs = np.array([low, high])
ax_s.fill_between(xs, xs - ERROR_BANDS_C[2], xs + ERROR_BANDS_C[2], color=BAND_FILLS[2], lw=0)
ax_s.fill_between(xs, xs - ERROR_BANDS_C[0], xs + ERROR_BANDS_C[0], color=BAND_FILLS[0], lw=0)
ax_s.plot(xs, xs, color="#8996a3", ls="--", lw=1)
ax_s.scatter(cool_view.d6t_temp_c, cool_view.predicted_temp_c, s=3, color=C_BLUE, alpha=.35, lw=0, label="Refroidissement", rasterized=True)
ax_s.scatter(motor_view.d6t_temp_c, motor_view.predicted_temp_c, s=3, color=C_LOAD, alpha=.5, lw=0, label="Moteur actif", rasterized=True)
ax_s.set(xlim=(low, high), ylim=(low, high), xlabel="D6T (°C)", ylabel="Prédiction IA (°C)", aspect="equal")
ax_s.set_title("Prédiction en fonction du D6T")
ax_s.legend(loc="upper left", frameon=False, markerscale=4, fontsize=9)
ax_s.text(.97, .05, f"r = {fr(total['correlation_d6t_pred'], 4)}", transform=ax_s.transAxes, ha="right", fontsize=9, color=MUTED)
ax_s.grid(True)

# Error distribution
hist_limit = math.ceil(total["max_abs_error_c"] * 2) / 2
edges = np.arange(-hist_limit, hist_limit + .01, .1)
peak_density = max(np.histogram(frame.signed_error_c, bins=edges, density=True)[0].max() for frame in (motor, cool))
for frame, color, label, stats in ((motor, C_LOAD, "Moteur actif", s_motor), (cool, C_BLUE, "Refroidissement", s_cool)):
    ax_h.hist(frame.signed_error_c, bins=edges, density=True, color=color, alpha=.55, lw=0,
              label=f"{label} : biais {fr(stats['bias_c'], sign=True)} °C")
    ax_h.axvline(stats["bias_c"], color=color, lw=1.4, ls="--")
ax_h.axvline(0, color="#8996a3", lw=.9)
ax_h.set(xlim=(-hist_limit, hist_limit), ylim=(0, peak_density * 1.6), xlabel="Erreur IA − D6T (°C)", ylabel="Densité")
ax_h.set_title("Distribution de l’erreur")
ax_h.legend(loc="upper right", frameon=True, facecolor="white", framealpha=.92, edgecolor="none", fontsize=8.5)
ax_h.grid(True, axis="y")
ax_h.yaxis.set_major_formatter(comma)

# Cumulative and sliding MAE
ax_m.axvline(t_stop_min, color=C_STOP, ls="--", lw=1.1)
ax_m.plot(view.t_min, rolling_mae, color=C_LOAD, lw=1.3, label="MAE glissante 5 min")
ax_m.plot(view.t_min, view.cumulative_mae_c, color=INK, lw=2, label=f"MAE cumulée (CSV), finale {fr(total['mae_c'])} °C")
ax_m.axhline(total["mae_c"], color=INK, ls=":", lw=.9)
ax_m.set(ylim=(0, math.ceil(np.nanmax(rolling_mae) * 1.2 * 2) / 2), ylabel="MAE (°C)", xlabel="Temps écoulé (min)")
ax_m.set_xticks(range(0, int(x_end) + 1, 20))
ax_m.yaxis.set_major_formatter(comma)
ax_m.set_title("Évolution de l’erreur absolue moyenne")
ax_m.legend(loc="upper right", frameon=False, fontsize=8.5)
ax_m.grid(True, axis="y")

fig.text(.065, .047, "Erreur = prédiction IA − D6T. Courbes tracées à 1 Hz, statistiques calculées sur les 10 Hz complets. Couleurs d’erreur : seuils 0,5 / 1,0 / 1,5 °C de l’interface de validation.", fontsize=9, color=MUTED)
fig.text(.065, .028, "Axe temps reconstruit : l’horodatage du CSV est groupé par paquets d’une à onze lignes, interpolé linéairement entre deux horodatages.", fontsize=9, color=MUTED)
fig.text(.065, .009, f"{minsec(t_stop_s)} sous charge puis {fr(s_cool['duration_s'] / 60, 0)} min de refroidissement passif : la MAE moteur actif est la plus représentative du fonctionnement sous charge.", fontsize=9, color=MUTED)
for extension in ("png", "svg"):
    fig.savefig(OUT / f"validation_ia_20261103_144833.{extension}", dpi=150)
plt.close(fig)

print(json.dumps({"model": MODEL, "all": total, "motor": s_motor, "cooldown": s_cool, "settled_motor": summarize(settled),
                  "stop_s": t_stop_s, "max_error": summary["max_error"], "d6t_peak": summary["d6t_peak"],
                  "bias_by_time_since_motor_stop": by_cooling_time}, ensure_ascii=False, indent=1))
