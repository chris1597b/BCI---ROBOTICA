"""Offline EEGProc analysis of a NeuroSky RAW capture.

This module is deliberately separate from acquisition and the command engine.
EEGProc and pandas are imported only when analysis is requested.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import warnings


WINDOW_SECONDS = 4.0
WINDOW_OVERLAP = 0.5
# The highest default EEGProc 2.0 band is gamma (30–45 Hz).
HIGHEST_DEFAULT_BAND_HZ = 45.0
REQUIRED_COLUMNS = ("sample_index", "received_monotonic", "Fp1")


@dataclass(frozen=True)
class Capture:
    sample_indices: tuple[int, ...]
    fp1: tuple[float, ...]
    first_received_monotonic: float
    last_received_monotonic: float


def validate_sample_rate(sample_rate: float) -> float:
    """Require a declared sampling rate able to represent all default bands."""
    if isinstance(sample_rate, bool):
        raise ValueError("sample_rate must be a finite number in Hz")
    try:
        fs = float(sample_rate)
    except (TypeError, ValueError) as exc:
        raise ValueError("sample_rate must be a finite number in Hz") from exc
    if not math.isfinite(fs) or fs <= 0:
        raise ValueError("sample_rate must be a positive finite number in Hz")
    if fs <= 2 * HIGHEST_DEFAULT_BAND_HZ:
        raise ValueError(
            f"sample_rate must exceed {2 * HIGHEST_DEFAULT_BAND_HZ:g} Hz "
            "to include the default 45 Hz gamma band"
        )
    return fs


def read_capture_csv(input_csv: str | Path) -> Capture:
    """Read a contiguous single-channel capture without deriving time from TCP."""
    path = Path(input_csv)
    indices: list[int] = []
    values: list[float] = []
    first_received: float | None = None
    previous_received: float | None = None

    with path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = reader.fieldnames
        if fieldnames is None or len(fieldnames) != len(set(fieldnames)):
            raise ValueError("capture CSV needs a header without duplicate columns")
        missing = set(REQUIRED_COLUMNS) - set(fieldnames)
        if missing:
            raise ValueError(f"capture CSV is missing columns: {', '.join(sorted(missing))}")

        for row_number, row in enumerate(reader, start=2):
            try:
                index = int(row["sample_index"])
                received = float(row["received_monotonic"])
                raw = float(row["Fp1"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid numeric value at CSV row {row_number}") from exc
            if index < 0 or not math.isfinite(received) or not math.isfinite(raw):
                raise ValueError(f"non-finite value or negative sample index at CSV row {row_number}")
            if indices and index != indices[-1] + 1:
                raise ValueError(f"sample_index is not contiguous at CSV row {row_number}")
            if previous_received is not None and received < previous_received:
                raise ValueError(f"received_monotonic decreases at CSV row {row_number}")
            if first_received is None:
                first_received = received
            previous_received = received
            indices.append(index)
            values.append(raw)

    if not indices:
        raise ValueError("capture CSV contains no EEG samples")
    assert first_received is not None and previous_received is not None
    return Capture(tuple(indices), tuple(values), first_received, previous_received)


def analyze_csv(
    input_csv: str | Path,
    output_dir: str | Path,
    sample_rate: float,
) -> dict[str, Path]:
    """Filter RAW Fp1, compute band powers and entropy, and save CSV/JSON files.

    ``sample_rate`` must come from the device configuration or an independent
    measurement. Arrival timestamps in the CSV are never treated as sample time.
    """
    fs = validate_sample_rate(sample_rate)
    capture = read_capture_csv(input_csv)
    minimum_samples = round(fs * WINDOW_SECONDS)
    if len(capture.fp1) < minimum_samples:
        raise ValueError(
            f"capture needs at least {minimum_samples} samples "
            f"({WINDOW_SECONDS:g} seconds at {fs:g} Hz) for one PSD window"
        )

    try:
        import pandas as pd
        from eegproc import (
            FREQUENCY_BANDS,
            bandpass_filter,
            psd_bandpowers,
            shannons_entropy,
        )
    except ImportError as exc:
        raise ImportError(
            "offline analysis requires pandas and EEGProc 2.x; "
            "install the optional analysis dependencies"
        ) from exc

    bands = dict(FREQUENCY_BANDS)
    highest_band = max(float(high) for _, high in bands.values())
    if fs <= 2 * highest_band:
        raise ValueError(f"sample_rate must exceed {2 * highest_band:g} Hz for EEGProc bands")

    raw = pd.DataFrame({"Fp1": capture.fp1})
    # A single electrode cannot be common-average re-referenced.
    # EEGProc 2.0 emits this CAR warning for a single channel even with
    # reref=False (its condition checks channel count in an unconditional elif).
    # Suppress only that known false positive; preserve all other warnings.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            message=r"reref=True ignored: only one channel present; CAR requires >= 2 channels\.",
            category=RuntimeWarning,
            module=r"eegproc\.preprocessing",
        )
        filtered = bandpass_filter(raw, fs, bands=bands, reref=False)
    bandpowers = psd_bandpowers(
        filtered,
        fs,
        bands=bands,
        window_sec=WINDOW_SECONDS,
        overlap=WINDOW_OVERLAP,
    )
    entropy = shannons_entropy(bandpowers, bands=bands)
    if len(filtered) != len(raw) or bandpowers.empty or entropy.empty:
        raise ValueError("EEGProc produced incomplete analysis output")

    filtered_output = filtered.copy()
    filtered_output.insert(0, "sample_index", capture.sample_indices)
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    paths = {
        "filtered": destination / "filtered.csv",
        "bandpowers": destination / "bandpowers.csv",
        "entropy": destination / "entropy.csv",
        "metadata": destination / "metadata.json",
    }
    filtered_output.to_csv(paths["filtered"], index=False)
    bandpowers.to_csv(paths["bandpowers"], index=False)
    entropy.to_csv(paths["entropy"], index=False)

    metadata = {
        "input_csv": str(Path(input_csv).resolve()),
        "sample_rate_hz": fs,
        "sample_rate_source": "explicit_argument",
        "sample_count": len(capture.fp1),
        "first_sample_index": capture.sample_indices[0],
        "last_sample_index": capture.sample_indices[-1],
        "nominal_duration_seconds": len(capture.fp1) / fs,
        "received_monotonic_span_seconds": (
            capture.last_received_monotonic - capture.first_received_monotonic
        ),
        "window_seconds": WINDOW_SECONDS,
        "window_overlap": WINDOW_OVERLAP,
        "bandpower_windows": len(bandpowers),
        "frequency_bands_hz": {name: [float(low), float(high)] for name, (low, high) in bands.items()},
        "single_channel_rereference": False,
    }
    paths["metadata"].write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return paths
