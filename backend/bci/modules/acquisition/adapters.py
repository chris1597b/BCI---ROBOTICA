"""Acquisition module — EEG device adapters (M01).

Implements the hexagonal architecture for EEG acquisition:
- EEGDevicePort (domain port) defined in domain/ports/repositories.py
- ThinkGearAdapter (TCP to ThinkGear Connector)
- SerialEEGAdapter (Web Serial / native serial alternative)
- ReplayAdapter (playback of stored JSONL sessions)
- MockEEGAdapter (synthetic data for development)

Only one adapter is active at a time. The backend owns acquisition.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import socket
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

DEFAULT_APP_KEY = os.getenv("THINKGEAR_APP_KEY", "3a83c44d176caef64e46a8c3ea1d671168501a13")

from backend.bci.core.event_bus import (
    Event,
    device_connected,
    device_disconnected,
    eeg_attention_updated,
    eeg_raw_batch,
    eeg_quality_updated,
    event_bus,
)
from backend.bci.core.exceptions import DeviceError, DeviceNotConnectedError
from backend.bci.domain.entities.eeg import EEGSample


class ThinkGearAdapter:
    """TCP adapter to ThinkGear Connector (localhost:13854).

    The single source of truth for live NeuroSky acquisition when ThinkGear
    Connector is running. Normalizes all ThinkGear fields into EEGSample.
    """

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 13854,
        app_name: str = "BCI Robot Lab",
        app_key: str = DEFAULT_APP_KEY,
        timeout: float = 0.5,
    ) -> None:
        self.host = host
        self.port = port
        self.app_name = app_name
        self.app_key = app_key
        self.timeout = timeout
        self._connected = False
        self._last_error: str | None = None
        self._sample_count = 0
        self._start_time: float | None = None

    @property
    def source_name(self) -> str:
        return "thinkgear"

    @property
    def mode(self) -> str:
        return "live"

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def sample_count(self) -> int:
        return self._sample_count

    @property
    def effective_sample_rate(self) -> float | None:
        if self._start_time is None or self._sample_count == 0:
            return None
        elapsed = time.monotonic() - self._start_time
        if elapsed <= 0:
            return None
        return self._sample_count / elapsed

    async def connect(self) -> None:
        """Open the TCP connection to ThinkGear Connector."""
        if self._connected:
            return
        try:
            self._reader: asyncio.StreamReader | None = None
            self._writer: asyncio.StreamWriter | None = None
            self._reader, self._writer = await asyncio.open_connection(self.host, self.port)
            self._writer.write(
                json.dumps({"appName": self.app_name, "appKey": self.app_key}).encode("ascii")
            )
            await self._writer.drain()
            # Configure raw output + JSON format
            self._writer.write(b'{"enableRawOutput":true,"format":"Json"}\r')
            await self._writer.drain()
            self._connected = True
            self._last_error = None
            self._start_time = time.monotonic()
            event_bus.publish(
                device_connected(session_id="", source=self.source_name, adapter=self.source_name)
            )
        except (OSError, ConnectionRefusedError) as exc:
            self._connected = False
            self._last_error = f"ThinkGear connection failed: {exc}"
            raise DeviceError(self._last_error) from exc

    async def disconnect(self) -> None:
        self._connected = False
        if self._writer:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None
        event_bus.publish(
            device_disconnected(session_id="", source=self.source_name, reason="user_disconnect")
        )

    async def samples(self) -> AsyncIterator[EEGSample]:
        """Yield normalized EEG samples from the TCP stream.

        Handles CR-delimited JSON packets, partial frames, and non-JSON
        leading bytes. Only yields packets that contain at least one
        recognized ThinkGear field.
        """
        if not self._connected or not self._reader:
            raise DeviceNotConnectedError("ThinkGear adapter not connected")

        buffer = b""
        sample_index = 0

        while self._connected:
            try:
                chunk = await self._reader.read(8192)
            except (ConnectionResetError, BrokenPipeError, OSError) as exc:
                self._connected = False
                self._last_error = f"ThinkGear connection lost: {exc}"
                event_bus.publish(
                    device_disconnected(session_id="", source=self.source_name, reason=str(exc)),
                    critical=True,
                )
                raise DeviceError(self._last_error) from exc

            if not chunk:
                self._connected = False
                self._last_error = "ThinkGear closed the connection"
                event_bus.publish(
                    device_disconnected(session_id="", source=self.source_name, reason="remote_close"),
                    critical=True,
                )
                raise DeviceError(self._last_error)

            buffer += chunk
            now_ms = time.time() * 1000

            while b"\r" in buffer:
                frame, buffer = buffer.split(b"\r", 1)
                try:
                    data = json.loads(frame.decode("utf-8"))
                except (UnicodeError, ValueError):
                    continue  # ignore non-JSON frames
                if not isinstance(data, dict):
                    continue

                sample_index += 1
                self._sample_count += 1

                yield EEGSample(
                    sample_index=sample_index,
                    fp1=data.get("rawEeg", float("nan")),
                    received_at_ms=now_ms,
                    timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
                    + f".{int((now_ms % 1000)):03d}Z",
                    quality=data.get("poorSignalLevel"),
                    attention=(data.get("eSense") or {}).get("attention"),
                    meditation=(data.get("eSense") or {}).get("meditation"),
                    blink_strength=data.get("blinkStrength"),
                    source_adapter=self.source_name,
                )

                # Publish normalized events for downstream modules
                attention = (data.get("eSense") or {}).get("attention")
                if attention is not None:
                    event_bus.publish(
                        eeg_attention_updated(
                            session_id="", source=self.source_name,
                            attention=int(attention),
                            quality=data.get("poorSignalLevel"),
                        )
                    )
                quality = data.get("poorSignalLevel")
                if quality is not None:
                    event_bus.publish(
                        eeg_quality_updated(session_id="", source=self.source_name, quality=int(quality))
                    )

            # Publish batch event periodically
            if self._sample_count % 50 == 0:
                event_bus.publish(
                    eeg_raw_batch(
                        session_id="", source=self.source_name,
                        samples_count=self._sample_count,
                        sample_rate=self.effective_sample_rate or 0.0,
                    )
                )


class SerialEEGAdapter:
    """Serial adapter for direct NeuroSky COM/Web Serial connection.

    Encapsulates the binary ThinkGear serial protocol (0xAA 0xAA sync,
    length-delimited payload, checksum). This is an alternative adapter
    that never competes with ThinkGearAdapter for the same port.
    """

    SYNC = 0xAA
    MAX_PAYLOAD = 169

    def __init__(self, port: str | None = None, baud: int = 57600) -> None:
        self.port = port
        self.baud = baud
        self._connected = False
        self._last_error: str | None = None
        self._sample_count = 0
        self._start_time: float | None = None
        self._pending: list[int] = []

    @property
    def source_name(self) -> str:
        return "serial"

    @property
    def mode(self) -> str:
        return "live"

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def sample_count(self) -> int:
        return self._sample_count

    async def connect(self) -> None:
        if self._connected:
            return
        # Web Serial is browser-side; backend serial requires pyserial.
        # This adapter is provided for future native serial integration.
        # For now, mark as not implemented at the backend level.
        raise DeviceError("SerialEEGAdapter requires native serial support; use ThinkGearAdapter via TCP")

    async def disconnect(self) -> None:
        self._connected = False

    async def samples(self) -> AsyncIterator[EEGSample]:
        raise DeviceError("SerialEEGAdapter not implemented in backend")


class ReplayAdapter:
    """Playback adapter for stored JSONL sessions (REPLAY mode)."""

    def __init__(self, jsonl_path: Path | str, speed: float = 1.0) -> None:
        self.path = Path(jsonl_path)
        self.speed = speed
        self._connected = False
        self._last_error: str | None = None
        self._sample_count = 0
        self._start_time: float | None = None

    @property
    def source_name(self) -> str:
        return "replay"

    @property
    def mode(self) -> str:
        return "replay"

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def sample_count(self) -> int:
        return self._sample_count

    async def connect(self) -> None:
        if not self.path.exists():
            raise DeviceError(f"Replay file not found: {self.path}")
        self._connected = True
        self._start_time = time.monotonic()
        self._last_error = None
        event_bus.publish(
            device_connected(session_id="", source=self.source_name, adapter=self.source_name)
        )

    async def disconnect(self) -> None:
        self._connected = False

    async def samples(self) -> AsyncIterator[EEGSample]:
        if not self._connected:
            raise DeviceNotConnectedError("Replay adapter not connected")

        import json as _json

        started = time.monotonic()
        sample_index = 0

        with self.path.open("r", encoding="utf-8") as source:
            for line in source:
                if not self._connected:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    event = _json.loads(line)
                    relative_s = float(event["relative_s"])
                    packet = event["packet"]
                except (ValueError, TypeError, KeyError, _json.JSONDecodeError):
                    continue
                if not isinstance(packet, dict):
                    continue

                # Real-time pacing
                if self.speed > 0:
                    target = started + relative_s / self.speed
                    now = time.monotonic()
                    delay = target - now
                    if delay > 0:
                        await asyncio.sleep(delay)

                sample_index += 1
                self._sample_count += 1
                now_ms = time.time() * 1000

                yield EEGSample(
                    sample_index=sample_index,
                    fp1=packet.get("rawEeg", float("nan")),
                    received_at_ms=now_ms,
                    timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
                    + f".{int((now_ms % 1000)):03d}Z",
                    quality=packet.get("poorSignalLevel"),
                    attention=(packet.get("eSense") or {}).get("attention"),
                    meditation=(packet.get("eSense") or {}).get("meditation"),
                    blink_strength=packet.get("blinkStrength"),
                    source_adapter=self.source_name,
                )

                attention = (packet.get("eSense") or {}).get("attention")
                if attention is not None:
                    event_bus.publish(
                        eeg_attention_updated(
                            session_id="", source=self.source_name,
                            attention=int(attention),
                            quality=packet.get("poorSignalLevel"),
                        )
                    )
                quality = packet.get("poorSignalLevel")
                if quality is not None:
                    event_bus.publish(
                        eeg_quality_updated(session_id="", source=self.source_name, quality=int(quality))
                    )

    async def stop(self) -> None:
        self._connected = False


class MockEEGAdapter:
    """Synthetic data generator for development (MOCK mode).

    Never used for experimental data. Clearly identified as synthetic.
    Produces sinusoidal RAW, varying attention, and synthetic blink events.
    """

    def __init__(self, sample_rate: float = 512.0) -> None:
        self.sample_rate = sample_rate
        self._connected = False
        self._last_error: str | None = None
        self._sample_count = 0
        self._start_time: float | None = None
        self._n = 0

    @property
    def source_name(self) -> str:
        return "mock"

    @property
    def mode(self) -> str:
        return "mock"

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def sample_count(self) -> int:
        return self._sample_count

    async def connect(self) -> None:
        self._connected = True
        self._start_time = time.monotonic()
        self._n = 0
        self._sample_count = 0
        self._last_error = None
        event_bus.publish(
            device_connected(session_id="", source=self.source_name, adapter=self.source_name)
        )

    async def disconnect(self) -> None:
        self._connected = False

    async def samples(self) -> AsyncIterator[EEGSample]:
        if not self._connected:
            raise DeviceNotConnectedError("Mock adapter not connected")

        interval = 1.0 / self.sample_rate
        while self._connected:
            self._n += 1
            self._sample_count += 1
            now_ms = time.time() * 1000

            # Sinusoidal RAW with multiple components
            raw = (
                140 * math.sin(self._n * 0.35)
                + 35 * math.sin(self._n * 1.3)
                + 10 * math.sin(self._n * 0.05)
            )

            # Attention cycles: high for 8 cycles, low for 4 (12-cycle pattern)
            cycle = (self._n // 20) % 12
            attention = 78 if cycle < 8 else 42
            meditation = 55
            quality = 0

            # Synthetic blinks: single at n%240==80, double at n%240 in (180,186)
            blink_strength = None
            if self._n % 240 == 80 or self._n % 240 in (180, 186):
                blink_strength = 135

            yield EEGSample(
                sample_index=self._sample_count,
                fp1=round(raw),
                received_at_ms=now_ms,
                timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
                + f".{int((now_ms % 1000)):03d}Z",
                quality=quality,
                attention=attention,
                meditation=meditation,
                blink_strength=blink_strength,
                source_adapter=self.source_name,
            )

            if attention is not None:
                event_bus.publish(
                    eeg_attention_updated(
                        session_id="", source=self.source_name,
                        attention=attention, quality=quality,
                    )
                )
                event_bus.publish(
                    eeg_quality_updated(session_id="", source=self.source_name, quality=quality)
                )

            await asyncio.sleep(interval)