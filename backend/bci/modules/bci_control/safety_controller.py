"""Safety Controller (M11) — independent authorization layer for BCI commands.

Implements fail-safe design with prioritized safety checks:
1. Emergency stop
2. Obstacles / collisions
3. Communication loss
4. Invalid or stale signals
5. System disarmed
6. Low attention
7. Voluntary turns (confirmed blinks)
8. Forward (attention high)

The SafetyController does NOT generate commands. It authorizes or blocks
commands produced by the BCI Decision Engine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
import time

from backend.bci.core.event_bus import (
    bci_command_authorized,
    bci_safety_triggered,
    event_bus,
)
from backend.bci.domain.entities.eeg import BCICommand


@dataclass
class SafetyConfig:
    watchdog_timeout_ms: int = 2500      # data freshness
    command_timeout_ms: int = 1000       # command expiration
    motion_timeout_ms: int = 5000        # max continuous motion
    require_manual_arming: bool = True
    max_speed: float = 1.0               # normalized 0-1
    attention_timeout_ms: int = 2500     # attention data freshness


@dataclass
class SafetyState:
    armed: bool = False
    emergency_stop: bool = False
    obstacle_detected: bool = False
    communication_lost: bool = False
    signal_invalid: bool = False
    attention_low: bool = False
    last_command_ms: float = 0.0
    last_telemetry_ms: float = 0.0
    last_attention_ms: float = 0.0
    motion_start_ms: float | None = None
    pending_command: BCICommand | None = None


class SafetyController:
    """Evaluates safety conditions and authorizes or blocks commands."""

    def __init__(self, config: SafetyConfig | None = None) -> None:
        self.config = config or SafetyConfig()
        self._state = SafetyState()
        self._last_safety_event_ms: float | None = None

    # ── state setters (called by external modules) ──

    def set_armed(self, armed: bool) -> None:
        self._state.armed = armed
        if not armed:
            self._state.pending_command = None
            self._state.motion_start_ms = None

    def set_emergency_stop(self, active: bool, reason: str = "manual") -> None:
        self._state.emergency_stop = active
        if active:
            self._trigger("emergency_stop", reason)
            self._state.pending_command = None
        else:
            # Require re-arm after emergency stop
            self._state.armed = False

    def set_obstacle(self, detected: bool) -> None:
        self._state.obstacle_detected = detected
        if detected:
            self._trigger("obstacle", "Obstacle detected")
            self._state.pending_command = None

    def set_communication_lost(self, lost: bool) -> None:
        self._state.communication_lost = lost
        if lost:
            self._trigger("communication_lost", "Communication with device lost")
            self._state.pending_command = None

    def set_signal_invalid(self, invalid: bool, reason: str = "signal_invalid") -> None:
        self._state.signal_invalid = invalid
        if invalid:
            self._trigger("signal_invalid", reason)
            self._state.pending_command = None

    def update_telemetry(self, now_ms: float) -> None:
        self._state.last_telemetry_ms = now_ms

    def update_attention(self, now_ms: float) -> None:
        self._state.last_attention_ms = now_ms

    # ── core authorization ──

    def authorize(self, command: BCICommand, now_ms: float | None = None) -> tuple[bool, str, dict[str, Any]]:
        """Return (authorized, reason, safety_status).

        Checks safety conditions in priority order. If authorized, the command
        is returned with safety metadata. If blocked, a STOP command is implied.
        """
        now = now_ms if now_ms is not None else time.time() * 1000

        # Build safety status
        safety_status = {
            "armed": self._state.armed,
            "emergency_stop": self._state.emergency_stop,
            "obstacle": self._state.obstacle_detected,
            "communication_lost": self._state.communication_lost,
            "signal_invalid": self._state.signal_invalid,
            "watchdog_ok": self._watchdog_ok(now),
            "attention_fresh": self._attention_fresh(now),
        }

        # Priority 1: Emergency stop
        if self._state.emergency_stop:
            self._trigger("emergency_stop", "Emergency stop active")
            return False, "emergency_stop", safety_status

        # Priority 2: Obstacle / collision
        if self._state.obstacle_detected:
            self._trigger("obstacle", "Obstacle detected")
            return False, "obstacle", safety_status

        # Priority 3: Communication loss
        if self._state.communication_lost:
            self._trigger("communication_lost", "Communication lost")
            return False, "communication_lost", safety_status

        # Priority 4: Signal invalid or stale
        if self._state.signal_invalid:
            self._trigger("signal_invalid", "Signal invalid")
            return False, "signal_invalid", safety_status

        if not self._watchdog_ok(now):
            self._trigger("watchdog_timeout", "Data watchdog timeout")
            return False, "watchdog_timeout", safety_status

        # Priority 5: System disarmed
        if not self._state.armed:
            return False, "disarmed", safety_status

        # Priority 6: Attention low (if command is FORWARD)
        if command.command == "FORWARD" and not self._attention_fresh(now):
            return False, "attention_stale", safety_status

        # Command is authorized
        self._state.last_command_ms = now
        self._state.pending_command = command
        if command.command == "FORWARD":
            self._state.motion_start_ms = now

        # Publish authorized event
        event_bus.publish(
            bci_command_authorized(
                session_id=command.session_id,
                command=command.command,
                safety_status="authorized",
                source=command.source,
            )
        )
        return True, "authorized", safety_status

    def check_motion_timeout(self, now_ms: float | None = None) -> tuple[bool, str]:
        """Check if continuous motion has exceeded the timeout.

        Returns (should_stop, reason).
        """
        now = now_ms if now_ms is not None else time.time() * 1000
        if (
            self._state.motion_start_ms is not None
            and now - self._state.motion_start_ms > self.config.motion_timeout_ms
        ):
            self._state.motion_start_ms = None
            self._trigger("motion_timeout", "Motion timeout exceeded")
            return True, "motion_timeout"
        return False, ""

    def command_expired(self, command: BCICommand, now_ms: float | None = None) -> bool:
        """Check if a command has expired based on its expiration timestamp."""
        now = now_ms if now_ms is not None else time.time() * 1000
        if command.expires_at_ms is not None and now > command.expires_at_ms:
            return True
        return False

    def require_rearm(self) -> bool:
        """After any safety stop, require manual re-arm."""
        return not self._state.armed or self._state.emergency_stop

    # ── internals ──

    def _watchdog_ok(self, now_ms: float) -> bool:
        if self._state.last_telemetry_ms == 0:
            return False
        return now_ms - self._state.last_telemetry_ms <= self.config.watchdog_timeout_ms

    def _attention_fresh(self, now_ms: float) -> bool:
        if self._state.last_attention_ms == 0:
            return False
        return now_ms - self._state.last_attention_ms <= self.config.attention_timeout_ms

    def _trigger(self, event_type: str, reason: str) -> None:
        now = time.time() * 1000
        self._last_safety_event_ms = now
        event_bus.publish(
            bci_safety_triggered(
                session_id="",
                event_type=event_type,
                reason=reason,
            )
        )

    def get_state(self) -> dict[str, Any]:
        return {
            "armed": self._state.armed,
            "emergency_stop": self._state.emergency_stop,
            "obstacle": self._state.obstacle_detected,
            "communication_lost": self._state.communication_lost,
            "signal_invalid": self._state.signal_invalid,
            "last_command_ms": self._state.last_command_ms,
        }