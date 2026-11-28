"""Explore an eSense threshold without changing live control configuration."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.bci.calibration import calibrate_attention  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fit and holdout-test a personal attention threshold")
    parser.add_argument("features_csv", type=Path)
    parser.add_argument("--qc", type=Path, help="QC JSON; defaults to sibling qc.json")
    parser.add_argument("--output", type=Path, help="report path; defaults to sibling calibration.json")
    args = parser.parse_args(argv)
    qc = args.qc or args.features_csv.with_name("qc.json")
    output = args.output or args.features_csv.with_name("calibration.json")
    try:
        result = calibrate_attention(args.features_csv, qc, output)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"Calibration failed: {exc}\n")
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
