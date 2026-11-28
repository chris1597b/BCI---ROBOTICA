"""Domain ports — interfaces that infrastructure must implement.

These define the contracts between the domain layer and external systems.
No infrastructure imports are allowed here.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Iterator

from ..entities.eeg import (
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


class EEGDevicePort:
    """Port for acquiring EEG samples from a device adapter."""

    async def connect(self) -> None:
        ...

    async def disconnect(self) -> None:
        ...

    async def samples(self) -> AsyncIterator[EEGSample]:
        ...

    def is_connected(self) -> bool:
        ...

    def source_name(self) -> str:
        ...

    def mode(self) -> str:
        """live | replay | mock"""
        ...

    def last_error(self) -> str | None:
        ...


class SignalProcessorPort:
    """Port for EEG signal processing (EEGProc adapter)."""

    def extract_features(
        self, samples: list[EEGSample], sample_rate: float
    ) -> list[EEGFeature]:
        ...

    def validate_signal(self, samples: list[EEGSample]) -> list[bool]:
        ...


class EventDetectorPort:
    """Port for classifying attention and blink events."""

    def classify_attention(
        self, attention: int | None, quality: int | None, now_ms: float
    ) -> str:
        ...

    def classify_blink(
        self, sample: EEGSample | None, blink_strength: int | None, now_ms: float
    ) -> BlinkEvent | None:
        ...


class RobotControllerPort:
    """Port for sending commands to a vehicle (simulator or physical)."""

    def send_command(self, command: BCICommand) -> bool:
        ...

    def emergency_stop(self) -> None:
        ...

    def is_armed(self) -> bool:
        ...

    def arm(self) -> None:
        ...

    def disarm(self) -> None:
        ...


class SessionRepositoryPort:
    """Port for persisting sessions."""

    def save(self, session: Session) -> Session:
        ...

    def get(self, session_id: str) -> Session | None:
        ...

    def list(
        self, user_id: str | None = None, limit: int = 50, offset: int = 0
    ) -> list[Session]:
        ...

    def update_status(self, session_id: str, status: str) -> None:
        ...

    def update_processing_status(self, session_id: str, status: str) -> None:
        ...


class TrialRepositoryPort:
    """Port for persisting trials."""

    def save(self, trial: Trial) -> Trial:
        ...

    def get(self, trial_id: str) -> Trial | None:
        ...

    def list_by_session(self, session_id: str) -> list[Trial]:
        ...


class FeatureRepositoryPort:
    """Port for persisting EEG features."""

    def save(self, features: list[EEGFeature]) -> None:
        ...

    def list_by_session(self, session_id: str) -> list[EEGFeature]:
        ...


class CalibrationProfileRepositoryPort:
    """Port for persisting calibration profiles."""

    def save(self, profile: CalibrationProfile) -> CalibrationProfile:
        ...

    def get(self, profile_id: str) -> CalibrationProfile | None:
        ...

    def get_active(self, user_id: str | None = None) -> CalibrationProfile | None:
        ...

    def list(self, user_id: str | None = None) -> list[CalibrationProfile]:
        ...


class CommandRepositoryPort:
    """Port for persisting BCI commands."""

    def save(self, command: BCICommand) -> BCICommand:
        ...

    def list_by_session(self, session_id: str) -> list[BCICommand]:
        ...


class SafetyEventRepositoryPort:
    """Port for persisting safety events."""

    def save(self, event: SafetyEvent) -> SafetyEvent:
        ...

    def list_by_session(self, session_id: str) -> list[SafetyEvent]:
        ...


class SimulationRunRepositoryPort:
    """Port for persisting simulation runs."""

    def save(self, run: SimulationRun) -> SimulationRun:
        ...

    def list_by_session(self, session_id: str) -> list[SimulationRun]:
        ...