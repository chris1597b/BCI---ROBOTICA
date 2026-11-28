"""ThinkGear Socket Protocol acquisition without a direct COM-port dependency."""

from __future__ import annotations

import json
import os
import socket
import time
from collections.abc import Iterator
from typing import Any


DEFAULT_APP_KEY = os.getenv("THINKGEAR_APP_KEY", "3a83c44d176caef64e46a8c3ea1d671168501a13")


class ThinkGearError(RuntimeError):
    pass


class ThinkGearDecoder:
    """Decode CR-delimited JSON packets from arbitrarily split TCP chunks.

    Binary bytes can arrive just before the connector switches to JSON. They
    are ignored rather than terminating an otherwise healthy capture.
    """

    def __init__(self, max_buffer: int = 65536) -> None:
        self._buffer = b""
        self.max_buffer = max_buffer
        self.invalid_packets = 0

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        self._buffer += chunk
        packets: list[dict[str, Any]] = []
        while b"\r" in self._buffer:
            frame, self._buffer = self._buffer.split(b"\r", 1)
            try:
                data = json.loads(frame.decode("utf-8"))
            except (UnicodeError, ValueError):
                self.invalid_packets += 1
                continue
            if isinstance(data, dict):
                packets.append(data)
            else:
                self.invalid_packets += 1
        if len(self._buffer) > self.max_buffer:
            self._buffer = b""
            self.invalid_packets += 1
        return packets


class ThinkGearClient:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 13854,
        app_name: str = "BCI Robot Lab",
        app_key: str = DEFAULT_APP_KEY,
        timeout: float = 0.5,
    ) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("ThinkGear debe usarse por loopback local")
        if len(app_key) != 40 or any(c not in "0123456789abcdefABCDEF" for c in app_key):
            raise ValueError("app_key debe contener 40 caracteres hexadecimales")
        self.host = host
        self.port = port
        self.app_name = app_name
        self.app_key = app_key
        self.timeout = timeout
        self.decoder = ThinkGearDecoder()

    def packets(self, stop=None) -> Iterator[tuple[float, dict[str, Any]]]:
        """Yield (monotonic receive time, packet) until stopped or disconnected.

        Some TGC versions require authorization. Older examples start by
        configuring the stream; after a short authorization grace period this
        client also tries that legacy path if no response was received.
        """
        with socket.create_connection((self.host, self.port), timeout=3.0) as connection:
            connection.settimeout(self.timeout)
            auth = {"appName": self.app_name, "appKey": self.app_key}
            connection.sendall(json.dumps(auth, separators=(",", ":")).encode("ascii"))
            configured = False
            deadline = time.monotonic() + 2.0
            while stop is None or not stop.is_set():
                if not configured and time.monotonic() >= deadline:
                    self._configure(connection)
                    configured = True
                try:
                    chunk = connection.recv(8192)
                except socket.timeout:
                    continue
                if not chunk:
                    raise ThinkGearError("ThinkGear cerró la conexión TCP")
                received_at = time.monotonic()
                for packet in self.decoder.feed(chunk):
                    if "isAuthorized" in packet:
                        if packet["isAuthorized"] is not True:
                            raise ThinkGearError("ThinkGear denegó la autorización")
                        if not configured:
                            self._configure(connection)
                            configured = True
                        continue
                    yield received_at, packet

    @staticmethod
    def _configure(connection: socket.socket) -> None:
        connection.sendall(b'{"enableRawOutput":true,"format":"Json"}')


def number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    if value != value or not low <= value <= high:
        return None
    return value
