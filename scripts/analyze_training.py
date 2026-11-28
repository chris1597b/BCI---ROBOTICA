"""Extract quality-gated EEGProc features from a labeled training export."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.bci.training_analysis import analyze_training_csv  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze a labeled browser EEG training CSV")
    parser.add_argument("input_csv", type=Path)
    parser.add_argument("--sample-rate", type=float, required=True, help="declared device RAW rate in Hz")
    parser.add_argument("--output-dir", type=Path, default=Path("data/processed/training"))
    args = parser.parse_args(argv)
    try:
        paths = analyze_training_csv(args.input_csv, args.output_dir, args.sample_rate)
    except (OSError, ValueError, ImportError) as exc:
        parser.exit(2, f"Training analysis failed: {exc}\n")
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
