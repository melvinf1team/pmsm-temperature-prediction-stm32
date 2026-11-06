"""Plot the 3 November 2026 AI validation session (11:28), in French and English, without changing its CSV file."""
from datetime import datetime, timedelta
from pathlib import Path
import json
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
sys.path.insert(0, str(OUT.parent))
import validation_ia_figure as vif

SOURCE = ROOT / "validation" / "validation_ia_20261103_112801_443391.csv"
FAULT_REPORT = ROOT / "validation" / "validation_ia_20261103_112801_443391_fault_115151.txt"

SESSION_START = datetime(2026, 11, 3, 11, 28, 1)  # from the CSV file name
FAULT_WALL_CLOCK = datetime(2026, 11, 3, 11, 51, 51)  # from the fault report name

# AI_Model/metadata.json describes the current export, not necessarily this session's:
# the figures below are pinned to the CNNR export flashed for the 11:28 session.
MODEL = {
    "library_id": "6ae9b62d12301dde43123dc7", "algorithm": "NanoEdge CNNR",
    "export_date": "2026-11-03T10:23:41.258850", "nanoedge_score": 0.9844, "nanoedge_main_kpi": 0.9971,
    "estimated_flash_bytes": 35916, "estimated_ram_bytes": 712,
}
LAYOUT = vif.Layout(temp_ylim=(14, 66), temp_note_y=64.5, temp_stop_y=55, peak_note_x=4, cool_label_dx=15,
                    zoom_rect=(.53, .50, .44, .38), zoom_ylim=(15, 57), err_ylim=4.2, err_note_y=-3.55,
                    scatter_range=(17, 56), hist_range=(-4, 3), hist_ylim=(0, 1.75), mae_ylim=2.6,
                    boxed_hist_legend=False)


data = vif.load_session(SOURCE)
phase = vif.split_phases(data)
t_stop_s, motor, cool = phase.t_stop_s, phase.motor, phase.cool
fault_offset_s = (FAULT_WALL_CLOCK - SESSION_START).total_seconds()
assert abs(t_stop_s - fault_offset_s) < 5, "Load stop does not match the fault report time"

total, s_motor, s_cool = vif.summarize(data), vif.summarize(motor), vif.summarize(cool)
worst = data.absolute_error_c.idxmax()
peak = data.d6t_temp_c.idxmax()
temperature_bins = pd.cut(data.d6t_temp_c, [18, 25, 30, 35, 40, 45, 50, 54])
by_temperature = {
    str(interval): {"rows": int(len(group)), "bias_c": float(group.signed_error_c.mean()), "mae_c": float(group.absolute_error_c.mean())}
    for interval, group in data.groupby(temperature_bins, observed=True)
}
vif.check_headline_figures(SOURCE, data, total)

summary = {
    "source": str(SOURCE),
    "fault_report": str(FAULT_REPORT),
    "model": MODEL,
    "session": {
        "start": SESSION_START.isoformat(), "end_estimate": (SESSION_START + timedelta(seconds=float(data.t_s.iloc[-1]))).isoformat(),
        "rows": total["rows"], "duration_s": float(data.t_s.iloc[-1]),
        "rows_per_second_gui_clock": float(len(data) / data.elapsed_s.iloc[-1]),
        "motor_stop_s": t_stop_s, "fault_report_offset_s": fault_offset_s,
    },
    "all": total, "motor_phase": s_motor, "cooldown_phase": s_cool,
    "max_error": {"t_s": float(data.t_s[worst]), "signed_c": float(data.signed_error_c[worst]), "d6t_c": float(data.d6t_temp_c[worst])},
    "d6t_peak": {"t_s": float(data.t_s[peak]), "d6t_c": float(data.d6t_temp_c[peak]), "pred_c": float(data.predicted_temp_c[peak])},
    "load": {"motor_phase_min_driven_a": phase.load_low_a, "motor_phase_max_a": phase.load_high_a,
             "motor_phase_mean_a": float(motor.load_setpoint_a.mean()), "cooldown_a": float(cool.load_setpoint_a.mean())},
    "bias_by_d6t_range": by_temperature,
    "notes": [
        "Error = predicted - D6T: a negative value means the AI underestimates the D6T reading.",
        "CSV timestamps are stamped in packets of about ten rows per second by the GUI; the time axis interpolates inside each packet.",
        "Rows arrive at about 10.03 per GUI second, 0.3 % above the nominal 10 Hz, so the GUI clock is used as time reference.",
        "The motor stopped at 11:51:51 on #FAULT,D6T_UNAVAILABLE (see the fault report): the rest of the session is passive cooling.",
        "Speed is not recorded in the CSV: only the 0.05 A load command identifies the motor phase.",
        "Only 24 minutes of the session are under load; the cooling phase is not representative of operation under load.",
        "Error colour thresholds (0.5, 1.0, 1.5 C) are those of temperature_validation_gui.py.",
    ],
}
(OUT / "mesures_validation_ia_20261103.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

for lang in vif.LANGUAGES:
    vif.render(lang, data, phase, total, s_motor, s_cool, session_start=SESSION_START, model=MODEL, out_dir=OUT,
               stem="validation_ia_20261103", layout=LAYOUT, fault="D6T_UNAVAILABLE", stop_clock=FAULT_WALL_CLOCK,
               time_note="second", closing_note="short")

print(json.dumps({"model": summary["model"], "all": total, "motor": s_motor, "cooldown": s_cool,
                  "stop_s": t_stop_s, "max_error": summary["max_error"], "d6t_peak": summary["d6t_peak"]}, ensure_ascii=False, indent=1))
