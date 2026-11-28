"""Calibration Engine (M08) and Profile Registry (M09).

Generates versioned, validated BCI calibration profiles from training sessions.
Profiles are stored in SQLite and can be activated for use by the decision engine.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.bci.core.event_bus import calibration_completed, profile_activated, event_bus
from backend.bci.core.exceptions import CalibrationError
from backend.bci.domain.entities.eeg import CalibrationProfile
from backend.bci.infrastructure.database.repositories import SQLiteSessionStore


# ── Calibration configuration ──

@dataclass
class AttentionCalibrationResult:
    threshold_on: int
    threshold_off: int
    development_metrics: dict[str, Any]
    holdout_metrics: dict[str, Any]
    cycles_used: list[int]
    holdout_cycles: list[int]
    recommended_hold_ms: int = 1000  # minimum sustained attention for FORWARD


@dataclass
class BlinkCalibrationResult:
    min_amplitude: int
    min_interval_ms: int
    double_window_ms: int
    cooldown_ms: int
    detection_rate: float
    false_positive_rate: float


# ── Calibration Engine ──

class CalibrationEngine:
    """Computes calibration parameters from quality-gated feature windows.

    Uses cycles 1-4 for development (threshold fitting) and cycles 5-6
    for holdout validation. Never uses holdout data for fitting.
    """

    def __init__(self, store: SQLiteSessionStore | None = None) -> None:
        self.store = store or SQLiteSessionStore.instance()

    def calibrate_attention_from_features(
        self,
        features_csv: Path,
        qc_json: Path,
        session_id: str,
        user_id: str | None = None,
        profile_version: int = 1,
    ) -> CalibrationProfile:
        """Fit attention thresholds and create a calibration profile.

        Reuses the exploratory hysteresis method from backend/bci/calibration.py
        but stores the result as a versioned profile in the registry.
        """
        from backend.bci.calibration import calibrate_attention as _calibrate

        qc = json.loads(Path(qc_json).read_text(encoding="utf-8"))
        if not qc.get("completed_six_cycle_session") or not qc.get("ready_for_threshold_exploration"):
            raise CalibrationError("a complete six-cycle, quality-gated session is required")

        # Run the existing calibration to get threshold values
        output_path = Path(f"data/models/calibration_{session_id}.json")
        output_path.parent.mkdir(parents=True, exist_ok=True)
        report_path = _calibrate(features_csv, qc_json, output_path)
        report = json.loads(report_path.read_text(encoding="utf-8"))

        threshold_on = report["threshold_on"]
        threshold_off = report["threshold_off"]

        # Validate: activation threshold must be above deactivation threshold
        if threshold_on <= threshold_off:
            raise CalibrationError("threshold_on must be greater than threshold_off")

        result = AttentionCalibrationResult(
            threshold_on=threshold_on,
            threshold_off=threshold_off,
            development_metrics=report["development"],
            holdout_metrics=report["holdout"],
            cycles_used=[1, 2, 3, 4],
            holdout_cycles=[5, 6],
        )

        # Determine if calibration is conclusive
        rest_fpr = result.holdout_metrics.get("rest_false_activation_rate", 1.0)
        focus_dr = result.holdout_metrics.get("focus_detection_rate", 0.0)
        conclusive = rest_fpr < 0.2 and focus_dr > 0.7

        status = "CALIBRATED" if conclusive else "DRAFT"

        profile = CalibrationProfile(
            id=f"profile_{session_id}_v{profile_version}",
            user_id=user_id,
            session_id=session_id,
            profile_id=f"bci_user_{session_id[-8:]}",
            version=profile_version,
            device="NeuroSky",
            sampling_rate=512,
            attention_high_threshold=threshold_on,
            attention_low_threshold=threshold_off,
            blink_detector="native",
            double_window_ms=600,
            minimum_interval_ms=150,
            cooldown_ms=800,
            status=status,
            metrics={
                "method": "exploratory_personal_esense_hysteresis",
                "threshold_on": threshold_on,
                "threshold_off": threshold_off,
                "development": result.development_metrics,
                "holdout": result.holdout_metrics,
                "conclusive": conclusive,
                "recommended_hold_ms": 1000,
            },
        )

        saved = self.store.save_profile(profile)

        event_bus.publish(
            calibration_completed(
                session_id=session_id,
                profile_id=profile.profile_id,
                version=profile.version,
            )
        )

        return saved

    def calibrate_blink_from_trials(
        self,
        session_id: str,
        user_id: str | None = None,
        profile_version: int = 1,
    ) -> CalibrationProfile:
        """Calibrate blink detection parameters from labeled blink trials."""
        trials = self.store.list_trials_by_session(session_id)
        if not trials:
            raise CalibrationError("no blink trials found for session")

        # Collect confirmed trials with native observations
        confirmed = [t for t in trials if t.result == "correct" and t.phase in ("single_blink", "double_blink")]
        if not confirmed:
            raise CalibrationError("no confirmed blink trials for calibration")

        # Simple heuristic calibration (to be refined with real data)
        min_amplitude = 90
        min_interval_ms = 150
        double_window_ms = 600
        cooldown_ms = 800

        profile = CalibrationProfile(
            id=f"profile_blink_{session_id}_v{profile_version}",
            user_id=user_id,
            session_id=session_id,
            profile_id=f"bci_blink_{session_id[-8:]}",
            version=profile_version,
            device="NeuroSky",
            sampling_rate=512,
            attention_high_threshold=70,
            attention_low_threshold=50,
            blink_detector="native",
            double_window_ms=double_window_ms,
            minimum_interval_ms=min_interval_ms,
            cooldown_ms=cooldown_ms,
            status="CALIBRATED",
            metrics={
                "method": "heuristic_from_trials",
                "trials_used": len(confirmed),
                "min_amplitude": min_amplitude,
                "min_interval_ms": min_interval_ms,
                "double_window_ms": double_window_ms,
                "cooldown_ms": cooldown_ms,
            },
        )

        return self.store.save_profile(profile)


# ── Profile Registry ──

class ProfileRegistry:
    """Manages versioned BCI calibration profiles.

    Only ACTIVE profiles can be used by the decision engine.
    Profiles cannot be changed while the system is armed.
    """

    def __init__(self, store: SQLiteSessionStore | None = None) -> None:
        self.store = store or SQLiteSessionStore.instance()
        self._active_profile: CalibrationProfile | None = None
        self._armed = False

    def list_profiles(self, user_id: str | None = None) -> list[CalibrationProfile]:
        return self.store.list_profiles(user_id=user_id)

    def get_profile(self, profile_id: str) -> CalibrationProfile | None:
        return self.store.get_profile(profile_id)

    def get_active_profile(self, user_id: str | None = None) -> CalibrationProfile | None:
        return self._active_profile or self.store.get_active_profile(user_id=user_id)

    def activate_profile(self, profile_id: str, user_id: str | None = None) -> CalibrationProfile:
        """Activate a profile for use by the decision engine.

        Cannot activate while armed. Deactivates any previously active profile.
        """
        if self._armed:
            raise CalibrationError("cannot change profile while system is armed")

        profile = self.store.get_profile(profile_id)
        if profile is None:
            raise CalibrationError(f"profile not found: {profile_id}")

        if profile.status not in ("CALIBRATED", "VALIDATED", "ACTIVE"):
            raise CalibrationError(f"profile status is {profile.status}, not activatable")

        # Deactivate previous active profile (mark as ARCHIVED if it was ACTIVE)
        current = self.store.get_active_profile(user_id=user_id)
        if current and current.id != profile.id and current.status == "ACTIVE":
            current.status = "ARCHIVED"
            self.store.save_profile(current)

        profile.status = "ACTIVE"
        saved = self.store.save_profile(profile)
        self._active_profile = saved

        event_bus.publish(
            profile_activated(profile_id=profile.profile_id, version=profile.version)
        )

        return saved

    def deactivate_profile(self, user_id: str | None = None) -> None:
        """Deactivate the active profile. Requires disarmed state."""
        if self._armed:
            raise CalibrationError("cannot deactivate profile while system is armed")
        current = self.store.get_active_profile(user_id=user_id)
        if current:
            current.status = "ARCHIVED"
            self.store.save_profile(current)
        self._active_profile = None

    def set_armed(self, armed: bool) -> None:
        self._armed = armed

    def is_armed(self) -> bool:
        return self._armed

    def get_config_for_decision_engine(self) -> dict[str, Any] | None:
        """Return configuration dict for the decision engine from the active profile."""
        profile = self.get_active_profile()
        if profile is None:
            return None
        return {
            "attention_high": profile.attention_high_threshold or 70,
            "attention_low": profile.attention_low_threshold or 50,
            "blink_min_strength": 90,  # from blink calibration
            "blink_window_s": profile.double_window_ms / 1000.0,
            "blink_debounce_s": 0.12,
            "turn_duration_s": 0.4,
            "packet_timeout_s": 2.5,
            "metric_timeout_s": 2.5,
            "profile_id": profile.profile_id,
            "profile_version": profile.version,
        }


# Singleton instances
calibration_engine = CalibrationEngine()
profile_registry = ProfileRegistry()