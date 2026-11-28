"""Core event bus — internal publish/subscribe with typed events.

Provides decoupled communication between modules. Subscribers receive
events asynchronously via asyncio.Queue. Critical events (safety, stop)
are routed through a separate high-priority queue.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

SCHEMA_VERSION = 1


@dataclass
class Event:
    """Standard versioned event contract."""

    schema_version: int = SCHEMA_VERSION
    event_id: str = field(default_factory=lambda: f"evt_{uuid4().hex[:12]}")
    type: str = ""
    session_id: str | None = None
    source: str = ""
    sequence: int = 0
    timestamp_ms: float = field(default_factory=time.time)
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "event_id": self.event_id,
            "type": self.type,
            "session_id": self.session_id,
            "source": self.source,
            "sequence": self.sequence,
            "timestamp_ms": self.timestamp_ms,
            "payload": self.payload,
        }


class EventBus:
    """Internal event bus with separate queues per priority."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[Callable[[Event], Coroutine[Any, Any, None]]]] = {}
        self._queue: asyncio.Queue[Event] = asyncio.Queue()
        self._critical_queue: asyncio.Queue[Event] = asyncio.Queue()
        self._sequence = 0
        self._running = False
        self._dropped_events = 0
        self._max_queue_size = 10000

    def subscribe(self, event_type: str, handler: Callable[[Event], Coroutine[Any, Any, None]]) -> None:
        self._subscribers.setdefault(event_type, set()).add(handler)

    def unsubscribe(self, event_type: str, handler: Callable[[Event], Coroutine[Any, Any, None]]) -> None:
        handlers = self._subscribers.get(event_type, set())
        handlers.discard(handler)

    def _next_sequence(self) -> int:
        self._sequence += 1
        return self._sequence

    def publish(self, event: Event, critical: bool = False) -> None:
        """Publish an event. Non-blocking; the event is queued."""
        event.sequence = self._next_sequence()
        event.timestamp_ms = time.time() * 1000
        if critical:
            try:
                self._critical_queue.put_nowait(event)
            except asyncio.QueueFull:
                self._dropped_events += 1
        else:
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                self._dropped_events += 1

    async def start(self) -> None:
        """Start the event dispatch loop."""
        self._running = True
        while self._running:
            # Always check critical queue first
            event = None
            try:
                event = self._critical_queue.get_nowait()
            except asyncio.QueueEmpty:
                try:
                    event = await asyncio.wait_for(self._queue.get(), timeout=0.1)
                except asyncio.TimeoutError:
                    continue
            await self._dispatch(event)

    async def _dispatch(self, event: Event) -> None:
        handlers = self._subscribers.get(event.type, set())
        if not handlers:
            return
        results = await asyncio.gather(
            *(handler(event) for handler in handlers), return_exceptions=True
        )
        for result in results:
            if isinstance(result, Exception):
                # Log but do not crash the bus
                import logging
                logging.getLogger("bci.eventbus").warning(
                    "Handler failed for event %s: %s", event.type, result
                )

    def stop(self) -> None:
        self._running = False

    @property
    def dropped_events(self) -> int:
        return self._dropped_events

    @property
    def queue_sizes(self) -> dict[str, int]:
        return {"normal": self._queue.qsize(), "critical": self._critical_queue.qsize()}


# Global event bus instance (singleton pattern for modular monolith)
event_bus = EventBus()


# --- Convenience event constructors ---

def device_connected(session_id: str, source: str, adapter: str) -> Event:
    return Event(
        type="device.connected",
        session_id=session_id,
        source=source,
        payload={"adapter": adapter},
    )


def device_disconnected(session_id: str, source: str, reason: str | None = None) -> Event:
    return Event(
        type="device.disconnected",
        session_id=session_id,
        source=source,
        payload={"reason": reason},
    )


def eeg_raw_batch(session_id: str, source: str, samples_count: int, sample_rate: float) -> Event:
    return Event(
        type="eeg.raw.batch",
        session_id=session_id,
        source=source,
        payload={"samples_count": samples_count, "sample_rate": sample_rate},
    )


def eeg_attention_updated(
    session_id: str, source: str, attention: int | None, quality: int | None
) -> Event:
    return Event(
        type="eeg.attention.updated",
        session_id=session_id,
        source=source,
        payload={"attention": attention, "quality": quality},
    )


def eeg_quality_updated(session_id: str, source: str, quality: int) -> Event:
    return Event(
        type="eeg.quality.updated",
        session_id=session_id,
        source=source,
        payload={"quality": quality},
    )


def training_trial_started(session_id: str, trial_id: str, cycle: int, phase: str) -> Event:
    return Event(
        type="training.trial.started",
        session_id=session_id,
        source="training",
        payload={"trial_id": trial_id, "cycle": cycle, "phase": phase},
    )


def training_trial_completed(session_id: str, trial_id: str, result: dict[str, Any]) -> Event:
    return Event(
        type="training.trial.completed",
        session_id=session_id,
        source="training",
        payload={"trial_id": trial_id, **result},
    )


def eeg_features_extracted(session_id: str, feature_count: int, source: str) -> Event:
    return Event(
        type="eeg.features.extracted",
        session_id=session_id,
        source=source,
        payload={"feature_count": feature_count},
    )


def calibration_completed(session_id: str, profile_id: str, version: int) -> Event:
    return Event(
        type="calibration.completed",
        session_id=session_id,
        source="calibration",
        payload={"profile_id": profile_id, "version": version},
    )


def profile_activated(profile_id: str, version: int) -> Event:
    return Event(
        type="profile.activated",
        source="calibration",
        payload={"profile_id": profile_id, "version": version},
    )


def bci_attention_classified(session_id: str, classification: str, confidence: float) -> Event:
    return Event(
        type="bci.attention.classified",
        session_id=session_id,
        source="event_detector",
        payload={"classification": classification, "confidence": confidence},
    )


def bci_blink_classified(session_id: str, classification: str, confidence: float) -> Event:
    return Event(
        type="bci.blink.classified",
        session_id=session_id,
        source="event_detector",
        payload={"classification": classification, "confidence": confidence},
    )


def bci_command_generated(
    session_id: str | None,
    command: str,
    source: str,
    synthetic: bool,
    profile_id: str | None = None,
) -> Event:
    return Event(
        type="bci.command.generated",
        session_id=session_id,
        source="decision_engine",
        payload={
            "command": command,
            "source": source,
            "synthetic": synthetic,
            "profile_id": profile_id,
        },
    )


def bci_command_authorized(
    session_id: str | None,
    command: str,
    safety_status: str,
    source: str,
) -> Event:
    return Event(
        type="bci.command.authorized",
        session_id=session_id,
        source="safety_controller",
        payload={"command": command, "safety_status": safety_status, "source": source},
    )


def bci_safety_triggered(session_id: str | None, event_type: str, reason: str) -> Event:
    return Event(
        type="bci.safety.triggered",
        session_id=session_id,
        source="safety_controller",
        payload={"event_type": event_type, "reason": reason},
        critical=True,
    )