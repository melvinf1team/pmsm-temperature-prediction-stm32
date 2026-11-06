"""Shared code of the AI validation session figures (French and English).

Each ``outputs/validation_ia_<date>*/analyse_validation_ia.py`` script describes its session
(CSV, model, layout) and calls ``render`` once per language. The CSV files are never modified.
"""
from dataclasses import dataclass
from datetime import timedelta
from types import SimpleNamespace
import csv
import math
import statistics

import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch
from matplotlib.ticker import FuncFormatter

LOAD_IDLE_A = 0.05
ERROR_BANDS_C = (0.5, 1.0, 1.5)  # same thresholds as temperature_validation_gui.py
LANGUAGES = ("fr", "en")

C_ACTUAL, C_PRED, C_LOAD = "#00877B", "#5368E8", "#C97816"
C_GREEN, C_BLUE, C_ORANGE, C_RED = "#198754", "#4062D6", "#B7791F", "#C63C52"
BAND_FILLS = ("#ECF8F2", "#EEF3FF", "#FFF7E8", "#FFF0F2")
PHASE_MOTOR, PHASE_COOL = "#FFF4E0", "#EAF1F8"
C_STOP = "#66758A"
INK, MUTED = "#24313c", "#586570"

MONTHS = {
    "fr": ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}

