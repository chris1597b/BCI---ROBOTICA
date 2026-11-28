"""Exploratory personal eSense hysteresis calibration from held-out training cycles.

No threshold from this module is installed in the live command engine.
"""

from __future__ import annotations

from dataclasses import dataclass
import csv
import json
import math
from pathlib import Path


def _read_windows(features_csv: str | Path) -> tuple[list[dict], int]:
    windows: list[dict] = []
    missing_attention = 0
    required = {"cycle", "phase", "split", "window_start_sample", "attention_median"}
    with Path(features_csv).open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None or not required.issubset(reader.fieldnames):
            raise ValueError("features CSV lacks calibration columns")
        for number, row in enumerate(reader, start=2):
            phase = row["phase"]
            split = row["split"]
            if phase not in ("rest", "focus") or split not in ("development", "holdout"):
                raise ValueError(f"invalid phase or split at row {number}")
            if row["attention_median"] is None or row["attention_median"].strip() == "":
                missing_attention += 1
                continue
            try:
                cycle = int(row["cycle"])
                start = int(row["window_start_sample"])
                attention = float(row["attention_median"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"missing or invalid attention at row {number}") from exc
            if cycle < 1 or start < 0 or not math.isfinite(attention) or not 0 <= attention <= 100:
                raise ValueError(f"invalid calibration value at row {number}")
            windows.append({"cycle": cycle, "phase": phase, "split": split,
                            "window_start_sample": start, "attention": attention})
    if not windows:
        raise ValueError("features CSV has no windows")
    return windows, missing_attention


def _evaluate(windows: list[dict], on: int, off: int) -> dict:
    active = False
    rest_total = rest_active = focus_total = focus_active = 0
    for window in sorted(windows, key=lambda item: item["window_start_sample"]):
        value = window["attention"]
        if value == 0 or value <= off:
            active = False
        elif value >= on:
            active = True
        if window["phase"] == "rest":
            rest_total += 1
            rest_active += int(active)
        else:
            focus_total += 1
            focus_active += int(active)
    return {
        "rest_windows": rest_total,
        "rest_active_windows": rest_active,
        "rest_false_activation_rate": rest_active / rest_total if rest_total else None,
        "focus_windows": focus_total,
        "focus_active_windows": focus_active,
        "focus_detection_rate": focus_active / focus_total if focus_total else None,
    }


def calibrate_attention(
    features_csv: str | Path,
    qc_json: str | Path,
    output_json: str | Path,
) -> Path:
    """Fit thresholds on cycles 1–4 and evaluate untouched cycles 5–6."""
    qc = json.loads(Path(qc_json).read_text(encoding="utf-8"))
    if not qc.get("completed_six_cycle_session") or not qc.get("ready_for_threshold_exploration"):
        raise ValueError("a complete six-cycle, quality-gated session is required")
    if qc.get("holdout_start_cycle") != 5:
        raise ValueError("holdout must begin at cycle 5")
    windows, missing_attention = _read_windows(features_csv)
    development = [row for row in windows if row["split"] == "development"]
    holdout = [row for row in windows if row["split"] == "holdout"]
    if {row["cycle"] for row in development} - {1, 2, 3, 4}:
        raise ValueError("development contains holdout cycles")
    if {row["cycle"] for row in holdout} - {5, 6}:
        raise ValueError("holdout contains development cycles")
    if not all(any(row["phase"] == phase for row in part)
               for part in (development, holdout) for phase in ("rest", "focus")):
        raise ValueError("both classes are required in development and holdout")

    best: tuple[int, int, dict] | None = None
    best_key: tuple[int, int, int, int] | None = None
    for on in range(1, 101):
        for off in range(on):
            metrics = _evaluate(development, on, off)
            # Safety priority: avoid rest activation, then detect focus.
            key = (-metrics["rest_active_windows"], metrics["focus_active_windows"], off, on)
            if best_key is None or key > best_key:
                best_key = key
                best = (on, off, metrics)
    assert best is not None
    on, off, development_metrics = best
    report = {
        "method": "exploratory_personal_esense_hysteresis",
        "threshold_on": on,
        "threshold_off": off,
        "threshold_fit_cycles": [1, 2, 3, 4],
        "untouched_holdout_cycles": [5, 6],
        "development": development_metrics,
        "holdout": _evaluate(holdout, on, off),
        "excluded_windows_missing_attention": missing_attention,
        "rates_denominator": "quality-gated feature windows with valid attention, not elapsed minutes",
        "label_meaning": "task condition; focus is not verified mental concentration",
        "window_counts_are_correlated": True,
        "applied_to_live_control": False,
        "control_ready": False,
    }
    destination = Path(output_json)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return destination


# ── Calibración automática de parpadeos ──────────────────────────────────

@dataclass(frozen=True)
class BlinkTrialRecord:
    cue: str
    prediction: str
    confirmed: bool
    threshold: int
    min_interval: int
    max_interval: int
    pulses: list[tuple[int, int]]  # (offset_ms, strength)


def _read_blink_trials(payload_json: str | Path) -> list[BlinkTrialRecord]:
    """Lee los trials de una sesión de blink guardada en JSON."""
    import json as _json
    data = _json.loads(Path(payload_json).read_text(encoding="utf-8"))
    if data.get("kind") != "blink":
        raise ValueError("La captura no es de tipo parpadeos.")
    trials = []
    for t in data.get("trials", []):
        trials.append(BlinkTrialRecord(
            cue=t["cue"],
            prediction=t["prediction"],
            confirmed=t["confirmed"],
            threshold=t["threshold"],
            min_interval=t["minInterval"],
            max_interval=t["maxInterval"],
            pulses=t.get("pulses", []),
        ))
    return trials


def _classify_with_params(trial: BlinkTrialRecord,
                          min_strength: int,
                          min_interval_ms: int,
                          max_interval_ms: int) -> str:
    """Clasifica un trial de blink con parámetros dados."""
    peaks = [p for p in trial.pulses if p[1] >= min_strength]
    if not peaks:
        return "NONE"
    if len(peaks) == 1:
        return "SINGLE"
    if len(peaks) == 2:
        interval = peaks[1][0] - peaks[0][0]
        if min_interval_ms <= interval <= max_interval_ms:
            return "DOUBLE"
    return "AMBIGUOUS"


def _expected_prediction(cue: str) -> str:
    """Predicción esperada para una consigna dada."""
    return {
        "SINGLE_BLINK": "SINGLE",
        "DOUBLE_BLINK": "DOUBLE",
        "NATURAL_BLINK": "NONE",
        "REST": "NONE",
    }.get(cue, "NONE")


def calibrate_blink(trials: list[BlinkTrialRecord]) -> dict:
    """Calibra automáticamente los parámetros del detector de parpadeos.

    Busca la combinación de (umbral de intensidad, intervalo mínimo,
    ventana doble) que maximice el acierto en ensayos confirmados.
    """
    confirmed = [t for t in trials if t.confirmed]
    if not confirmed:
        raise ValueError("No hay ensayos confirmados para calibrar.")

    evaluable = [t for t in confirmed if t.pulses]
    if not evaluable:
        raise ValueError("No hay ensayos con eventos de parpadeo para calibrar.")

    best: dict | None = None
    best_score = -1.0

    for min_strength in range(60, 201, 10):
        for min_interval in range(100, 301, 50):
            for max_interval in range(min_interval + 50, 801, 100):
                correct = 0
                total = 0
                false_positives = 0
                for t in evaluable:
                    pred = _classify_with_params(t, min_strength, min_interval, max_interval)
                    expected = _expected_prediction(t.cue)
                    total += 1
                    if pred == expected:
                        correct += 1
                    elif t.cue in ("REST", "NATURAL_BLINK") and pred in ("SINGLE", "DOUBLE"):
                        false_positives += 1
                accuracy = correct / total if total else 0
                # Penalizar fuertemente los falsos positivos en reposo/natural
                score = accuracy - (false_positives / total if total else 0) * 0.5
                if score > best_score:
                    best_score = score
                    best = {
                        "min_strength": min_strength,
                        "min_interval_ms": min_interval,
                        "max_interval_ms": max_interval,
                        "accuracy": round(accuracy, 3),
                        "false_positive_rate": round(false_positives / total, 3) if total else 0,
                        "trials_used": total,
                    }

    if best is None:
        raise ValueError("No se pudo encontrar una configuración válida.")

    return {
        "method": "exploratory_blink_parameter_search",
        "detector": "native",
        "blink_min_strength": best["min_strength"],
        "blink_min_interval_ms": best["min_interval_ms"],
        "blink_double_window_ms": best["max_interval_ms"],
        "blink_cooldown_ms": 800,
        "accuracy": best["accuracy"],
        "false_positive_rate": best["false_positive_rate"],
        "trials_used": best["trials_used"],
        "applied_to_live_control": False,
        "control_ready": False,
    }
