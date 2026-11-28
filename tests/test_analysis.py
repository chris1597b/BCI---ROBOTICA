"""Validation and optional EEGProc smoke tests for offline analysis."""

from __future__ import annotations

import csv
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest

from backend.bci.analysis import analyze_csv, read_capture_csv, validate_sample_rate


def write_capture(path: Path, sample_rate: int = 128, seconds: int = 8) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(["sample_index", "received_monotonic", "Fp1"])
        for index in range(sample_rate * seconds):
            # Transport arrival time is intentionally batched; it is not sample time.
            received = 100.0 + (index // 32) * 0.25
            raw = 100.0 * math.sin(2.0 * math.pi * 10.0 * index / sample_rate)
            writer.writerow([index, received, raw])


class AnalysisValidationTests(unittest.TestCase):
    def test_sample_rate_must_be_finite_and_cover_default_bands(self) -> None:
        for invalid in (0, -1, 90, math.nan, math.inf, True, "bad"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_sample_rate(invalid)

    def test_rejects_short_capture_before_optional_import(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "short.csv"
            write_capture(source, seconds=2)
            with self.assertRaisesRegex(ValueError, "at least 512 samples"):
                analyze_csv(source, Path(temporary) / "out", 128)

    def test_rejects_sample_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "gap.csv"
            source.write_text(
                "sample_index,received_monotonic,Fp1\n0,100,1\n2,100,2\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "not contiguous"):
                read_capture_csv(source)

    def test_rejects_invalid_csv_header(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "missing.csv"
            source.write_text("sample_index,Fp1\n0,1\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "received_monotonic"):
                read_capture_csv(source)


@unittest.skipUnless(
    importlib.util.find_spec("pandas") is not None
    and importlib.util.find_spec("eegproc") is not None,
    "EEGProc optional analysis dependencies are not installed",
)
class EEGProcSmokeTests(unittest.TestCase):
    def test_writes_all_outputs_with_explicit_sample_rate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "raw.csv"
            write_capture(source)
            paths = analyze_csv(source, root / "processed", 128)
            self.assertTrue(all(path.is_file() for path in paths.values()))
            metadata = json.loads(paths["metadata"].read_text(encoding="utf-8"))
            self.assertEqual(metadata["sample_rate_hz"], 128)
            self.assertEqual(metadata["sample_count"], 1024)
            self.assertEqual(metadata["nominal_duration_seconds"], 8)
            self.assertGreater(metadata["bandpower_windows"], 0)
            self.assertNotEqual(metadata["received_monotonic_span_seconds"], 8)
            with paths["filtered"].open(newline="", encoding="utf-8") as filtered:
                columns = next(csv.reader(filtered))
            self.assertIn("Fp1_alpha", columns)
            self.assertEqual(columns[0], "sample_index")
            with paths["entropy"].open(newline="", encoding="utf-8") as entropy:
                self.assertIn("Fp1_entropy", next(csv.reader(entropy)))


if __name__ == "__main__":
    unittest.main()