TEXT = {
    "fr": {
        "title": "Validation IA du {date}{tag} : MAE de {mae} °C sur la session, {motor_mae} °C moteur actif",
        "subtitle": "Prédiction embarquée ({algorithm}, ID {library_id}) comparée au D6T. Session du {start} au {end}, {rows} mesures à 10 Hz.",
        "run_stopped": "Moteur actif pendant {duration} (charge variable de {low} à {high} A), arrêté à {clock} sans défaut enregistré, puis refroidissement passif.",
        "run_faulted": "Moteur actif pendant {duration} (charge variable de {low} à {high} A), arrêté sur défaut {fault} à {clock}, puis refroidissement passif.",
        "kpi_duration": "Durée de session", "kpi_samples": "{rows} mesures",
        "kpi_mae": "MAE sur la session", "kpi_bias": "Biais moyen (IA − D6T)", "kpi_rmse": "RMSE",
        "kpi_share": "Erreur ≤ 1,5 °C", "kpi_max": "Erreur maximale",
        "kpi_phases": "moteur {motor} · refroid. {cooling}",
        "kpi_max_at": "à {time} (D6T {d6t} °C)",
        "percent": "{value} %",
        "d6t": "D6T (mesure de référence)", "prediction": "Prédiction IA embarquée",
        "temp_ylabel": "Température (°C)", "temp_title": "Température du bobinage : D6T et prédiction IA",
        "motor_on": "Moteur actif\ncharge variable", "motor_off": "Moteur arrêté\nrefroidissement passif",
        "stop_fault": "Arrêt moteur à {time}\n#FAULT {fault} ({clock})",
        "stop_plain": "Arrêt moteur à {time}\n({clock}, aucun défaut)",
        "peak": "Maximum D6T : {value} °C",
        "clock_label": "Heure locale",
        "zoom_title": "Zoom sur la phase moteur", "minutes": "min",
        "load_ylabel": "Consigne (A)", "load_title": "Consigne de charge TB-200S (0,05 A = repos)",
        "err_title": "Erreur signée (négative : l’IA sous-estime le D6T)", "err_ylabel": "IA − D6T (°C)",
        "err_xlabel": "Temps écoulé depuis le début du CSV (min)",
        "err_line": "Erreur à 1 Hz", "err_smooth": "Moyenne glissante 30 s",
        "bands": ("|e| ≤ 0,5 °C", "≤ 1,0 °C", "≤ 1,5 °C", "> 1,5 °C"),
        "err_max": "Maximum {value} °C{note}", "err_max_start": " (démarrage moteur)",
        "scatter_title": "Prédiction en fonction du D6T", "scatter_x": "D6T (°C)", "scatter_y": "Prédiction IA (°C)",
        "cooling": "Refroidissement", "motor": "Moteur actif",
        "hist_title": "Distribution de l’erreur", "hist_x": "Erreur IA − D6T (°C)", "hist_y": "Densité",
        "hist_label": "{phase} : biais {bias} °C",
        "mae_title": "Évolution de l’erreur absolue moyenne", "mae_rolling": "MAE glissante 5 min",
        "mae_cumulative": "MAE cumulée (CSV), finale {value} °C", "mae_x": "Temps écoulé (min)",
        "note_errors": "Erreur = prédiction IA − D6T. Courbes tracées à 1 Hz, statistiques calculées sur les 10 Hz complets. Couleurs d’erreur : seuils 0,5 / 1,0 / 1,5 °C de l’interface de validation.",
        "note_time_second": "Axe temps reconstruit : l’horodatage du CSV est groupé par seconde (environ 10 lignes par valeur), interpolé linéairement entre deux paquets.",
        "note_time_packets": "Axe temps reconstruit : l’horodatage du CSV est groupé par paquets d’une à onze lignes, interpolé linéairement entre deux horodatages.",
        "note_closing_short": "Seules {duration} sont sous charge : les {cooling} min de refroidissement n’évaluent pas le modèle en fonctionnement moteur.",
        "note_closing_representative": "{duration} sous charge puis {cooling} min de refroidissement passif : la MAE moteur actif est la plus représentative du fonctionnement sous charge.",
    },
    "en": {
        "title": "AI validation of {date}{tag}: MAE {mae} °C over the session, {motor_mae} °C motor running",
        "subtitle": "Embedded prediction ({algorithm}, ID {library_id}) compared with the D6T. Session from {start} to {end}, {rows} samples at 10 Hz.",
        "run_stopped": "Motor running for {duration} (variable load from {low} to {high} A), stopped at {clock} with no recorded fault, then passive cooling.",
        "run_faulted": "Motor running for {duration} (variable load from {low} to {high} A), stopped by a {fault} fault at {clock}, then passive cooling.",
        "kpi_duration": "Session duration", "kpi_samples": "{rows} samples",
        "kpi_mae": "MAE over the session", "kpi_bias": "Mean bias (AI − D6T)", "kpi_rmse": "RMSE",
        "kpi_share": "Error ≤ 1.5 °C", "kpi_max": "Maximum error",
        "kpi_phases": "motor {motor} · cooling {cooling}",
        "kpi_max_at": "at {time} (D6T {d6t} °C)",
        "percent": "{value}%",
        "d6t": "D6T (reference measurement)", "prediction": "Embedded AI prediction",
        "temp_ylabel": "Temperature (°C)", "temp_title": "Winding temperature: D6T and AI prediction",
        "motor_on": "Motor running\nvariable load", "motor_off": "Motor stopped\npassive cooling",
        "stop_fault": "Motor stop at {time}\n#FAULT {fault} ({clock})",
        "stop_plain": "Motor stop at {time}\n({clock}, no fault)",
        "peak": "D6T maximum: {value} °C",
        "clock_label": "Local time",
        "zoom_title": "Zoom on the motor phase", "minutes": "min",
        "load_ylabel": "Setpoint (A)", "load_title": "TB-200S load setpoint (0.05 A = idle)",
        "err_title": "Signed error (negative: the AI underestimates the D6T)", "err_ylabel": "AI − D6T (°C)",
        "err_xlabel": "Elapsed time since the start of the CSV (min)",
        "err_line": "Error at 1 Hz", "err_smooth": "30 s rolling mean",
        "bands": ("|e| ≤ 0.5 °C", "≤ 1.0 °C", "≤ 1.5 °C", "> 1.5 °C"),
        "err_max": "Maximum {value} °C{note}", "err_max_start": " (motor start)",
        "scatter_title": "Prediction versus D6T", "scatter_x": "D6T (°C)", "scatter_y": "AI prediction (°C)",
        "cooling": "Cooling", "motor": "Motor running",
        "hist_title": "Error distribution", "hist_x": "Error AI − D6T (°C)", "hist_y": "Density",
        "hist_label": "{phase}: bias {bias} °C",
        "mae_title": "Evolution of the mean absolute error", "mae_rolling": "5 min rolling MAE",
        "mae_cumulative": "Cumulative MAE (CSV), final {value} °C", "mae_x": "Elapsed time (min)",
        "note_errors": "Error = AI prediction − D6T. Curves plotted at 1 Hz, statistics computed on all 10 Hz samples. Error colours: 0.5 / 1.0 / 1.5 °C thresholds of the validation interface.",
        "note_time_second": "Reconstructed time axis: the CSV timestamp is grouped by second (about 10 rows per value) and interpolated linearly between two packets.",
        "note_time_packets": "Reconstructed time axis: the CSV timestamp is grouped in packets of one to eleven rows and interpolated linearly between two timestamps.",
        "note_closing_short": "Only {duration} under load: the {cooling} min of cooling do not evaluate the model in motor operation.",
        "note_closing_representative": "{duration} under load, then {cooling} min of passive cooling: the motor-running MAE is the most representative of operation under load.",
    },
}


