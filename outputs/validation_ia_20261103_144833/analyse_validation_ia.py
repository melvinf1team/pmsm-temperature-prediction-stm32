"""Plot the 3 November 2026 AI validation session started at 14:48, in French and English, without changing its CSV file."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent))
import validation_ia_figure as vif

SOURCE = ROOT / "validation" / "validation_ia_20261103_144833_216804.csv"
MODEL_METADATA = ROOT / "firmware_validation" / "AI_Model" / "metadata.json"

SESSION_START = datetime(2026, 11, 3, 14, 48, 33)  # from the CSV file name
COMPARISON_WINDOW_S = 1428.5  # motor duration of the 11:28 session, for a like-for-like window

# Ridge export copied to AI_Model at 14:45 and compiled into firmware_validation.elf at 14:47:16
# (the ELF contains only this ID); the session started at 14:48:33.
MODEL = {
    "library_id": "6ae8b8a9c2695a65a3885adf", "algorithm": "NanoEdge Ridge",
    "export_date": "2026-11-02T16:22:01.181886", "nanoedge_score": 0.9632, "nanoedge_main_kpi": 0.9884,
    "estimated_flash_bytes": 672, "estimated_ram_bytes": 464,
}

LAYOUT = vif.Layout(temp_ylim=(16, 84), temp_note_y=81.5, temp_stop_y=70, peak_note_x=28, cool_label_dx=25,
                    zoom_rect=(.64, .60, .34, .33))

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

data = vif.load_session(SOURCE)
phase = vif.split_phases(data)
t_stop_s, motor, cool = phase.t_stop_s, phase.motor, phase.cool
stop_clock = SESSION_START + timedelta(seconds=t_stop_s)

total, s_motor, s_cool = vif.summarize(data), vif.summarize(motor), vif.summarize(cool)
settled = data[(data.t_s >= 60) & (data.index <= phase.stop_index)]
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

vif.check_headline_figures(SOURCE, data, total)

summary = {
    "source": str(SOURCE),
    "model": MODEL,
    "session": {
        "start": SESSION_START.isoformat(), "end_estimate": (SESSION_START + timedelta(seconds=float(data.t_s.iloc[-1]))).isoformat(),
        "rows": total["rows"], "duration_s": float(data.t_s.iloc[-1]),
        "rows_per_second_gui_clock": float(len(data) / data.elapsed_s.iloc[-1]),
        "first_load_command_s": phase.first_drive_s, "motor_stop_s": t_stop_s, "motor_stop_clock": stop_clock.isoformat(),
    },
    "all": total, "motor_phase": s_motor, "cooldown_phase": s_cool,
    "motor_phase_after_first_minute": vif.summarize(settled),
    "first_window_same_duration_as_1128_session": {"window_s": COMPARISON_WINDOW_S, **vif.summarize(comparison_window)},
    "max_error": {"t_s": float(data.t_s[worst]), "signed_c": float(data.signed_error_c[worst]), "d6t_c": float(data.d6t_temp_c[worst])},
    "d6t_peak": {"t_s": float(data.t_s[peak]), "d6t_c": float(data.d6t_temp_c[peak]), "pred_c": float(data.predicted_temp_c[peak])},
    "load": {"motor_phase_min_driven_a": phase.load_low_a, "motor_phase_max_a": phase.load_high_a,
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

for lang in vif.LANGUAGES:
    vif.render(lang, data, phase, total, s_motor, s_cool, session_start=SESSION_START, model=MODEL, out_dir=OUT,
               stem="validation_ia_20261103_144833", layout=LAYOUT, time_tag=True)
print(json.dumps({"model": MODEL, "all": total, "motor": s_motor, "cooldown": s_cool, "settled_motor": vif.summarize(settled),
                  "stop_s": t_stop_s, "max_error": summary["max_error"], "d6t_peak": summary["d6t_peak"],
                  "bias_by_time_since_motor_stop": by_cooling_time}, ensure_ascii=False, indent=1))
