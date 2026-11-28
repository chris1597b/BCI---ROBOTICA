"""Local FastAPI server for the virtual BCI vehicle.

Integrates the hexagonal architecture:
- AcquisitionManager owns the single active EEG adapter (ThinkGear/Serial/Replay/Mock)
- SessionStore provides progressive persistence (SQLite)
- EventBus distributes normalized events to subscribers
- DecisionEngine produces commands from normalized events

The backend is the sole owner of acquisition. The frontend consumes normalized
events via WebSocket and never acquires EEG directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.bci.control import DecisionEngine, ControlConfig
from backend.bci.core.event_bus import event_bus
from backend.bci.core.exceptions import DeviceError
from backend.bci.domain.entities.eeg import EEGSample
from backend.bci.infrastructure.database.repositories import SQLiteSessionStore
from backend.bci.modules.acquisition.manager import (
    acquisition_manager,
    AcquisitionManager,
)
from backend.bci.modules.calibration.engine import profile_registry

RAW_MAX_AGE_S = 1.0


class ArmRequest(BaseModel):
    armed: bool


class ConnectRequest(BaseModel):
    mode: str = "live"
    adapter: str = "thinkgear"
    jsonl_path: str | None = None


# ── Runtime wrapper combining acquisition, decision engine, and state ──

class BCIRuntime:
    def __init__(
        self,
        mode: str = "live",
        adapter: str = "thinkgear",
        source: str | None = None,
    ) -> None:
        # Backward compatibility: 'source' maps to mode/adapter
        if source is not None:
            if source == "demo":
                mode = "mock"
                adapter = "mock"
            elif source == "thinkgear":
                mode = "live"
                adapter = "thinkgear"
        if mode not in ("live", "replay", "mock"):
            raise ValueError("mode debe ser live, replay o mock")
        self.mode = mode
        self.adapter = adapter
        self.engine = DecisionEngine(source=adapter)
        self._lock = threading.RLock()
        self.raw_window: deque[tuple[float, float]] = deque(maxlen=256)
        self.blink_count = 0
        self.last_error: str | None = None
        self._session_id: str | None = None
        self._started = False

        # Register sample callback on the acquisition manager for persistence + window
        acquisition_manager.register_sample_callback(self._on_sample)

    # ── acquisition lifecycle ──

    def start(self) -> dict[str, Any]:
        """Start acquisition through the AcquisitionManager (explicit user action)."""
        if self._started and acquisition_manager.is_connected:
            return {"ok": True, "already": True, "mode": self.mode, "adapter": self.adapter}

        kwargs: dict[str, Any] = {}
        if self.adapter == "replay" and self.mode == "replay":
            if not acquisition_manager._adapter or acquisition_manager._adapter_type != "replay":
                # Need a jsonl path; use a default if none provided
                kwargs["jsonl_path"] = "data/fixtures/demo.jsonl"
        try:
            result = acquisition_manager.connect(
                mode=self.mode, adapter_type=self.adapter, **kwargs
            )
        except DeviceError as exc:
            self.last_error = str(exc)
            return {"ok": False, "error": str(exc)}

        self._started = True
        self.last_error = acquisition_manager.last_error
        return {"ok": True, **result}

    def disconnect(self) -> dict[str, Any]:
        result = acquisition_manager.disconnect()
        self._started = False
        with self._lock:
            self.engine.disconnect()
            self.raw_window.clear()
        self.last_error = acquisition_manager.last_error
        return {"ok": True, **result}

    def get_status(self) -> dict[str, Any]:
        acq_status = acquisition_manager.get_status()
        with self._lock:
            snapshot = self.engine.snapshot(time.monotonic())
        snapshot.update({
            "raw_window": [
                raw for received, raw in self.raw_window
                if time.monotonic() - received <= RAW_MAX_AGE_S
            ] if snapshot.get("connected") else [],
            "blink_count": self.blink_count,
            "source_error": self.last_error,
            "synthetic": acq_status.get("synthetic", False),
            "mode": acq_status.get("mode", self.mode),
            "adapter": acq_status.get("adapter", self.adapter),
            "session_id": self._session_id,
        })
        return snapshot

    def arm(self, armed: bool) -> dict:
        with self._lock:
            now = time.monotonic()
            self.engine.set_armed(armed, now)
            result = self.engine.snapshot(now)
        result["raw_window"] = [
            raw for received, raw in self.raw_window
            if now - received <= RAW_MAX_AGE_S
        ] if result.get("connected") else []
        result["blink_count"] = self.blink_count
        result["source_error"] = self.last_error
        result["synthetic"] = acquisition_manager.get_status().get("synthetic", False)
        return result

    def status(self) -> dict:
        return self.get_status()

    # ── sample ingestion callback from AcquisitionManager ──

    def _on_sample(self, sample: EEGSample) -> None:
        """Called by AcquisitionManager for every normalized EEGSample."""
        now = time.monotonic()
        with self._lock:
            self.engine.ingest({
                "rawEeg": sample.fp1,
                "poorSignalLevel": sample.quality,
                "eSense": {
                    "attention": sample.attention,
                    "meditation": sample.meditation,
                } if sample.attention is not None or sample.meditation is not None else None,
                "blinkStrength": sample.blink_strength,
            }, now)

            if sample.fp1 == sample.fp1:  # not NaN
                self.raw_window.append((now, sample.fp1))
            if sample.blink_strength is not None:
                self.blink_count += 1

        # Persist progressively to SQLite (batch handled by caller or store)
        # Note: we store one sample at a time here; the SessionStore batches internally

    def _persist_sample(self, sample: EEGSample) -> None:
        """Persist a single sample to SQLite (called from event loop thread)."""
        if self._session_id:
            try:
                SQLiteSessionStore.instance().save_samples_batch(
                    self._session_id, [sample]
                )
            except Exception:
                pass  # persistence failures must not break acquisition

    def set_session(self, session_id: str | None) -> None:
        self._session_id = session_id

    # ── Backward-compatible _snapshot (tests call this directly) ──
    def _snapshot(self, now: float) -> dict:
        with self._lock:
            snapshot = self.engine.snapshot(now)
        snapshot.update({
            "raw_window": [
                raw for received, raw in self.raw_window
                if now - received <= RAW_MAX_AGE_S
            ] if snapshot.get("connected") else [],
            "blink_count": self.blink_count,
            "source_error": self.last_error,
            "synthetic": acquisition_manager.get_status().get("synthetic", False),
            "mode": acquisition_manager.get_status().get("mode", self.mode),
            "adapter": acquisition_manager.get_status().get("adapter", self.adapter),
            "session_id": self._session_id,
        })
        return snapshot

    # ── Backward-compatible ingest (tests call this directly) ──

    def ingest(self, packet: dict[str, Any], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self.engine.ingest(packet, now)
            if packet.get("status") == "scanning":
                self.raw_window.clear()
                return
            from backend.bci.thinkgear import number
            raw = number(packet.get("rawEeg"), -32768, 32767)
            if raw is not None:
                self.raw_window.append((now, raw))
            if number(packet.get("blinkStrength"), 1, 255) is not None:
                self.blink_count += 1


# ── FastAPI application ──

def create_app(mode: str = "live", adapter: str = "thinkgear") -> FastAPI:
    mimetypes_add_type()
    runtime = BCIRuntime(mode=mode, adapter=adapter)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            runtime.disconnect()

    app = FastAPI(title="BCI Robot Lab", lifespan=lifespan)
    app.state.runtime = runtime

    # Include the lab router (analysis, calibration, sessions)
    from backend.bci.lab import lab_router
    app.include_router(lab_router())

    # WebSocket subscribers set
    _ws_clients: set[WebSocket] = set()

    # Event bus → WebSocket bridge (runs in the event loop)
    async def _ws_bridge() -> None:
        """Forward event bus events to connected WebSocket clients."""
        # Subscribe to relevant event types
        handlers = {}
        async def forward(event):
            if _ws_clients:
                payload = event.to_dict()
                dead = set()
                for ws in _ws_clients:
                    try:
                        await ws.send_json(payload)
                    except Exception:
                        dead.add(ws)
                for ws in dead:
                    _ws_clients.discard(ws)

        for etype in [
            "device.connected", "device.disconnected",
            "eeg.attention.updated", "eeg.quality.updated",
            "bci.attention.classified", "bci.blink.classified",
            "bci.command.generated", "bci.command.authorized",
            "bci.safety.triggered",
        ]:
            event_bus.subscribe(etype, forward)

        # Also push periodic status snapshots
        while True:
            if _ws_clients:
                status = runtime.get_status()
                dead = set()
                for ws in _ws_clients:
                    try:
                        await ws.send_json(status)
                    except Exception:
                        dead.add(ws)
                for ws in dead:
                    _ws_clients.discard(ws)
            await asyncio.sleep(0.1)

    bridge_task: asyncio.Task | None = None

    @app.on_event("startup")
    async def _start_bridge():
        nonlocal bridge_task
        bridge_task = asyncio.create_task(_ws_bridge())

    @app.on_event("shutdown")
    async def _stop_bridge():
        nonlocal bridge_task
        if bridge_task:
            bridge_task.cancel()

    # ── REST endpoints ──

    @app.get("/api/status")
    def status() -> dict:
        return runtime.status()

    @app.post("/api/arm")
    def arm(request: ArmRequest) -> dict:
        return runtime.arm(request.armed)

    @app.post("/api/device/connect")
    def device_connect(request: ConnectRequest) -> dict:
        runtime.mode = request.mode
        runtime.adapter = request.adapter
        return runtime.start()

    @app.post("/api/device/disconnect")
    def device_disconnect() -> dict:
        return runtime.disconnect()

    @app.post("/api/sessions")
    def create_session(name: str, source: str = "live", sample_rate: float = 512.0):
        from backend.bci.domain.entities.eeg import Session
        session = Session.create(name=name, source=source, sample_rate=sample_rate)
        SQLiteSessionStore.instance().save(session)
        runtime.set_session(session.id)
        return {"id": session.id, "status": session.status}

    @app.post("/api/sessions/{session_id}/close")
    def close_session(session_id: str):
        store = SQLiteSessionStore.instance()
        session = store.get(session_id)
        if not session:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Session not found")
        store.update_status(session_id, "COMPLETED")
        runtime.set_session(None)
        return {"ok": True, "status": "COMPLETED"}

    @app.get("/api/health")
    def health() -> dict:
        return {
            "service": "ok",
            "mode": runtime.mode,
            "adapter": runtime.adapter,
            "synthetic": acquisition_manager.get_status().get("synthetic", False),
            "source_error": runtime.last_error,
        }

    # ── Profile management ──

    @app.get("/api/profiles")
    def list_profiles():
        profiles = profile_registry.list_profiles()
        return [
            {
                "id": p.id,
                "profile_id": p.profile_id,
                "version": p.version,
                "device": p.device,
                "status": p.status,
                "attention_high": p.attention_high_threshold,
                "attention_low": p.attention_low_threshold,
                "created_at": p.created_at,
                "active": p.status == "ACTIVE",
            }
            for p in profiles
        ]

    @app.post("/api/profiles/{profile_id}/activate")
    def activate_profile(profile_id: str):
        if runtime.engine.armed:
            return {"ok": False, "error": "Cannot change profile while armed"}
        try:
            profile = profile_registry.activate_profile(profile_id)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        # Apply profile config to the decision engine
        cfg = profile_registry.get_config_for_decision_engine()
        if cfg:
            runtime.engine = DecisionEngine(
                config=ControlConfig(
                    attention_high=cfg["attention_high"],
                    attention_low=cfg["attention_low"],
                    blink_min_strength=90,
                    blink_window_s=cfg["blink_window_s"],
                    blink_debounce_s=cfg["blink_debounce_s"],
                    turn_duration_s=cfg["turn_duration_s"],
                    packet_timeout_s=cfg["packet_timeout_s"],
                    metric_timeout_s=cfg["metric_timeout_s"],
                ),
                source=runtime.adapter,
            )
        return {"ok": True, "profile": profile.profile_id, "version": profile.version}

    @app.get("/api/profile/active")
    def get_active_profile():
        profile = profile_registry.get_active_profile()
        if not profile:
            return {"active": None}
        return {
            "id": profile.id,
            "profile_id": profile.profile_id,
            "version": profile.version,
            "status": profile.status,
            "attention_high": profile.attention_high_threshold,
            "attention_low": profile.attention_low_threshold,
        }

    @app.post("/api/session")
    def create_session_endpoint(name: str, source: str = "live", sample_rate: float = 512.0):
        from backend.bci.domain.entities.eeg import Session
        session = Session.create(name=name, source=source, sample_rate=sample_rate)
        SQLiteSessionStore.instance().save(session)
        runtime.set_session(session.id)
        # Apply active profile config if any
        cfg = profile_registry.get_config_for_decision_engine()
        if cfg:
            runtime.engine = DecisionEngine(
                config=ControlConfig(
                    attention_high=cfg["attention_high"],
                    attention_low=cfg["attention_low"],
                    blink_min_strength=90,
                    blink_window_s=cfg["blink_window_s"],
                    blink_debounce_s=cfg["blink_debounce_s"],
                    turn_duration_s=cfg["turn_duration_s"],
                    packet_timeout_s=cfg["packet_timeout_s"],
                    metric_timeout_s=cfg["metric_timeout_s"],
                ),
                source=runtime.adapter,
            )
        return {"id": session.id, "status": session.status}

    @app.websocket("/ws")
    async def websocket(websocket: WebSocket):
        if not _local_origin(websocket.headers.get("origin")):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        _ws_clients.add(websocket)
        try:
            while True:
                # Keep connection alive; ignore inbound messages (commands come via HTTP)
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        except RuntimeError:
            pass
        finally:
            _ws_clients.discard(websocket)

    # Serve frontend build
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")

    return app


def mimetypes_add_type() -> None:
    import mimetypes
    mimetypes.add_type("text/javascript", ".js", strict=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Servidor BCI local")
    parser.add_argument("--mode", choices=("live", "replay", "mock"), default="live",
                        help="Fuente de datos. 'live' usa ThinkGear real; 'mock' genera sintéticos; 'replay' reproduce JSONL.")
    parser.add_argument("--adapter", choices=("thinkgear", "serial", "replay", "mock"), default="thinkgear",
                        help="Adaptador de adquisición.")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    import uvicorn
    uvicorn.run(create_app(mode=args.mode, adapter=args.adapter), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()