@dataclass
class Layout:
    """Per-session placement of the annotations; ``None`` fits the axis to the data."""
    temp_ylim: tuple
    temp_note_y: float
    temp_stop_y: float
    peak_note_x: float
    cool_label_dx: float
    zoom_rect: tuple
    zoom_ylim: tuple = None
    err_ylim: float = None
    err_note_y: float = None
    err_note_dx: float = 5
    scatter_range: tuple = None
    hist_range: tuple = None
    hist_ylim: tuple = None
    mae_ylim: float = None
    boxed_hist_legend: bool = True


def num(lang, value, digits=2, sign=False):
    text = f"{value:+.{digits}f}" if sign else f"{value:.{digits}f}"
    text = text.replace("-", "\u2212")
    return text.replace(".", ",") if lang == "fr" else text


def integer(lang, value):
    text = f"{int(value):,}"
    return text.replace(",", "\u00a0") if lang == "fr" else text


def minsec(seconds):
    seconds = int(round(seconds))
    return f"{seconds // 60} min {seconds % 60:02d} s"


def long_date(lang, moment):
    return f"{moment.day} {MONTHS[lang][moment.month - 1]} {moment.year}"


def load_session(source):
    """Read and validate a validation CSV, then add a regular time axis (t_s, t_min)."""
    data = pd.read_csv(source, sep=";").apply(pd.to_numeric, errors="raise")
    if data.empty or not np.isfinite(data.to_numpy()).all():
        raise ValueError(f"Empty or nonfinite input: {source}")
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
    return data


def split_phases(data):
    """Motor phase = until the last load command above the 0.05 A idle value (motor stop)."""
    driven = data.load_setpoint_a > LOAD_IDLE_A + 1e-4
    stop_index = int(driven[driven].index[-1])
    assert not driven.iloc[stop_index + 1:].any()
    motor = data.iloc[:stop_index + 1]
    return SimpleNamespace(
        stop_index=stop_index,
        first_drive_s=float(data.t_s[driven.idxmax()]),
        t_stop_s=float(data.t_s.iloc[stop_index]),
        motor=motor,
        cool=data.iloc[stop_index + 1:],
        load_low_a=float(motor.load_setpoint_a[driven.iloc[:stop_index + 1]].min()),
        load_high_a=float(motor.load_setpoint_a.max()),
    )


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


def check_headline_figures(source, data, total):
    """Independent check of the headline figures with csv/statistics only."""
    with source.open(encoding="utf-8-sig", newline="") as stream:
        raw = list(csv.DictReader(stream, delimiter=";"))
    assert len(raw) == len(data)
    assert abs(statistics.mean(abs(float(r["signed_error_c"])) for r in raw) - total["mae_c"]) < 1e-9
    assert abs(statistics.mean(float(r["signed_error_c"]) for r in raw) - total["bias_c"]) < 1e-9
    assert abs(float(raw[-1]["cumulative_mae_c"]) - total["mae_c"]) < 1e-5


