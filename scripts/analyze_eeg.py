"""Command line entry point for offline EEGProc analysis."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys


# Support `python scripts/analyze_eeg.py` from any working directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.bci.analysis import analyze_csv  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze a saved NeuroSky RAW EEG capture")
    parser.add_argument("input_csv", type=Path, help="CSV with sample_index,received_monotonic,Fp1")
    parser.add_argument(
        "--sample-rate",
        type=float,
        required=True,
        help="Declared RAW sample rate in Hz (not estimated from TCP arrival times)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/processed"),
        help="Directory for filtered.csv, bandpowers.csv, entropy.csv, metadata.json",
    )
    args = parser.parse_args(argv)
    try:
        paths = analyze_csv(args.input_csv, args.output_dir, args.sample_rate)
    except (OSError, ValueError, ImportError) as exc:
        parser.exit(2, f"Analysis failed: {exc}\n")
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
