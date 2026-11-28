"""Labeled training import and trial-safe EEGProc feature extraction."""

from __future__ import annotations

import csv
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

from backend.bci.training_analysis import analyze_training_csv, read_training_csv


HEADER = [
    "sample_index", "elapsed_ms", "received_at_iso", "Fp1", "phase", "cycle",
    "signal_quality", "attention", "meditation", "target_present",
    "target_count", "response_count", "answer_correct",
]


def write_training(path: Path, fs: int = 128, seconds_per_phase: int = 7) -> None:
    index = 0
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(HEADER)
        for cycle in range(1, 7):
            for phase in ("rest", "focus"):
                for offset in range(fs * seconds_per_phase):
                    frequency = 10 if phase == "rest" else 18
                    signal = 100 * math.sin(2 * math.pi * frequency * offset / fs)
                    quality = 200 if cycle == 2 and phase == "rest" and offset == fs * seconds_per_phase // 2 else 0
                    writer.writerow([
                        index, index * 1000 / fs, "2026-11-26T00:00:00Z", signal,
                        phase, cycle, quality, 25 if phase == "rest" else 80,
                        40, int(phase == "focus"), 0, 0, 1 if phase == "focus" else "",
                    ])
                    index += 1


class TrainingImportTests(unittest.TestCase):
    def test_rejects_missing_columns_and_bad_phase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "training.csv"
            path.write_text("sample_index,Fp1\n0,1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "missing columns"):
                read_training_csv(path)
            with path.open("w", encoding="utf-8", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(HEADER)
                writer.writerow([0, 0, "t", 1, "unknown", 1, 0, 40, 50, 0, 0, 0, ""])
            with self.assertRaisesRegex(ValueError, "invalid phase"):
                read_training_csv(path)


@unittest.skipUnless(
    importlib.util.find_spec("pandas") is not None
    and importlib.util.find_spec("eegproc") is not None,
    "EEGProc optional dependencies are not installed",
)
class TrainingEEGProcTests(unittest.TestCase):
    def test_windows_respect_quality_phase_and_holdout_cycles(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "session.csv"
            write_training(source)
            paths = analyze_training_csv(source, Path(temporary) / "processed", 128)
            qc = json.loads(paths["qc"].read_text(encoding="utf-8"))
            self.assertEqual(qc["holdout_start_cycle"], 5)
            self.assertTrue(qc["completed_six_cycle_session"])
            self.assertTrue(qc["ready_for_threshold_exploration"])
            self.assertEqual(qc["sample_rate_source"], "explicit_argument")
            with paths["features"].open("r", encoding="utf-8", newline="") as output:
                rows = list(csv.DictReader(output))
            self.assertEqual(len(rows), 11)
            self.assertFalse(any(row["cycle"] == "2" and row["phase"] == "rest" for row in rows))
            self.assertTrue(all(row["split"] == ("holdout" if int(row["cycle"]) >= 5 else "development") for row in rows))
            self.assertTrue(all(int(row["window_end_sample"]) > int(row["window_start_sample"]) for row in rows))
            self.assertTrue(all("Fp1_alpha" in row and "Fp1_entropy" in row for row in rows))

    def test_partial_session_has_no_holdout_or_ready_flag(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "partial.csv"
            write_training(source)
            with source.open("r", encoding="utf-8", newline="") as input_file:
                rows = list(csv.DictReader(input_file))
            # The final response was never submitted, though EEG was recorded.
            for row in rows:
                if row["cycle"] == "6" and row["phase"] == "focus":
                    row["answer_correct"] = ""
            with source.open("w", encoding="utf-8", newline="") as output:
                writer = csv.DictWriter(output, fieldnames=HEADER)
                writer.writeheader()
                writer.writerows(rows)
            paths = analyze_training_csv(source, Path(temporary) / "out", 128)
            qc = json.loads(paths["qc"].read_text(encoding="utf-8"))
            self.assertIsNone(qc["holdout_start_cycle"])
            self.assertFalse(qc["completed_six_cycle_session"])
            self.assertFalse(qc["ready_for_threshold_exploration"])


if __name__ == "__main__":
    unittest.main()
