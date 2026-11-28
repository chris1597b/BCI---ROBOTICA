"""Acquisition Manager (M01).

Owns the single active EEG adapter. Coordinates connection, disconnection,
and distribution of normalized samples to the event bus and persistence layer.

Thread-safe wrapper around async adapters for use from FastAPI background threads.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from backend.bci.core.event_bus import Event, event_bus
from backend.bci.core.exceptions import DeviceError, DeviceNotConnectedError
from backend.bci.domain.entities.eeg import EEGSample
from .adapters import (
    MockEEGAdapter,
    ReplayAdapter,
    SerialEEGAdapter,
    ThinkGearAdapter,
)

ADAPTER_CLASSES = {
    "thinkgear": ThinkGearAdapter,
    "serial": SerialEEGAdapter,
    "replay": ReplayAdapter,
    "mock": MockEEGAdapter,
}

VALID_MODES = ("live", "replay", "mock")


class AcquisitionManager:
    """Single owner of the active EEG acquisition adapter."""

    def __init__(self) -> None:
        self._adapter: Any = None
        self._adapter_type: str | None = None
        self._mode: str = "mock"  # default safe mode
        self._loop: asyncio.AbstractEventLoop | None = None
        _thread = threading.Thread(target=self._run_loop, daemon=True, name="acquisition-loop")
        _thread.start()
        self._samples_task: asyncio.Task | None = None
        self._sample_callbacks: list[callable] = []

    # --- loop management -------------------------------------------------

    def _run_loop(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run_coro(self, coro):
        if self._loop is None:
            raise DeviceError("Acquisition loop not running")
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result()

    # --- public API ------------------------------------------------------

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def adapter_type(self) -> str | None:
        return self._adapter_type

    @property
    def is_connected(self) -> bool:
        return self._adapter is not None and self._adapter.is_connected

    @property
    def last_error(self) -> str | None:
        if self._adapter:
            return self._adapter.last_error
        return None

    @property
    def sample_count(self) -> int:
        return self._adapter.sample_count if self._adapter else 0

    def connect(self, mode: str = "live", adapter_type: str = "thinkgear", **kwargs) -> dict[str, Any]:
        """Connect the specified adapter. Only one adapter active at a time.

        If already connected, disconnects the previous adapter first.
        """
        if mode not in VALID_MODES:
            raise ValueError(f"mode must be one of {VALID_MODES}")
        if adapter_type not in ADAPTER_CLASSES:
            raise ValueError(f"adapter_type must be one of {list(ADAPTER_CLASSES)}")

        self.disconnect()

        adapter_cls = ADAPTER_CLASSES[adapter_type]
        adapter = adapter_cls(**kwargs)
        self._adapter = adapter
        self._adapter_type = adapter_type
        self._mode = mode

        try:
            self._run_coro(adapter.connect())
        except Exception as exc:
            self._adapter = None
            self._adapter_type = None
            self._mode = "mock"
            raise DeviceError(f"Failed to connect {adapter_type}: {exc}") from exc

        # Start the samples consumption task
        self._samples_task = asyncio.run_coroutine_threadsafe(
            self._consume_samples(adapter), self._loop
        )

        return {
            "ok": True,
            "mode": mode,
            "adapter": adapter_type,
            "synthetic": adapter_type == "mock",
        }

    def disconnect(self) -> dict[str, Any]:
        """Disconnect the current adapter and stop sample consumption."""
        adapter_type = self._adapter_type
        synthetic = adapter_type == "mock"

        if self._samples_task and not self._samples_task.done():
            self._samples_task.cancel()

        if self._adapter:
            try:
                self._run_coro(self._adapter.disconnect())
            except Exception:
                pass
            self._adapter = None

        self._adapter_type = None
        self._mode = "mock"

        return {
            "ok": True,
            "adapter": adapter_type,
            "synthetic": synthetic,
        }

    async def _consume_samples(self, adapter: Any) -> None:
        """Consume samples from the adapter and fan out to callbacks + event bus."""
        try:
            async for sample in adapter.samples():
                # Fan out to registered callbacks (e.g. persistence)
                for cb in self._sample_callbacks:
                    try:
                        cb(sample)
                    except Exception:
                        pass  # never break the acquisition loop
        except asyncio.CancelledError:
            pass
        except Exception:
            # Acquisition errors are captured via last_error
            pass

    def register_sample_callback(self, callback) -> None:
        """Register a callback to receive every normalized EEGSample."""
        self._sample_callbacks.append(callback)

    def get_status(self) -> dict[str, Any]:
        return {
            "connected": self.is_connected,
            "mode": self._mode,
            "adapter": self._adapter_type,
            "synthetic": self._adapter_type == "mock",
            "sample_count": self.sample_count,
            "last_error": self.last_error,
        }


# Singleton instance
acquisition_manager = AcquisitionManager()