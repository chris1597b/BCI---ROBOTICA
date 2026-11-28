"""SQLite repository infrastructure adapter.

Wraps the domain SessionStore and exposes a singleton instance for use
by the API layer. Implements all repository ports through the underlying
SessionStore.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from backend.bci.domain.entities.eeg import (
    BCICommand,
    BlinkEvent,
    CalibrationProfile,
    EEGFeature,
    EEGSample,
    SafetyEvent,
    Session,
    SimulationRun,
    Trial,
)
from backend.bci.domain.ports.repositories import (
    CalibrationProfileRepositoryPort,
    CommandRepositoryPort,
    FeatureRepositoryPort,
    SafetyEventRepositoryPort,
    SessionRepositoryPort,
    SimulationRunRepositoryPort,
    TrialRepositoryPort,
)
from backend.bci.modules.sessions.manager import SessionStore


class SQLiteSessionStore(
    SessionRepositoryPort,
    TrialRepositoryPort,
    FeatureRepositoryPort,
    CalibrationProfileRepositoryPort,
    CommandRepositoryPort,
    SafetyEventRepositoryPort,
    SimulationRunRepositoryPort,
):
    """Concrete repository backed by SQLite via SessionStore."""

    _instance: "SQLiteSessionStore | None" = None

    def __new__(cls, db_path: Path | str | None = None) -> "SQLiteSessionStore":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, db_path: Path | str | None = None) -> None:
        if hasattr(self, "_initialized"):
            return
        path = db_path or Path("data/processed/lab.sqlite3")
        self._store = SessionStore(db_path=path)
        self._initialized = True

    @classmethod
    def instance(cls) -> "SQLiteSessionStore":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── Session ──

    def save(self, session: Session) -> Session:
        return self._store.save(session)

    def get(self, session_id: str) -> Session | None:
        return self._store.get(session_id)

    def list(
        self, user_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[Session]:
        return self._store.list(user_id=user_id, limit=limit, offset=offset)

    def update_status(self, session_id: str, status: str) -> None:
        self._store.update_status(session_id, status)

    def update_processing_status(self, session_id: str, status: str) -> None:
        self._store.update_processing_status(session_id, status)

    def save_samples_batch(
        self, session_id: str, samples: list[EEGSample], trial_id: str | None = None
    ) -> int:
        return self._store.save_samples_batch(session_id, samples, trial_id=trial_id)

    def get_sample_count(self, session_id: str) -> int:
        return self._store.get_sample_count(session_id)

    # ── Trial ──

    def save_trial(self, trial: Trial) -> Trial:
        return self._store.save_trial(trial)

    def get_trial(self, trial_id: str) -> Trial | None:
        return self._store.get_trial(trial_id)

    def list_trials_by_session(self, session_id: str) -> list[Trial]:
        return self._store.list_trials_by_session(session_id)

    # ── Feature ──

    def save_features(self, features: list[EEGFeature]) -> None:
        self._store.save_features(features)

    def list_features_by_session(self, session_id: str) -> list[EEGFeature]:
        return self._store.list_features_by_session(session_id)

    # ── CalibrationProfile ──

    def save_profile(self, profile: CalibrationProfile) -> CalibrationProfile:
        return self._store.save_profile(profile)

    def get_profile(self, profile_id: str) -> CalibrationProfile | None:
        return self._store.get_profile(profile_id)

    def get_active_profile(self, user_id: str | None = None) -> CalibrationProfile | None:
        return self._store.get_active_profile(user_id)

    def list_profiles(self, user_id: str | None = None) -> list[CalibrationProfile]:
        return self._store.list_profiles(user_id)

    # ── Command ──

    def save_command(self, command: BCICommand) -> BCICommand:
        return self._store.save_command(command)

    def list_commands_by_session(self, session_id: str) -> list[BCICommand]:
        return self._store.list_commands_by_session(session_id)

    # ── SafetyEvent ──

    def save_safety_event(self, event: SafetyEvent) -> SafetyEvent:
        return self._store.save_safety_event(event)

    def list_safety_events_by_session(self, session_id: str) -> list[SafetyEvent]:
        return self._store.list_safety_events_by_session(session_id)

    # ── SimulationRun ──

    def save_simulation_run(self, run: SimulationRun) -> SimulationRun:
        return self._store.save_simulation_run(run)

    def list_simulation_runs_by_session(self, session_id: str) -> list[SimulationRun]:
        return self._store.list_simulation_runs_by_session(session_id)

    # ── BlinkEvent ──

    def save_blink_event(self, event: BlinkEvent) -> None:
        self._store.save_blink_event(event)


__all__ = ["SQLiteSessionStore"]