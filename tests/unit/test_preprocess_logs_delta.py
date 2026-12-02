"""Tests for the temperature-rise (D6T - DS18B20) preprocessing."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from pretraitement import preprocess_logs_delta as delta  # noqa: E402
from pretraitement import preprocess_logs_ewma as ewma  # noqa: E402

FIRMWARE_FEATURE_ORDER = PROJECT_ROOT / "firmware_validation" / "AI_Model" / "feature_order.txt"

ROWS = {
    "stm32_time_ms": [0, 100, 200, 300],
    "d6t_temp_c": [24.0, 24.5, float("nan"), 25.5],
    "ds18b20_temp_c": [23.0, float("nan"), 23.2, 23.3],
    "motor_ud_v": [1.0, 1.1, 1.2, 1.3],
    "motor_uq_v": [2.0, 2.1, 2.2, 2.3],
    "motor_speed_mech_rpm": [600.0, 650.0, 700.0, 750.0],
    "motor_id_a": [0.1, 0.2, 0.3, 0.4],
    "motor_iq_a": [0.4, 0.5, 0.6, 0.7],
}


def run(frame: pd.DataFrame, **kwargs) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (delta output, 55-feature output) for the same log."""
    with tempfile.TemporaryDirectory() as directory:
        workdir = Path(directory)
        source = workdir / "daq_log_test.csv"
        frame.to_csv(source, sep=";", index=False)
        out_delta = workdir / "delta"
        out_ewma = workdir / "ewma"
        out_delta.mkdir()
        out_ewma.mkdir()
        delta.process_file(source, out_delta, write_header=True, **kwargs)
        ewma.process_file(
            csv_file=source,
            output_dir=out_ewma,
            write_header=True,
            include_time_ms=False,
            forced_frequency_hz=None,
        )
        return (
            pd.read_csv(out_delta / source.name, sep=";"),
            pd.read_csv(out_ewma / source.name, sep=";"),
        )


class DeltaPreprocessingTests(unittest.TestCase):
    def test_target_is_rise_and_rows_without_both_temperatures_are_dropped(self):
        out, _ = run(pd.DataFrame(ROWS))
        self.assertEqual(out.columns[0], "delta_t_c")
        # Rows 1 (no ambient) and 2 (no D6T) are dropped.
        np.testing.assert_allclose(out["delta_t_c"], [1.0, 2.2], atol=1e-6)

    def test_features_are_the_55_vector_without_the_ambient_block(self):
        out, reference = run(pd.DataFrame(ROWS))
        features = list(out.columns[1:])
        self.assertEqual(len(features), delta.DELTA_FEATURE_COUNT)
        self.assertEqual(len(features), 50)
        self.assertFalse(any(name.startswith("ds18b20_temp_c") for name in features))
        self.assertEqual(features, list(reference.columns[1 + delta.AMBIENT_FEATURE_COUNT:]))
        # Same EWMA values as the 55-feature preprocessing on the kept rows. The
        # reference only drops the row without D6T: source rows 0 and 3 sit at 0 and 2.
        kept = reference.iloc[[0, 2]].reset_index(drop=True)
        np.testing.assert_allclose(out[features].to_numpy(), kept[features].to_numpy())

    def test_order_matches_the_firmware_vector_offset(self):
        firmware = [
            line.strip()
            for line in FIRMWARE_FEATURE_ORDER.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        spans = ewma.scaled_spans(10.0)
        self.assertEqual(delta.delta_feature_columns(spans), firmware[delta.AMBIENT_FEATURE_COUNT:])

    def test_optional_columns_come_after_the_features(self):
        out, _ = run(pd.DataFrame(ROWS), include_time_ms=True, include_temperatures=True)
        self.assertEqual(out.columns[1], "stm32_time_ms")
        self.assertEqual(list(out.columns[-2:]), ["d6t_temp_c", "ds18b20_temp_c"])
        self.assertEqual(len(out.columns), 1 + 1 + 50 + 2)

    def test_feature_order_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = delta.write_feature_order(Path(directory), ewma.scaled_spans(10.0))
            lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 50)
        self.assertEqual(lines[0], "motor_ud_v")


if __name__ == "__main__":
    unittest.main()
