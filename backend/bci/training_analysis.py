"""Offline quality-gated EEGProc features for a labeled browser training CSV.

`focus` and `rest` describe task conditions, not verified mental states. The
last two cycles of a six-cycle session are held out so overlapping feature
windows never cross the split.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
import json
import math
from pathlib import Path
import statistics
import warnings

from .analysis import WINDOW_OVERLAP, WINDOW_SECONDS, validate_sample_rate


TRANSITION_SECONDS = 1.0
REQUIRED_COLUMNS = (
    "sample_index", "elapsed_ms", "received_at_iso", "Fp1", "phase", "cycle",
    "signal_quality", "attention", "meditation", "target_present",
    "target_count", "response_count", "answer_correct",
)


@dataclass(frozen=True)
class TrainingSample:
    index: int
    elapsed_ms: float
    raw: float
    phase: str
    cycle: int
    quality: int | None
    attention: int | None
    meditation: int | None
    answer_correct: bool | None


def _optional_int(value: str | None, low: int, high: int, row_number: int, field: str) -> int | None:
    if value is None or value.strip() == "":
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"invalid {field} at row {row_number}") from exc
    if not low <= parsed <= high:
        raise ValueError(f"{field} out of range at row {row_number}")
    return parsed


def read_training_csv(input_csv: str | Path) -> list[TrainingSample]:
    samples: list[TrainingSample] = []
    with Path(input_csv).open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fields = reader.fieldnames
        if fields is None or len(fields) != len(set(fields)):
            raise ValueError("training CSV needs a header without duplicate columns")
        missing = set(REQUIRED_COLUMNS) - set(fields)
        if missing:
            raise ValueError(f"training CSV is missing columns: {', '.join(sorted(missing))}")
        for row_number, row in enumerate(reader, start=2):
            try:
                index = int(row["sample_index"])
                elapsed_ms = float(row["elapsed_ms"])
                raw = float(row["Fp1"])
                cycle = int(row["cycle"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid numeric value at row {row_number}") from exc
            if (
                index < 0 or cycle < 1 or not math.isfinite(elapsed_ms)
                or elapsed_ms < 0 or not math.isfinite(raw)
            ):
                raise ValueError(f"invalid range or non-finite value at row {row_number}")
            if samples and (index <= samples[-1].index or elapsed_ms < samples[-1].elapsed_ms):
                raise ValueError(f"sample_index or elapsed_ms is not increasing at row {row_number}")
            phase = (row["phase"] or "").strip()
            if phase not in ("rest", "focus", "response"):
                raise ValueError(f"invalid phase at row {row_number}: {phase!r}")
            samples.append(TrainingSample(
                index=index,
                elapsed_ms=elapsed_ms,
                raw=raw,
                phase=phase,
                cycle=cycle,
                quality=_optional_int(row["signal_quality"], 0, 200, row_number, "signal_quality"),
                attention=_optional_int(row["attention"], 0, 100, row_number, "attention"),
                meditation=_optional_int(row["meditation"], 0, 100, row_number, "meditation"),
                answer_correct=(
                    None if (answer := _optional_int(row["answer_correct"], 0, 1, row_number, "answer_correct")) is None
                    else bool(answer)
                ),
            ))
    if not samples:
        raise ValueError("training CSV contains no RAW samples")
    return samples


def _quality_gated_segments(samples: list[TrainingSample]) -> list[list[TrainingSample]]:
    segments: list[list[TrainingSample]] = []
    current: list[TrainingSample] = []
    for sample in samples:
        if sample.phase == "response" or sample.quality != 0:
            if current:
                segments.append(current)
                current = []
            continue
        if current and (
            sample.phase != current[-1].phase
            or sample.cycle != current[-1].cycle
            or sample.index != current[-1].index + 1
        ):
            segments.append(current)
            current = []
        current.append(sample)
    if current:
        segments.append(current)
    return segments


def analyze_training_csv(
    input_csv: str | Path,
    output_dir: str | Path,
    sample_rate: float,
) -> dict[str, Path]:
    """Extract task-labeled EEGProc windows without crossing trials or bad signal."""
    samples = read_training_csv(input_csv)
    return analyze_training_samples(samples, output_dir, sample_rate, input_csv=input_csv)


def analyze_training_samples(
    samples: list[TrainingSample], output_dir: str | Path, sample_rate: float, *,
    input_csv: str | Path | None = None, allow_empty_windows: bool = False, partial: bool = False,
) -> dict[str, Path]:
    fs = validate_sample_rate(sample_rate)
    window_samples = round(fs * WINDOW_SECONDS)
    hop_samples = round(window_samples * (1 - WINDOW_OVERLAP))
    trim_samples = round(fs * TRANSITION_SECONDS)
    segments = _quality_gated_segments(samples)
    completed_session = not partial and all(
        any(sample.cycle == cycle and sample.phase == "rest" for sample in samples)
        and any(
            sample.cycle == cycle and sample.phase == "focus" and sample.answer_correct is not None
            for sample in samples
        )
        for cycle in range(1, 7)
    )
    holdout_start = 5 if completed_session else None

    try:
        import numpy as np
        import pandas as pd
        from scipy.signal import welch
        from eegproc import FREQUENCY_BANDS, bandpass_filter, psd_bandpowers, shannons_entropy
    except ImportError as exc:
        raise ImportError("training analysis requires EEGProc 2.x, pandas, NumPy and SciPy") from exc

    bands = dict(FREQUENCY_BANDS)
    rows: list[dict] = []
    segment_qc: list[dict] = []
    for segment_id, segment in enumerate(segments, start=1):
        trimmed = segment[trim_samples:len(segment) - trim_samples]
        qc: dict = {
            "segment_id": segment_id,
            "cycle": segment[0].cycle,
            "phase": segment[0].phase,
            "quality_zero_samples": len(segment),
            "trimmed_samples": len(trimmed),
            "windows": 0,
            "line_noise_fraction_58_62_hz": None,
            "browser_receipt_rate_hz_estimate": None,
            "receipt_rate_deviation_over_10_percent": None,
        }
        receipt_span_seconds = (segment[-1].elapsed_ms - segment[0].elapsed_ms) / 1000
        if len(segment) > 1 and receipt_span_seconds > 0:
            observed_rate = (len(segment) - 1) / receipt_span_seconds
            qc["browser_receipt_rate_hz_estimate"] = observed_rate
            qc["receipt_rate_deviation_over_10_percent"] = abs(observed_rate - fs) / fs > 0.10
        if len(trimmed) < window_samples:
            qc["skipped_reason"] = "too_short_after_transition_trim"
            segment_qc.append(qc)
            continue

        values = np.asarray([sample.raw for sample in trimmed], dtype=float)
        if fs > 124:
            freq, psd = welch(values, fs=fs, nperseg=min(window_samples, len(values)))
            line_band = (freq >= 58) & (freq <= 62)
            eeg_band = (freq >= 1) & (freq <= 45)
            line = np.trapezoid(psd[line_band], freq[line_band])
            lower = np.trapezoid(psd[eeg_band], freq[eeg_band])
            if line + lower > 0:
                qc["line_noise_fraction_58_62_hz"] = float(line / (line + lower))

        raw = pd.DataFrame({"Fp1": values})
        # EEGProc 2.0 warns about CAR for one channel even with reref=False.
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "ignore",
                message=r"reref=True ignored: only one channel present; CAR requires >= 2 channels\.",
                category=RuntimeWarning,
                module=r"eegproc\.preprocessing",
            )
            filtered = bandpass_filter(raw, fs, bands=bands, reref=False)
        powers = psd_bandpowers(
            filtered, fs, bands=bands, window_sec=WINDOW_SECONDS, overlap=WINDOW_OVERLAP,
        )
        entropy = shannons_entropy(powers, bands=bands)
        if powers.empty or len(entropy) != len(powers):
            raise ValueError(f"EEGProc produced incomplete output for segment {segment_id}")

        for window_number in range(len(powers)):
            start = window_number * hop_samples
            end = start + window_samples
            window = trimmed[start:end]
            # ThinkGear reserves zero for an unavailable eSense estimate.
            attention = [sample.attention for sample in window if sample.attention is not None and sample.attention > 0]
            meditation = [sample.meditation for sample in window if sample.meditation is not None and sample.meditation > 0]
            row = {
                "cycle": segment[0].cycle,
                "phase": segment[0].phase,
                "split": "holdout" if holdout_start is not None and segment[0].cycle >= holdout_start else "development",
                "segment_id": segment_id,
                "window_in_segment": window_number,
                "window_start_sample": window[0].index,
                "window_end_sample": window[-1].index,
                "window_start_elapsed_ms": window[0].elapsed_ms,
                "window_end_elapsed_ms": window[-1].elapsed_ms,
                "attention_median": statistics.median(attention) if attention else None,
                "meditation_median": statistics.median(meditation) if meditation else None,
            }
            row.update({name: float(value) for name, value in powers.iloc[window_number].items()})
            row.update({name: float(value) for name, value in entropy.iloc[window_number].items()})
            rows.append(row)
        qc["windows"] = len(powers)
        segment_qc.append(qc)

    if not rows and not allow_empty_windows:
        raise ValueError("no usable 4-second windows after quality gate and transition trim")

    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    features_path = destination / "features.csv"
    qc_path = destination / "qc.json"
    pd.DataFrame(rows).to_csv(features_path, index=False)
    phase_counts = {phase: sum(row["phase"] == phase for row in rows) for phase in ("rest", "focus")}
    split_counts = {split: sum(row["split"] == split for row in rows) for split in ("development", "holdout")}
    qc_report = {
        "input_csv": str(Path(input_csv).resolve()) if input_csv is not None else None,
        "sample_rate_hz": fs,
        "sample_rate_source": "explicit_argument",
        "sample_count": len(samples),
        "quality_zero_samples": sum(sample.quality == 0 for sample in samples),
        "response_samples": sum(sample.phase == "response" for sample in samples),
        "sample_index_gaps": sum(
            current.index != previous.index + 1
            for previous, current in zip(samples, samples[1:])
        ),
        "window_seconds": WINDOW_SECONDS,
        "window_overlap": WINDOW_OVERLAP,
        "transition_trim_seconds_each_end": TRANSITION_SECONDS,
        "holdout_start_cycle": holdout_start,
        "completed_six_cycle_session": completed_session,
        "feature_windows": len(rows),
        "phase_window_counts": phase_counts,
        "split_window_counts": split_counts,
        "ready_for_threshold_exploration": all(
            any(
                row["phase"] == phase and row["split"] == split
                and row["attention_median"] is not None
                for row in rows
            )
            for phase in ("rest", "focus") for split in ("development", "holdout")
        ),
        "segments": segment_qc,
        "labels_meaning": "task condition, not verified cognitive state",
        "line_noise_fraction_is_diagnostic_not_auto_cleaned": True,
    }
    qc_path.write_text(json.dumps(qc_report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"features": features_path, "qc": qc_path}
