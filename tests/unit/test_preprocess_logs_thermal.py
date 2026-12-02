"""Tests for the thermal preprocessing (D6T - EWMA DS18B20, 20 loss-related EWMAs)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pretraitement import preprocess_logs_ewma as ewma  # noqa: E402
from pretraitement import preprocess_logs_thermal as thermal  # noqa: E402

SPANS_10HZ = [6600, 16800, 31800, 47400]

ROWS = {
    "stm32_time_ms": [0, 100, 200, 300],
    "d6t_temp_c": [24.0, 24.5, float("nan"), 25.5],
    "ds18b20_temp_c": [23.0, float("nan"), 23.2, 23.3],
    "motor_ud_v": [1.0, 1.1, 1.2, 1.3],
    "motor_uq_v": [2.0, 2.1, 2.2, 2.3],
    "motor_speed_mech_rpm": [600.0, 650.0, 700.0, 750.0],
    "motor_id_a": [0.1, 0.2, 0.3, 0.4],
    "motor_iq_a": [0.4, 0.5, 0.6, 0.7],
    "load_setpoint_a": [0.05, 0.05, 0.15, 0.15],
}


def synthetic_log(seconds=600, start_rise=0.0, seed=0, ambient=22.0):
    """10 Hz log whose rise follows the EWMA of i_s^2, as a crude thermal model."""
    rng = np.random.default_rng(seed)
    rows = seconds * 10
    rpm = np.repeat(rng.uniform(3000.0, 4000.0, rows // 30 + 1), 30)[:rows]
    iq = np.repeat(rng.uniform(4.0, 7.0, rows // 40 + 1), 40)[:rows]
    brake = np.repeat(rng.uniform(0.10, 0.20, rows // 40 + 1), 40)[:rows]
    # Motor stopped during the first 10 s, as in a log started with a cold motor.
    stopped = np.arange(rows) < 100
    rpm[stopped] = 0.0
    iq[stopped] = 0.0
    brake[stopped] = 0.05
    frame = pd.DataFrame({
        "stm32_time_ms": np.arange(rows) * 100.0,
        "ds18b20_temp_c": ambient + 0.001 * np.arange(rows) / 10.0,
        "motor_ud_v": rng.normal(1.0, 0.2, rows),
        "motor_uq_v": 0.004 * rpm + rng.normal(0.0, 0.3, rows),
        "motor_speed_mech_rpm": rpm,
        "motor_id_a": rng.normal(0.0, 0.02, rows),
        "motor_iq_a": iq,
        "load_setpoint_a": brake,
    })
    heat = pd.Series(iq ** 2).ewm(span=6600, adjust=False).mean().to_numpy()
    frame["d6t_temp_c"] = frame["ds18b20_temp_c"] + start_rise + 0.5 * heat
    return frame


def run(frame: pd.DataFrame, name="daq_log_test.csv", **kwargs):
    """Return (output frame, summary, evaluation rows, stdout) for one log."""
    kwargs.setdefault("output_period_s", 0.0)
    with tempfile.TemporaryDirectory() as directory:
        workdir = Path(directory)
        source = workdir / name
        frame.to_csv(source, sep=";", index=False)
        out_dir = workdir / "out"
        out_dir.mkdir()
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            summary, rows = thermal.process_file(source, out_dir, write_header=True, **kwargs)
        return pd.read_csv(out_dir / name, sep=";"), summary, rows, stdout.getvalue()


class ThermalPreprocessingTests(unittest.TestCase):
    def test_target_is_rise_above_the_ambient_ewma(self):
        frame = pd.DataFrame(ROWS)
        out, _, _, _ = run(frame)
        self.assertEqual(out.columns[0], "rise_t_c")
        ambient_ref = frame["ds18b20_temp_c"].ewm(span=31800, adjust=False).mean()
        # Row 1 (no ambient) and row 2 (no D6T) are dropped.
        expected = frame["d6t_temp_c"] - ambient_ref
        np.testing.assert_allclose(out["rise_t_c"], expected.iloc[[0, 3]], atol=1e-6)

    def test_ambient_reference_lags_a_room_change(self):
        frame = synthetic_log(seconds=1200)
        frame.loc[frame.index >= 3000, "ds18b20_temp_c"] += 3.0
        frame["d6t_temp_c"] = 30.0
        out, _, _, _ = run(frame, include_temperatures=True)
        just_after = out.iloc[3001]
        # The raw ambient jumped by 3 degC; its 26-minute EWMA has barely moved.
        self.assertGreater(just_after["ds18b20_temp_c"] - just_after["ambient_ref_c"], 2.9)
        self.assertAlmostEqual(
            just_after["rise_t_c"], 30.0 - just_after["ambient_ref_c"], places=5
        )

    def test_features_are_the_20_loss_related_ewmas(self):
        frame = pd.DataFrame(ROWS)
        out, _, _, _ = run(frame)
        features = list(out.columns[1:])
        self.assertEqual(features, thermal.thermal_feature_columns(SPANS_10HZ))
        self.assertEqual(len(features), 20)
        for excluded in ("ds18b20_temp_c", "motor_id_a", "motor_ud_v", "speed_current", "speed_power"):
            self.assertFalse(any(name.startswith(excluded) for name in features), excluded)
        self.assertTrue(all("_ewma_" in name for name in features))

        i_s2 = frame["motor_id_a"] ** 2 + frame["motor_iq_a"] ** 2
        expected = i_s2.ewm(span=47400, adjust=False).mean().iloc[[0, 3]]
        np.testing.assert_allclose(out["i_s2_ewma_47400"], expected, rtol=1e-5)

    def test_same_ewma_values_as_the_55_feature_preprocessing(self):
        frame = pd.DataFrame(ROWS)
        out, _, _, _ = run(frame)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "daq_log_test.csv"
            frame.to_csv(source, sep=";", index=False)
            ewma.process_file(source, Path(directory), True, False, None)
            reference = pd.read_csv(source, sep=";")
        # The 55-feature output keeps rows 0, 1 and 3 (valid D6T); this one rows 0 and 3.
        shared = [name for name in out.columns[1:] if name in reference.columns]
        self.assertEqual(len(shared), 16)
        np.testing.assert_allclose(out[shared], reference.iloc[[0, 2]][shared], rtol=1e-6)

    def test_one_row_per_output_period(self):
        frame = synthetic_log(seconds=60)
        out, summary, _, _ = run(frame, output_period_s=1.0)
        self.assertEqual(len(out), 60)
        self.assertEqual(summary["rows"], 60)
        out_all, _, _, _ = run(frame, output_period_s=0.0)
        self.assertEqual(len(out_all), 600)
        # Decimation keeps the EWMAs computed on every sample.
        np.testing.assert_allclose(out.to_numpy(), out_all.iloc[::10].to_numpy())

    def test_output_step(self):
        self.assertEqual(thermal.output_step(10.0, 1.0), 10)
        self.assertEqual(thermal.output_step(10.0, 0.0), 1)
        self.assertEqual(thermal.output_step(2.0, 0.1), 1)

    def test_optional_columns_come_after_the_features(self):
        out, _, _, _ = run(pd.DataFrame(ROWS), include_time_ms=True, include_temperatures=True)
        self.assertEqual(out.columns[1], "stm32_time_ms")
        self.assertEqual(list(out.columns[-3:]), ["d6t_temp_c", "ds18b20_temp_c", "ambient_ref_c"])
        self.assertEqual(len(out.columns), 1 + 1 + 20 + 3)

    def test_warm_start_is_reported(self):
        _, summary, _, stdout = run(synthetic_log(seconds=30, start_rise=8.0))
        self.assertGreater(summary["initial_rise"], 7.9)
        self.assertIn("not at room temperature", stdout)
        _, _, _, stdout = run(synthetic_log(seconds=30))
        self.assertNotIn("not at room temperature", stdout)

    def test_motor_starts_are_counted(self):
        speed = pd.Series([0.0, 0.0, 1500.0, 1600.0, 0.0, float("nan"), 1200.0])
        self.assertEqual(thermal.count_motor_starts(speed), 2)
        self.assertEqual(thermal.count_motor_starts(pd.Series([1500.0, 0.0])), 1)
        self.assertEqual(thermal.count_motor_starts(pd.Series([], dtype=float)), 0)

    def test_leave_one_log_out_evaluation(self):
        logs = [
            run(synthetic_log(seconds=900, seed=seed), name=f"daq_log_{seed}.csv", output_period_s=1.0)
            for seed in range(3)
        ]
        rows_by_file = [(f"daq_log_{seed}.csv", log[2]) for seed, log in enumerate(logs)]
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            results = thermal.evaluate_leave_one_log_out(
                rows_by_file, thermal.thermal_feature_columns(SPANS_10HZ), alpha=1e-6
            )
        self.assertEqual([r["file"] for r in results], [name for name, _ in rows_by_file])
        # The synthetic rise is a linear function of an input: held-out logs are predicted well.
        self.assertTrue(all(r["mae"] < 0.2 for r in results), results)
        self.assertIn("Leave-one-log-out", stdout.getvalue())

        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                thermal.evaluate_leave_one_log_out(rows_by_file[:1], thermal.thermal_feature_columns(SPANS_10HZ)),
                [],
            )

    def test_feature_order_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = thermal.write_feature_order(Path(directory), SPANS_10HZ)
            lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(path.name, "feature_order_thermal.txt")
        self.assertEqual(lines, thermal.thermal_feature_columns(SPANS_10HZ))
        self.assertEqual(lines[0], "motor_uq_v_ewma_6600")
        self.assertEqual(lines[-1], "i_s2_ewma_47400")

    def test_main_writes_files_and_evaluates(self):
        with tempfile.TemporaryDirectory() as directory:
            workdir = Path(directory)
            for seed in range(2):
                synthetic_log(seconds=120, seed=seed).to_csv(
                    workdir / f"daq_log_{seed}.csv", sep=";", index=False
                )
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                thermal.main([
                    "--input-dir", str(workdir),
                    "--output-dir", str(workdir / "out"),
                    "--evaluate",
                ])
            written = sorted(path.name for path in (workdir / "out").iterdir())
            first = pd.read_csv(workdir / "out" / "daq_log_0.csv", sep=";", header=None)
        self.assertEqual(written, ["daq_log_0.csv", "daq_log_1.csv", "feature_order_thermal.txt"])
        self.assertEqual(first.shape, (120, 21))
        self.assertIn("Coverage while the motor runs", stdout.getvalue())
        self.assertIn("Leave-one-log-out", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
