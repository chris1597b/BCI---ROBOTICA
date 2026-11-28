"""Exploratory threshold fitting must not peek at the held-out cycles."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import unittest

from backend.bci.calibration import calibrate_attention


class CalibrationTests(unittest.TestCase):
    def test_fit_uses_development_and_reports_untouched_holdout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            features = root / "features.csv"
            with features.open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(["cycle", "phase", "split", "window_start_sample", "attention_median"])
                for cycle in range(1, 7):
                    split = "development" if cycle <= 4 else "holdout"
                    rest, focus = (20, 80) if cycle <= 4 else (95, 30)
                    writer.writerow([cycle, "rest", split, cycle * 1000, rest])
                    writer.writerow([cycle, "focus", split, cycle * 1000 + 500, focus])
                writer.writerow([6, "focus", "holdout", 7000, ""])
            qc = root / "qc.json"
            qc.write_text(json.dumps({
                "completed_six_cycle_session": True,
                "ready_for_threshold_exploration": True,
                "holdout_start_cycle": 5,
            }), encoding="utf-8")
            result = calibrate_attention(features, qc, root / "calibration.json")
            report = json.loads(result.read_text(encoding="utf-8"))
            self.assertEqual((report["threshold_on"], report["threshold_off"]), (80, 79))
            self.assertEqual(report["development"]["rest_false_activation_rate"], 0)
            self.assertEqual(report["development"]["focus_detection_rate"], 1)
            self.assertEqual(report["holdout"]["rest_false_activation_rate"], 1)
            self.assertEqual(report["holdout"]["focus_detection_rate"], 0)
            self.assertFalse(report["applied_to_live_control"])
            self.assertEqual(report["excluded_windows_missing_attention"], 1)

    def test_rejects_partial_session(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "features.csv").write_text("cycle,phase,split,window_start_sample,attention_median\n", encoding="utf-8")
            (root / "qc.json").write_text(json.dumps({
                "completed_six_cycle_session": False,
                "ready_for_threshold_exploration": False,
                "holdout_start_cycle": None,
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "complete six-cycle"):
                calibrate_attention(root / "features.csv", root / "qc.json", root / "out.json")


if __name__ == "__main__":
    unittest.main()
