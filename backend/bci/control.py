"""Deterministic BCI command engine. No EEGProc or hardware imports here."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .thinkgear import number


@dataclass(frozen=True)
class ControlConfig:
    attention_high: int = 70
    attention_low: int = 50
    max_poor_signal: int = 0
    blink_min_strength: int = 90
    blink_window_s: float = 0.5
    blink_debounce_s: float = 0.12
    turn_duration_s: float = 0.4
    packet_timeout_s: float = 2.5
    metric_timeout_s: float = 2.5

    def __post_init__(self) -> None:
        if not 0 <= self.attention_low < self.attention_high <= 100:
            raise ValueError("umbrales de atención inválidos")
        if not 0 <= self.max_poor_signal <= 200:
            raise ValueError("umbral de calidad inválido")
        if not 1 <= self.blink_min_strength <= 255:
            raise ValueError("umbral de parpadeo inválido")
        if min(self.blink_window_s, self.blink_debounce_s, self.turn_duration_s,
               self.packet_timeout_s, self.metric_timeout_s) <= 0:
            raise ValueError("los tiempos deben ser positivos")
        if self.blink_debounce_s >= self.blink_window_s:
            raise ValueError("debounce debe ser menor que la ventana doble")


class DecisionEngine:
    def __init__(self, config: ControlConfig | None = None, source: str = "demo") -> None:
        self.config = config or ControlConfig()
        self.source = source
        self.armed = False
        self.connected = False
        self.last_packet_at: float | None = None
        self.last_quality_at: float | None = None
        self.last_attention_at: float | None = None
        self.last_meditation_at: float | None = None
        self.signal_quality: int | None = None
        self.attention: int | None = None
        self.meditation: int | None = None
        self.blink_strength: int | None = None
        self._forward_requested = False
        self._pending_blink_at: float | None = None
        self._last_blink_at: float | None = None
        self._blink_cooldown_until = 0.0
        self._turn_until = 0.0
        self._turn_command = "STOP"
        self._blink_event: str | None = None
        self._event_at = float("-inf")
        self.event_id = 0

    def set_armed(self, armed: bool, now: float) -> None:
        self.tick(now)
        self.armed = bool(armed)
        self._pending_blink_at = None
        self._turn_until = 0.0
        self._blink_cooldown_until = now
        if not armed:
            self._forward_requested = False

    def disconnect(self) -> None:
        self.connected = False
        self.armed = False
        self.last_packet_at = None
        self.last_quality_at = None
        self.last_attention_at = None
        self.last_meditation_at = None
        self.signal_quality = None
        self.attention = None
        self.meditation = None
        self.blink_strength = None
        self._forward_requested = False
        self._pending_blink_at = None
        self._last_blink_at = None
        self._blink_event = None
        self._event_at = float("-inf")
        self._turn_until = 0.0
        self._blink_cooldown_until = 0.0

    def _expire_link(self, now: float) -> None:
        if self.last_packet_at is not None and now - self.last_packet_at > self.config.packet_timeout_s:
            self.disconnect()

    def ingest(self, packet: dict[str, Any], now: float) -> None:
        if not isinstance(packet, dict):
            return
        if packet.get("status") == "scanning":
            self.disconnect()
            self.signal_quality = 200
            self.last_quality_at = now
            return
        if not any(key in packet for key in ("poorSignalLevel", "eSense", "rawEeg", "blinkStrength", "eegPower")):
            return
        # A consumer may not have polled during the gap between packets.
        self._expire_link(now)
        if not self.connected:
            # A searching connector reports 200 even before the sensor sends quality.
            self.signal_quality = None
            self.last_quality_at = None
        self.connected = True
        self.last_packet_at = now
        quality = number(packet.get("poorSignalLevel"), 0, 200)
        if quality is not None:
            self.signal_quality = int(quality)
            self.last_quality_at = now
        esense = packet.get("eSense")
        if isinstance(esense, dict):
            attention = number(esense.get("attention"), 0, 100)
            meditation = number(esense.get("meditation"), 0, 100)
            if attention is not None:
                self.attention = int(attention)
                self.last_attention_at = now
                if attention >= self.config.attention_high:
                    self._forward_requested = True
                elif attention <= self.config.attention_low:
                    self._forward_requested = False
            if meditation is not None:
                self.meditation = int(meditation)
                self.last_meditation_at = now
        self.tick(now)
        blink = number(packet.get("blinkStrength"), 0, 255)
        if blink is not None:
            self.blink_strength = int(blink)
            if blink >= self.config.blink_min_strength and self.armed and self._safety_reason(now) is None:
                self._on_blink(now)
        self.tick(now)

    def _on_blink(self, now: float) -> None:
        if now < self._blink_cooldown_until:
            return
        if self._last_blink_at is not None and now - self._last_blink_at < self.config.blink_debounce_s:
            return
        self._last_blink_at = now
        if self._pending_blink_at is not None and now - self._pending_blink_at <= self.config.blink_window_s:
            self._pending_blink_at = None
            self._emit("DOUBLE", "RIGHT", now)
        else:
            self._pending_blink_at = now

    def _emit(self, event: str, command: str, now: float) -> None:
        self._blink_event = event
        self._event_at = now
        self.event_id += 1
        self._turn_command = command
        self._turn_until = now + self.config.turn_duration_s
        self._blink_cooldown_until = self._turn_until

    def _safety_reason(self, now: float) -> str | None:
        if not self.armed:
            return "disarmed"
        if not self.connected or self.last_packet_at is None:
            return "disconnected"
        if self.last_quality_at is None or now - self.last_quality_at > self.config.metric_timeout_s:
            return "stale_quality"
        if self.signal_quality is None or self.signal_quality > self.config.max_poor_signal:
            return "poor_signal"
        if self.last_attention_at is None or now - self.last_attention_at > self.config.metric_timeout_s:
            return "stale_attention"
        if self.attention is None or self.attention == 0:
            return "invalid_attention"
        if not self._forward_requested:
            return "attention_low"
        return None

    def tick(self, now: float) -> None:
        self._expire_link(now)
        reason = self._safety_reason(now)
        if reason is not None:
            self._pending_blink_at = None
            self._blink_event = None
            self._event_at = float("-inf")
            self._turn_until = 0.0
            self._forward_requested = False
            return
        if self._pending_blink_at is not None and now - self._pending_blink_at >= self.config.blink_window_s:
            self._pending_blink_at = None
            self._emit("SINGLE", "LEFT", now)

    def snapshot(self, now: float) -> dict[str, Any]:
        self.tick(now)
        reason = self._safety_reason(now)
        command = "STOP"
        if reason is None:
            if now < self._turn_until:
                command = self._turn_command
            elif self._forward_requested:
                command = "FORWARD"
        event_active = now - self._event_at <= 0.5

        def recent(value: int | None, measured_at: float | None) -> int | None:
            return value if measured_at is not None and now - measured_at <= self.config.metric_timeout_s else None

        return {
            "connected": self.connected and self.last_packet_at is not None
            and now - self.last_packet_at <= self.config.packet_timeout_s,
            "signal_quality": recent(self.signal_quality, self.last_quality_at),
            "attention": recent(self.attention, self.last_attention_at),
            "meditation": recent(self.meditation, self.last_meditation_at),
            "blink_strength": self.blink_strength,
            "blink_event": self._blink_event if event_active else None,
            "event_id": self.event_id if event_active else None,
            "command": command,
            "safety_stop": reason is not None,
            "reason": reason or ("attention_low" if command == "STOP" else "active"),
            "armed": self.armed,
            "source": self.source,
            "time": now,
        }