def render(lang, data, phase, total, s_motor, s_cool, *, session_start, model, out_dir, stem, layout,
           fault=None, stop_clock=None, time_note="packets", closing_note="representative", time_tag=False):
    """Draw the session figure in ``lang`` to ``<stem>[_<lang>].png|svg`` (French keeps the bare stem).

    ``fault``: name of the fault that stopped the motor, or None when none was recorded.
    ``stop_clock``: wall-clock time of the stop when known from elsewhere (fault report).
    ``time_note``: "second" or "packets", the wording of the time-axis footnote.
    ``closing_note``: "short" (little time under load) or "representative" (long load phase).
    """
    t = TEXT[lang]

    def n(value, digits=2, sign=False):
        return num(lang, value, digits, sign)

    def pct(value, digits):
        return t["percent"].format(value=n(value, digits))

    motor, cool, t_stop_s = phase.motor, phase.cool, phase.t_stop_s
    t_stop_min = t_stop_s / 60
    stop_clock = stop_clock or session_start + timedelta(seconds=t_stop_s)
    stop_color = C_RED if fault else C_STOP
    worst = data.absolute_error_c.idxmax()
    peak = data.d6t_temp_c.idxmax()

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
    x_ticks = list(range(0, int(x_end) + 1, 10))
    clock_labels = [(session_start + timedelta(minutes=m)).strftime("%H:%M") for m in x_ticks]
    error_limit = layout.err_ylim if layout.err_ylim is not None else math.ceil(total["max_abs_error_c"] * 2) / 2 + .4
    axis_number = FuncFormatter(lambda value, _: n(value, 2 if abs(value) < 1 and value != 0 else 1 if value != int(value) else 0))

    fig = plt.figure(figsize=(15, 17.4))
    grid = fig.add_gridspec(5, 3, height_ratios=[.78, 3.2, 1.15, 2.25, 2.7], hspace=.5, wspace=.26,
                            left=.065, right=.975, top=.915, bottom=.088)
    fig.suptitle(t["title"].format(date=long_date(lang, session_start), tag=f" ({session_start:%H:%M})" if time_tag else "",
                                   mae=n(total["mae_c"]), motor_mae=n(s_motor["mae_c"])),
                 x=.065, y=.985, ha="left", fontsize=17, fontweight="bold")
    end_clock = session_start + timedelta(seconds=float(data.t_s.iloc[-1]))
    fig.text(.065, .965, t["subtitle"].format(algorithm=model["algorithm"], library_id=model["library_id"],
             start=f"{session_start:%H:%M}", end=f"{end_clock:%H:%M}", rows=integer(lang, total["rows"])), fontsize=10.5)
    run = dict(duration=minsec(t_stop_s), low=n(phase.load_low_a), high=n(phase.load_high_a), clock=f"{stop_clock:%H:%M:%S}")
    fig.text(.065, .948, t["run_faulted"].format(fault=fault, **run) if fault else t["run_stopped"].format(**run), fontsize=10.5)

    # KPI cards
    cards = fig.add_subplot(grid[0, :])
    cards.axis("off")
    cards.set_xlim(0, 1)
    cards.set_ylim(0, 1)
    signed_max = total["max_abs_error_c"] * np.sign(data.signed_error_c[worst])
    share = "1.5"
    kpis = (
        (t["kpi_duration"], minsec(data.t_s.iloc[-1]), t["kpi_samples"].format(rows=integer(lang, total["rows"])), INK),
        (t["kpi_mae"], f"{n(total['mae_c'])} °C", t["kpi_phases"].format(motor=n(s_motor["mae_c"]), cooling=n(s_cool["mae_c"])), C_ORANGE),
        (t["kpi_bias"], f"{n(total['bias_c'], sign=True)} °C", t["kpi_phases"].format(motor=n(s_motor["bias_c"], sign=True), cooling=n(s_cool["bias_c"], sign=True)), C_BLUE),
        (t["kpi_rmse"], f"{n(total['rmse_c'])} °C", t["kpi_phases"].format(motor=n(s_motor["rmse_c"]), cooling=n(s_cool["rmse_c"])), INK),
        (t["kpi_share"], pct(100 * total["share_abs_le_c"][share], 1),
         t["kpi_phases"].format(motor=pct(100 * s_motor["share_abs_le_c"][share], 0), cooling=pct(100 * s_cool["share_abs_le_c"][share], 0)), C_GREEN),
        (t["kpi_max"], f"{n(signed_max, sign=True)} °C", t["kpi_max_at"].format(time=minsec(data.t_s[worst]), d6t=n(data.d6t_temp_c[worst], 1)), C_RED),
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
        ax.axvline(t_stop_min, color=stop_color, ls="--", lw=1.1, zorder=3)
        ax.grid(True, axis="y")
        ax.set_xticks(x_ticks)

    # Temperatures
    ax_t.plot(view.t_min, view.d6t_temp_c, color=C_ACTUAL, lw=1.9, label=t["d6t"], zorder=4)
    ax_t.plot(view.t_min, view.predicted_temp_c, color=C_PRED, lw=1.6, label=t["prediction"], zorder=5)
    ax_t.set(ylim=layout.temp_ylim, ylabel=t["temp_ylabel"])
    ax_t.set_title(t["temp_title"])
    ax_t.legend(loc="lower right", frameon=False, fontsize=10)
    label_y = layout.temp_ylim[0] + .8
    ax_t.text(t_stop_min / 2, label_y, t["motor_on"], ha="center", va="bottom", fontsize=9, color=C_ORANGE, fontweight="bold")
    ax_t.text(t_stop_min + layout.cool_label_dx, label_y, t["motor_off"], ha="center", va="bottom", fontsize=9, color=C_BLUE, fontweight="bold")
    stop = dict(time=minsec(t_stop_s), clock=f"{stop_clock:%H:%M:%S}")
    ax_t.annotate(t["stop_fault"].format(fault=fault, **stop) if fault else t["stop_plain"].format(**stop),
                  xy=(t_stop_min, layout.temp_stop_y), xytext=(t_stop_min + 2.5, layout.temp_note_y),
                  fontsize=8.5, color=stop_color, va="top", arrowprops=dict(arrowstyle="-", color=stop_color, lw=.8))
    ax_t.scatter([data.t_min[peak]], [data.d6t_temp_c[peak]], color=C_ACTUAL, s=26, zorder=6)
    ax_t.annotate(t["peak"].format(value=n(data.d6t_temp_c[peak], 1)), xy=(data.t_min[peak], data.d6t_temp_c[peak]),
                  xytext=(layout.peak_note_x, layout.temp_note_y),
                  fontsize=8.5, color=C_ACTUAL, va="top", arrowprops=dict(arrowstyle="->", color=C_ACTUAL, lw=.8))
    top = ax_t.secondary_xaxis("top")
    top.set_xticks(x_ticks)
    top.set_xticklabels(clock_labels, fontsize=8.5, color=MUTED)
    top.tick_params(length=3, color="#b0bac3")
    top.spines["top"].set_visible(False)
    top.spines["bottom"].set_visible(False)
    top.set_xlabel(t["clock_label"], fontsize=8.5, color=MUTED, labelpad=2)
    ax_t.tick_params(labelbottom=False)

    zoom = ax_t.inset_axes(list(layout.zoom_rect))
    zoom.set_facecolor("white")
    zone = view[view.t_min <= t_stop_min + 2]
    zoom_ylim = layout.zoom_ylim or (math.floor(zone.d6t_temp_c.min()) - 2, math.ceil(zone.d6t_temp_c.max()) + 3)
    zoom.plot(zone.t_min, zone.d6t_temp_c, color=C_ACTUAL, lw=1.6)
    zoom.plot(zone.t_min, zone.predicted_temp_c, color=C_PRED, lw=1.4)
    zoom.axvline(t_stop_min, color=stop_color, ls="--", lw=1)
    zoom.set(xlim=(0, t_stop_min + 2), ylim=zoom_ylim)
    zoom.set_title(t["zoom_title"], fontsize=9, pad=3)
    zoom.tick_params(labelsize=8)
    zoom.grid(True, color="#e1e6eb", lw=.6)
    for side in ("top", "right"):
        zoom.spines[side].set_visible(False)
    zoom.set_xlabel(t["minutes"], fontsize=8, labelpad=0)

    # Load command
    ax_l.step(load_view.t_min, load_view.load_setpoint_a, where="post", color=C_LOAD, lw=1.1)
    ax_l.fill_between(load_view.t_min, LOAD_IDLE_A, load_view.load_setpoint_a, step="post", color=C_LOAD, alpha=.2, lw=0)
    ax_l.axhline(LOAD_IDLE_A, color=MUTED, ls=":", lw=.9)
    ax_l.set(ylim=(0, .25), ylabel=t["load_ylabel"])
    ax_l.yaxis.set_major_formatter(axis_number)
    ax_l.set_title(t["load_title"])
    ax_l.tick_params(labelbottom=False)

    # Error
    for low, high, fill in zip((0, *ERROR_BANDS_C), (*ERROR_BANDS_C, 8), BAND_FILLS):
        ax_e.axhspan(low, high, color=fill, lw=0, zorder=1)
        ax_e.axhspan(-high, -low, color=fill, lw=0, zorder=1)
    ax_e.axhline(0, color="#8996a3", lw=.9, zorder=2)
    ax_e.plot(view.t_min, view.signed_error_c, color="#9aa7b3", lw=.5, alpha=.65, zorder=3, label=t["err_line"])
    ax_e.plot(view.t_min, smooth_error, color=INK, lw=1.8, zorder=4, label=t["err_smooth"])
    ax_e.set(ylim=(-error_limit, error_limit), ylabel=t["err_ylabel"], xlabel=t["err_xlabel"])
    ax_e.set_title(t["err_title"])
    ax_e.yaxis.set_major_formatter(axis_number)
    band_handles = [Patch(fc=fill, ec="#c9d2da", label=label) for fill, label in zip(BAND_FILLS, t["bands"])]
    line_handles, _ = ax_e.get_legend_handles_labels()
    ax_e.legend(handles=line_handles + band_handles, loc="upper right", ncol=6, frameon=True, framealpha=.92, edgecolor="#dde4ea", fontsize=8.5, borderaxespad=.3)
    start_note = t["err_max_start"] if abs(data.t_s[worst] - phase.first_drive_s) <= 5 else ""
    note_y = layout.err_note_y if layout.err_note_y is not None else np.sign(data.signed_error_c[worst]) * (error_limit - 1.15)
    ax_e.annotate(t["err_max"].format(value=n(data.signed_error_c[worst], sign=True), note=start_note),
                  xy=(data.t_min[worst], data.signed_error_c[worst]), xytext=(data.t_min[worst] + layout.err_note_dx, note_y),
                  fontsize=8.5, color=C_RED, va="center", arrowprops=dict(arrowstyle="->", color=C_RED, lw=.8))

    # Scatter prediction vs D6T
    sample = data.iloc[::10]
    motor_view, cool_view = sample[sample.t_s <= t_stop_s], sample[sample.t_s > t_stop_s]
    low, high = layout.scatter_range or (
        math.floor(min(data.d6t_temp_c.min(), data.predicted_temp_c.min())) - 2,
        math.ceil(max(data.d6t_temp_c.max(), data.predicted_temp_c.max())) + 2)
    xs = np.array([low, high])
    ax_s.fill_between(xs, xs - ERROR_BANDS_C[2], xs + ERROR_BANDS_C[2], color=BAND_FILLS[2], lw=0)
    ax_s.fill_between(xs, xs - ERROR_BANDS_C[0], xs + ERROR_BANDS_C[0], color=BAND_FILLS[0], lw=0)
    ax_s.plot(xs, xs, color="#8996a3", ls="--", lw=1)
    ax_s.scatter(cool_view.d6t_temp_c, cool_view.predicted_temp_c, s=3, color=C_BLUE, alpha=.35, lw=0, label=t["cooling"], rasterized=True)
    ax_s.scatter(motor_view.d6t_temp_c, motor_view.predicted_temp_c, s=3, color=C_LOAD, alpha=.5, lw=0, label=t["motor"], rasterized=True)
    ax_s.set(xlim=(low, high), ylim=(low, high), xlabel=t["scatter_x"], ylabel=t["scatter_y"], aspect="equal")
    ax_s.set_title(t["scatter_title"])
    ax_s.legend(loc="upper left", frameon=False, markerscale=4, fontsize=9)
    ax_s.text(.97, .05, f"r = {n(total['correlation_d6t_pred'], 4)}", transform=ax_s.transAxes, ha="right", fontsize=9, color=MUTED)
    ax_s.grid(True)

    # Error distribution
    hist_limit = math.ceil(total["max_abs_error_c"] * 2) / 2
    hist_low, hist_high = layout.hist_range or (-hist_limit, hist_limit)
    edges = np.arange(hist_low, hist_high + .01, .1)
    peak_density = max(np.histogram(frame.signed_error_c, bins=edges, density=True)[0].max() for frame in (motor, cool))
    for frame, color, label, stats in ((motor, C_LOAD, t["motor"], s_motor), (cool, C_BLUE, t["cooling"], s_cool)):
        ax_h.hist(frame.signed_error_c, bins=edges, density=True, color=color, alpha=.55, lw=0,
                  label=t["hist_label"].format(phase=label, bias=n(stats["bias_c"], sign=True)))
        ax_h.axvline(stats["bias_c"], color=color, lw=1.4, ls="--")
    ax_h.axvline(0, color="#8996a3", lw=.9)
    ax_h.set(xlim=(hist_low, hist_high), ylim=layout.hist_ylim or (0, peak_density * 1.6), xlabel=t["hist_x"], ylabel=t["hist_y"])
    ax_h.set_title(t["hist_title"])
    if layout.boxed_hist_legend:
        ax_h.legend(loc="upper right", frameon=True, facecolor="white", framealpha=.92, edgecolor="none", fontsize=8.5)
    else:
        ax_h.legend(loc="upper right", frameon=False, fontsize=8.5)
    ax_h.grid(True, axis="y")
    ax_h.yaxis.set_major_formatter(axis_number)

    # Cumulative and sliding MAE
    ax_m.axvline(t_stop_min, color=stop_color, ls="--", lw=1.1)
    ax_m.plot(view.t_min, rolling_mae, color=C_LOAD, lw=1.3, label=t["mae_rolling"])
    ax_m.plot(view.t_min, view.cumulative_mae_c, color=INK, lw=2, label=t["mae_cumulative"].format(value=n(total["mae_c"])))
    ax_m.axhline(total["mae_c"], color=INK, ls=":", lw=.9)
    mae_top = layout.mae_ylim if layout.mae_ylim is not None else math.ceil(np.nanmax(rolling_mae) * 1.2 * 2) / 2
    ax_m.set(ylim=(0, mae_top), ylabel="MAE (°C)", xlabel=t["mae_x"])
    ax_m.set_xticks(range(0, int(x_end) + 1, 20))
    ax_m.yaxis.set_major_formatter(axis_number)
    ax_m.set_title(t["mae_title"])
    ax_m.legend(loc="upper right", frameon=False, fontsize=8.5)
    ax_m.grid(True, axis="y")

    cooling_min = n(s_cool["duration_s"] / 60, 0)
    fig.text(.065, .047, t["note_errors"], fontsize=9, color=MUTED)
    fig.text(.065, .028, t[f"note_time_{time_note}"], fontsize=9, color=MUTED)
    fig.text(.065, .009, t[f"note_closing_{closing_note}"].format(duration=minsec(t_stop_s), cooling=cooling_min), fontsize=9, color=MUTED)
    suffix = "" if lang == "fr" else f"_{lang}"
    for extension in ("png", "svg"):
        fig.savefig(out_dir / f"{stem}{suffix}.{extension}", dpi=150)
    plt.close(fig)
