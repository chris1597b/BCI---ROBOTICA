"""Command Router (M12) — interface between BCI decisions and vehicle execution.

Defines VehicleControlPort and provides SimulatorAdapter. Prepares for
ArduinoBluetoothAdapter in a future phase.

The decision engine never knows how movement is physically executed.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any
import time

from backend.bci.core.event_bus import event_bus
from backend.bci.domain.entities.eeg import BCICommand


@dataclass
class VehicleCommand:
    """Command to be executed by a vehicle adapter."""

    command_id: str = field(default_factory=lambda: f"cmd_{int(time.time() * 1000)}")
    command: str = "STOP"  # STOP | FORWARD | LEFT | RIGHT
    duration_s: float | None = None
    expires_at_ms: float | None = None
    source_event: str | None = None
    session_id: str | None = None
    profile_id: str | None = None
    profile_version: int | None = None
    safety_status: str = "authorized"
    timestamp_ms: float = field(default_factory=lambda: time.time() * 1000)


class VehicleControlPort(ABC):
    """Port for sending commands to a vehicle (simulator or physical)."""

    @abstractmethod
    def send_command(self, command: VehicleCommand) -> bool: ...
    @abstractmethod
    def emergency_stop(self) -> None: ...
    @abstractmethod
    def is_armed(self) -> bool: ...
    @abstractmethod
    def arm(self) -> None: ...
    @abstractmethod
    def disarm(self) -> None: ...


class SimulatorAdapter(VehicleControlPort):
    """Adapter for the 2D web simulator. Receives commands via a callback."""

    def __init__(self, on_command_callback=None) -> None:
        self._on_command = on_command_callback
        self._armed = False
        self._last_command: VehicleCommand | None = None

    def send_command(self, command: VehicleCommand) -> bool:
        self._last_command = command
        if self._on_command:
            try:
                self._on_command(command)
            except Exception:
                return False
        return True

    def emergency_stop(self) -> None:
        self._armed = False
        if self._on_command:
            try:
                self._on_command(VehicleCommand(command="STOP", safety_status="emergency_stop"))
            except Exception:
                pass

    def is_armed(self) -> bool:
        return self._armed

    def arm(self) -> None:
        self._armed = True

    def disarm(self) -> None:
        self._armed = False

    @property
    def last_command(self) -> VehicleCommand | None:
        return self._last_command


class ArduinoBluetoothAdapter(VehicleControlPort):
    """Placeholder for future physical robot integration (Arduino + HC-05).

    Not implemented yet. When implemented, it will use PySerial over Bluetooth
    and include watchdog, speed limits, and independent emergency stop.
    """

    def __init__(self, port: str | None = None, baud: int = 9600) -> None:
        self.port = port
        self.baud = baud
        self._armed = False

    def send_command(self, command: VehicleCommand) -> bool:
        raise NotImplementedError("Arduino adapter not yet implemented")

    def emergency_stop(self) -> None:
        self._armed = False

    def is_armed(self) -> bool:
        return self._armed

    def arm(self) -> None:
        self._armed = True

    def disarm(self) -> None:
        self._armed = False


class CommandRouter:
    """Routes authorized BCI commands to the appropriate vehicle adapter.

    Wraps a VehicleControlPort and adds command metadata (expiration, duration,
    sequence tracking) before forwarding.
    """

    def __init__(self, adapter: VehicleControlPort) -> None:
        self.adapter = adapter
        self._command_history: list[VehicleCommand] = []
        self._max_history = 1000

    def route(self, bci_command: BCICommand, now_ms: float | None = None) -> VehicleCommand:
        now = now_ms if now_ms is not None else time.time() * 1000

        # Determine duration for turn commands
        duration = None
        if bci_command.command in ("LEFT", "RIGHT"):
            duration = bci_command.duration_s or 0.4  # default turn duration

        expires_at = now + (bci_command.expires_at_ms or 0) if bci_command.expires_at_ms else None

        vehicle_cmd = VehicleCommand(
            command=bci_command.command,
            duration_s=duration,
            expires_at_ms=expires_at,
            source_event=bci_command.event_type,
            session_id=bci_command.session_id,
            profile_id=bci_command.profile_id,
            profile_version=bci_command.profile_version,
            safety_status=bci_command.reason or "authorized",
            timestamp_ms=now,
        )

        # Send to adapter only if armed
        if not self.adapter.is_armed():
            vehicle_cmd.command = "STOP"
            vehicle_cmd.safety_status = "disarmed"

        sent = self.adapter.send_command(vehicle_cmd)
        if sent:
            self._command_history.append(vehicle_cmd)
            if len(self._command_history) > self._max_history:
                self._command_history.pop(0)

        return vehicle_cmd

    def emergency_stop(self) -> None:
        self.adapter.emergency_stop()

    def arm(self) -> None:
        self.adapter.arm()

    def disarm(self) -> None:
        self.adapter.disarm()

    def get_history(self, limit: int = 50) -> list[VehicleCommand]:
        return self._command_history[-limit:]