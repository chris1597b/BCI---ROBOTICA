"""Session Manager (M03) — persistent session lifecycle with progressive storage.

Provides:
- Session state machine: CREATED → RECORDING → PAUSED → COMPLETED | PARTIAL | FAILED
- Processing status: NOT_PROCESSED → PROCESSING → PROCESSED | PROCESSING_FAILED
- Progressive sample persistence via batched SQLite writes
- Trial registration and retrieval
- Recovery of partial sessions
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.bci.core.exceptions import SessionError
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


SESSION_STATUSES = ("CREATED", "RECORDING", "PAUSED", "COMPLETED", "PARTIAL", "FAILED")
PROCESSING_STATUSES = ("NOT_PROCESSED", "PROCESSING", "PROCESSED", "PROCESSING_FAILED")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class SessionStore:
    """SQLite-backed repository implementing all repository ports.

    Writes samples progressively in batches within transactions so that
    data survives accidental frontend disconnects once batches are committed.
    """

    def __init__(self, db_path: Path | str = Path("data/processed/lab.sqlite3")):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT,
                    name TEXT NOT NULL,
                    source TEXT NOT NULL,
                    sample_rate REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'CREATED',
                    processing_status TEXT NOT NULL DEFAULT 'NOT_PROCESSED',
                    device_id TEXT,
                    profile_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    error TEXT
                );

                CREATE TABLE IF NOT EXISTS trials (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    cycle INTEGER NOT NULL,
                    phase TEXT NOT NULL,
                    requested_label TEXT NOT NULL,
                    executed_label TEXT,
                    predicted_label TEXT,
                    started_at_ms REAL,
                    completed_at_ms REAL,
                    signal_quality INTEGER,
                    sample_count INTEGER DEFAULT 0,
                    result TEXT,
                    invalidation_reason TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );

                CREATE TABLE IF NOT EXISTS eeg_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    trial_id TEXT REFERENCES trials(id) ON DELETE SET NULL,
                    sample_index INTEGER NOT NULL,
                    fp1 REAL NOT NULL,
                    received_at_ms REAL NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    quality INTEGER,
                    attention INTEGER,
                    meditation INTEGER,
                    blink_strength INTEGER,
                    source_adapter TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );

                CREATE INDEX IF NOT EXISTS idx_eeg_samples_session ON eeg_samples(session_id);
                CREATE INDEX IF NOT EXISTS idx_eeg_samples_trial ON eeg_samples(trial_id);
                CREATE INDEX IF NOT EXISTS idx_eeg_samples_index ON eeg_samples(session_id, sample_index);

                CREATE TABLE IF NOT EXISTS eeg_features (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    cycle INTEGER,
                    phase TEXT,
                    segment_id INTEGER,
                    window_number INTEGER,
                    window_start_ms REAL,
                    window_end_ms REAL,
                    attention_median REAL,
                    meditation_median REAL,
                    delta REAL,
                    theta REAL,
                    alpha REAL,
                    beta REAL,
                    gamma REAL,
                    shannon_entropy REAL,
                    hjorth_activity REAL,
                    hjorth_mobility REAL,
                    hjorth_complexity REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_eeg_features_session ON eeg_features(session_id);

                CREATE TABLE IF NOT EXISTS calibration_profiles (
                    id TEXT PRIMARY KEY,
                    user_id TEXT,
                    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                    profile_id TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    device TEXT NOT NULL DEFAULT 'NeuroSky',
                    sampling_rate INTEGER NOT NULL DEFAULT 512,
                    attention_high_threshold INTEGER,
                    attention_low_threshold INTEGER,
                    blink_detector TEXT NOT NULL DEFAULT 'native',
                    double_window_ms INTEGER NOT NULL DEFAULT 600,
                    minimum_interval_ms INTEGER NOT NULL DEFAULT 150,
                    cooldown_ms INTEGER NOT NULL DEFAULT 800,
                    status TEXT NOT NULL DEFAULT 'DRAFT',
                    metrics TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_calibration_profiles_user ON calibration_profiles(user_id);
                CREATE INDEX IF NOT EXISTS idx_calibration_profiles_active ON calibration_profiles(status);

                CREATE TABLE IF NOT EXISTS bci_commands (
                    id TEXT PRIMARY KEY,
                    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                    event_type TEXT,
                    command TEXT NOT NULL,
                    source TEXT NOT NULL,
                    synthetic INTEGER NOT NULL DEFAULT 0,
                    attention_value INTEGER,
                    blink_strength INTEGER,
                    safety_stop INTEGER NOT NULL DEFAULT 1,
                    reason TEXT,
                    profile_id TEXT,
                    profile_version INTEGER,
                    duration_s REAL,
                    expires_at_ms REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_bci_commands_session ON bci_commands(session_id);

                CREATE TABLE IF NOT EXISTS safety_events (
                    id TEXT PRIMARY KEY,
                    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                    event_type TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    triggered_at_ms REAL NOT NULL,
                    recovered INTEGER NOT NULL DEFAULT 0,
                    recovered_at_ms REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_safety_events_session ON safety_events(session_id);

                CREATE TABLE IF NOT EXISTS simulation_runs (
                    id TEXT PRIMARY KEY,
                    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
                    scenario TEXT NOT NULL,
                    start_ms REAL NOT NULL,
                    end_ms REAL,
                    commands_executed INTEGER DEFAULT 0,
                    commands_authorized INTEGER DEFAULT 0,
                    collisions INTEGER DEFAULT 0,
                    distance_m REAL,
                    completion_status TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_simulation_runs_session ON simulation_runs(session_id);

                CREATE TABLE IF NOT EXISTS blink_events (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    trial_id TEXT REFERENCES trials(id) ON DELETE SET NULL,
                    classification TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    amplitude INTEGER,
                    duration_ms REAL,
                    interval_ms REAL,
                    timestamp_ms REAL NOT NULL,
                    detector TEXT NOT NULL,
                    user_confirmed INTEGER,
                    requested_label TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_blink_events_session ON blink_events(session_id);
            """)

    # ── SessionRepositoryPort ──────────────────────────────────────────

    def save(self, session: Session) -> Session:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT OR REPLACE INTO sessions
                   (id, user_id, name, source, sample_rate, status,
                    processing_status, device_id, profile_id, created_at,
                    updated_at, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    session.id,
                    session.user_id,
                    session.name,
                    session.source,
                    session.sample_rate,
                    session.status,
                    session.processing_status,
                    session.device_id,
                    session.profile_id,
                    session.created_at,
                    session.updated_at,
                    session.error,
                ),
            )
        return session

    def get(self, session_id: str) -> Session | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_session(row)

    def list(
        self, user_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[Session]:
        with closing(self._connect()) as conn:
            if user_id:
                rows = conn.execute(
                    "SELECT * FROM sessions WHERE user_id = ? ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (user_id, limit, offset),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM sessions ORDER BY created_at DESC LIMIT ? OFFSET ?",
                    (limit, offset),
                ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def update_status(self, session_id: str, status: str) -> None:
        if status not in SESSION_STATUSES:
            raise SessionError(f"invalid session status: {status}")
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), session_id),
            )

    def update_processing_status(self, session_id: str, status: str) -> None:
        if status not in PROCESSING_STATUSES:
            raise SessionError(f"invalid processing status: {status}")
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "UPDATE sessions SET processing_status = ?, updated_at = ? WHERE id = ?",
                (status, utc_now(), session_id),
            )

    # ── TrialRepositoryPort ────────────────────────────────────────────

    def save_trial(self, trial: Trial) -> Trial:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT OR REPLACE INTO trials
                   (id, session_id, cycle, phase, requested_label, executed_label,
                    predicted_label, started_at_ms, completed_at_ms, signal_quality,
                    sample_count, result, invalidation_reason)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    trial.id,
                    trial.session_id,
                    trial.cycle,
                    trial.phase,
                    trial.requested_label,
                    trial.executed_label,
                    trial.predicted_label,
                    trial.started_at_ms,
                    trial.completed_at_ms,
                    trial.signal_quality,
                    trial.sample_count,
                    trial.result,
                    trial.invalidation_reason,
                ),
            )
        return trial

    def get_trial(self, trial_id: str) -> Trial | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM trials WHERE id = ?", (trial_id,)).fetchone()
        if row is None:
            return None
        return self._row_to_trial(row)

    def list_trials_by_session(self, session_id: str) -> list[Trial]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM trials WHERE session_id = ? ORDER BY cycle, created_at",
                (session_id,),
            ).fetchall()
        return [self._row_to_trial(r) for r in rows]

    # ── Progressive sample persistence ─────────────────────────────────

    def save_samples_batch(
        self,
        session_id: str,
        samples: list[EEGSample],
        trial_id: str | None = None,
    ) -> int:
        """Insert a batch of EEG samples in a single transaction.

        Returns the number of rows inserted.
        """
        if not samples:
            return 0
        rows = []
        for s in samples:
            rows.append((
                session_id,
                trial_id,
                s.sample_index,
                s.fp1,
                s.received_at_ms,
                s.timestamp_utc,
                s.quality,
                s.attention,
                s.meditation,
                s.blink_strength,
                s.source_adapter,
            ))
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executemany(
                """INSERT INTO eeg_samples
                   (session_id, trial_id, sample_index, fp1, received_at_ms,
                    timestamp_utc, quality, attention, meditation, blink_strength,
                    source_adapter)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
        return len(rows)

    def get_sample_count(self, session_id: str) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM eeg_samples WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return row["c"] if row else 0

    # ── FeatureRepositoryPort ──────────────────────────────────────────

    def save_features(self, features: list[EEGFeature]) -> None:
        if not features:
            return
        rows = []
        for f in features:
            rows.append((
                f.id, f.session_id, f.cycle, f.phase, f.segment_id,
                f.window_number, f.window_start_ms, f.window_end_ms,
                f.attention_median, f.meditation_median, f.delta, f.theta,
                f.alpha, f.beta, f.gamma, f.shannon_entropy,
                f.hjorth_activity, f.hjorth_mobility, f.hjorth_complexity,
                f.created_at,
            ))
        with self._lock, closing(self._connect()) as conn, conn:
            conn.executemany(
                """INSERT OR REPLACE INTO eeg_features
                   (id, session_id, cycle, phase, segment_id, window_number,
                    window_start_ms, window_end_ms, attention_median,
                    meditation_median, delta, theta, alpha, beta, gamma,
                    shannon_entropy, hjorth_activity, hjorth_mobility,
                    hjorth_complexity, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )

    def list_features_by_session(self, session_id: str) -> list[EEGFeature]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM eeg_features WHERE session_id = ? ORDER BY cycle, window_number",
                (session_id,),
            ).fetchall()
        return [self._row_to_feature(r) for r in rows]

    # ── CalibrationProfileRepositoryPort ───────────────────────────────

    def save_profile(self, profile: CalibrationProfile) -> CalibrationProfile:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT OR REPLACE INTO calibration_profiles
                   (id, user_id, session_id, profile_id, version, device,
                    sampling_rate, attention_high_threshold, attention_low_threshold,
                    blink_detector, double_window_ms, minimum_interval_ms,
                    cooldown_ms, status, metrics, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    profile.id, profile.user_id, profile.session_id,
                    profile.profile_id, profile.version, profile.device,
                    profile.sampling_rate, profile.attention_high_threshold,
                    profile.attention_low_threshold, profile.blink_detector,
                    profile.double_window_ms, profile.minimum_interval_ms,
                    profile.cooldown_ms, profile.status,
                    json.dumps(profile.metrics), profile.created_at,
                ),
            )
        return profile

    def get_profile(self, profile_id: str) -> CalibrationProfile | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM calibration_profiles WHERE id = ?", (profile_id,)
            ).fetchone()
        if row is None:
            return None
        return self._row_to_profile(row)

    def get_active_profile(self, user_id: str | None = None) -> CalibrationProfile | None:
        with closing(self._connect()) as conn:
            if user_id:
                row = conn.execute(
                    "SELECT * FROM calibration_profiles WHERE user_id = ? AND status = 'ACTIVE' ORDER BY version DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT * FROM calibration_profiles WHERE status = 'ACTIVE' ORDER BY version DESC LIMIT 1"
                ).fetchone()
        if row is None:
            return None
        return self._row_to_profile(row)

    def list_profiles(self, user_id: str | None = None) -> list[CalibrationProfile]:
        with closing(self._connect()) as conn:
            if user_id:
                rows = conn.execute(
                    "SELECT * FROM calibration_profiles WHERE user_id = ? ORDER BY created_at DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM calibration_profiles ORDER BY created_at DESC"
                ).fetchall()
        return [self._row_to_profile(r) for r in rows]

    # ── CommandRepositoryPort ──────────────────────────────────────────

    def save_command(self, command: BCICommand) -> BCICommand:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO bci_commands
                   (id, session_id, event_type, command, source, synthetic,
                    attention_value, blink_strength, safety_stop, reason,
                    profile_id, profile_version, duration_s, expires_at_ms,
                    created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    command.id, command.session_id, command.event_type,
                    command.command, command.source, int(command.synthetic),
                    command.attention_value, command.blink_strength,
                    int(command.safety_stop), command.reason,
                    command.profile_id, command.profile_version,
                    command.duration_s, command.expires_at_ms, command.created_at,
                ),
            )
        return command

    def list_commands_by_session(self, session_id: str) -> list[BCICommand]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM bci_commands WHERE session_id = ? ORDER BY created_at",
                (session_id,),
            ).fetchall()
        return [self._row_to_command(r) for r in rows]

    # ── SafetyEventRepositoryPort ──────────────────────────────────────

    def save_safety_event(self, event: SafetyEvent) -> SafetyEvent:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO safety_events
                   (id, session_id, event_type, reason, triggered_at_ms,
                    recovered, recovered_at_ms, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (
                    event.id, event.session_id, event.event_type, event.reason,
                    event.triggered_at_ms, int(event.recovered),
                    event.recovered_at_ms,
                ),
            )
        return event

    def list_safety_events_by_session(self, session_id: str) -> list[SafetyEvent]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM safety_events WHERE session_id = ? ORDER BY triggered_at_ms",
                (session_id,),
            ).fetchall()
        return [self._row_to_safety_event(r) for r in rows]

    # ── SimulationRunRepositoryPort ────────────────────────────────────

    def save_simulation_run(self, run: SimulationRun) -> SimulationRun:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO simulation_runs
                   (id, session_id, scenario, start_ms, end_ms,
                    commands_executed, commands_authorized, collisions,
                    distance_m, completion_status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (
                    run.id, run.session_id, run.scenario, run.start_ms,
                    run.end_ms, run.commands_executed, run.commands_authorized,
                    run.collisions, run.distance_m, run.completion_status,
                ),
            )
        return run

    def list_simulation_runs_by_session(self, session_id: str) -> list[SimulationRun]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM simulation_runs WHERE session_id = ? ORDER BY start_ms",
                (session_id,),
            ).fetchall()
        return [self._row_to_simulation_run(r) for r in rows]

    # ── Blink events storage ───────────────────────────────────────────

    def save_blink_event(self, event: BlinkEvent) -> None:
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                """INSERT INTO blink_events
                   (id, session_id, trial_id, classification, confidence,
                    amplitude, duration_ms, interval_ms, timestamp_ms,
                    detector, user_confirmed, requested_label, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))""",
                (
                    event.event_id, event.session_id, None,
                    event.classification, event.confidence, event.amplitude,
                    event.duration_ms, event.interval_ms, event.timestamp_ms,
                    event.detector,
                    int(event.user_confirmed) if event.user_confirmed is not None else None,
                    event.requested_label,
                ),
            )

    # ── Internal row mappers ───────────────────────────────────────────

    def _row_to_session(self, row: sqlite3.Row) -> Session:
        return Session(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            source=row["source"],
            sample_rate=row["sample_rate"],
            status=row["status"],
            processing_status=row["processing_status"],
            device_id=row["device_id"],
            profile_id=row["profile_id"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            error=row["error"],
        )

    def _row_to_trial(self, row: sqlite3.Row) -> Trial:
        return Trial(
            id=row["id"],
            session_id=row["session_id"],
            cycle=row["cycle"],
            phase=row["phase"],
            requested_label=row["requested_label"],
            executed_label=row["executed_label"],
            predicted_label=row["predicted_label"],
            started_at_ms=row["started_at_ms"],
            completed_at_ms=row["completed_at_ms"],
            signal_quality=row["signal_quality"],
            sample_count=row["sample_count"],
            result=row["result"],
            invalidation_reason=row["invalidation_reason"],
        )

    def _row_to_feature(self, row: sqlite3.Row) -> EEGFeature:
        return EEGFeature(
            id=row["id"], session_id=row["session_id"], cycle=row["cycle"],
            phase=row["phase"], segment_id=row["segment_id"],
            window_number=row["window_number"],
            window_start_ms=row["window_start_ms"],
            window_end_ms=row["window_end_ms"],
            attention_median=row["attention_median"],
            meditation_median=row["meditation_median"],
            delta=row["delta"], theta=row["theta"], alpha=row["alpha"],
            beta=row["beta"], gamma=row["gamma"],
            shannon_entropy=row["shannon_entropy"],
            hjorth_activity=row["hjorth_activity"],
            hjorth_mobility=row["hjorth_mobility"],
            hjorth_complexity=row["hjorth_complexity"],
            created_at=row["created_at"],
        )

    def _row_to_profile(self, row: sqlite3.Row) -> CalibrationProfile:
        return CalibrationProfile(
            id=row["id"], user_id=row["user_id"],
            session_id=row["session_id"], profile_id=row["profile_id"],
            version=row["version"], device=row["device"],
            sampling_rate=row["sampling_rate"],
            attention_high_threshold=row["attention_high_threshold"],
            attention_low_threshold=row["attention_low_threshold"],
            blink_detector=row["blink_detector"],
            double_window_ms=row["double_window_ms"],
            minimum_interval_ms=row["minimum_interval_ms"],
            cooldown_ms=row["cooldown_ms"],
            status=row["status"],
            metrics=json.loads(row["metrics"] or "{}"),
            created_at=row["created_at"],
        )

    def _row_to_command(self, row: sqlite3.Row) -> BCICommand:
        return BCICommand(
            id=row["id"], session_id=row["session_id"],
            event_type=row["event_type"], command=row["command"],
            source=row["source"], synthetic=bool(row["synthetic"]),
            attention_value=row["attention_value"],
            blink_strength=row["blink_strength"],
            safety_stop=bool(row["safety_stop"]),
            reason=row["reason"],
            profile_id=row["profile_id"],
            profile_version=row["profile_version"],
            duration_s=row["duration_s"],
            expires_at_ms=row["expires_at_ms"],
            created_at=row["created_at"],
        )

    def _row_to_safety_event(self, row: sqlite3.Row) -> SafetyEvent:
        return SafetyEvent(
            id=row["id"], session_id=row["session_id"],
            event_type=row["event_type"], reason=row["reason"],
            triggered_at_ms=row["triggered_at_ms"],
            recovered=bool(row["recovered"]),
            recovered_at_ms=row["recovered_at_ms"],
        )

    def _row_to_simulation_run(self, row: sqlite3.Row) -> SimulationRun:
        return SimulationRun(
            id=row["id"], session_id=row["session_id"],
            scenario=row["scenario"], start_ms=row["start_ms"],
            end_ms=row["end_ms"], commands_executed=row["commands_executed"],
            commands_authorized=row["commands_authorized"],
            collisions=row["collisions"], distance_m=row["distance_m"],
            completion_status=row["completion_status"],
        )


# Singleton instance
session_store = SessionStore()