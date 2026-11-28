"""Local EEGProc workspace for browser training exports."""

from __future__ import annotations

import asyncio
from contextlib import closing
import csv
import gzip
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import statistics
from tempfile import TemporaryDirectory
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from .calibration import calibrate_attention, calibrate_blink, _read_blink_trials
from .training_analysis import analyze_training_csv, analyze_training_samples
from .training_upload import CAPTURE, AttentionCapture, BlinkCapture

MAX_BYTES = 16 * 1024 * 1024
DATABASE = Path(__file__).resolve().parents[2] / "data/processed/lab.sqlite3"
BANDS = ("delta", "theta", "alpha", "beta", "gamma")


class SessionStore:
    def __init__(self, path: Path):
        self.path = path

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE IF NOT EXISTS analysis_sessions (
            id TEXT PRIMARY KEY, created TEXT NOT NULL, summary TEXT NOT NULL,
            features TEXT NOT NULL, qc TEXT NOT NULL, calibration TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS training_payloads (
            session_id TEXT PRIMARY KEY REFERENCES analysis_sessions(id), payload BLOB NOT NULL
        )""")
        return conn

    @staticmethod
    def summary(row: sqlite3.Row) -> dict:
        return {**json.loads(row["summary"]), "calibration": json.loads(row["calibration"] or "null")}

    def history(self, limit: int, offset: int) -> list[dict]:
        with closing(self.connect()) as db:
            rows = db.execute("SELECT summary, calibration FROM analysis_sessions ORDER BY created DESC, id LIMIT ? OFFSET ?", (limit, offset))
            return [self.summary(row) for row in rows]

    def get(self, session_id: str) -> sqlite3.Row:
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM analysis_sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "La sesión no está en el historial local.")
        return row

    def analyze(self, data: bytearray, name: str, rate: float, source: str) -> dict:
        # One report per input, source and processing configuration, even after retries.
        digest = hashlib.sha256(f"eegproc-v1|{rate}|{source}|".encode())
        digest.update(data)
        session_id = digest.hexdigest()
        with closing(self.connect()) as db:
            existing = db.execute("SELECT summary, calibration FROM analysis_sessions WHERE id = ?", (session_id,)).fetchone()
        if existing is not None:
            return self.summary(existing)
        # Limit pathological tiny rows before parsing. The recorder caps each export at 150k rows.
        if max(data.count(b"\n"), data.count(b"\r")) > 150_002:
            raise ValueError("El CSV supera el límite de 150 000 muestras por sesión.")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            input_path = root / "session.csv"
            input_path.write_bytes(data)
            artifacts = analyze_training_csv(input_path, root, rate)
            return self.store_analysis(session_id, name, rate, source, artifacts)

    def store_analysis(self, session_id, name, rate, source, artifacts, *, extra=None, payload=None):
        features = artifacts["features"].read_text(encoding="utf-8")
        qc = json.loads(artifacts["qc"].read_text(encoding="utf-8"))
        qc.pop("input_csv", None)
        with artifacts["features"].open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        powers = {}
        for phase in ("rest", "focus"):
            powers[phase] = {}
            for band in BANDS:
                values = [float(r[f"Fp1_{band}"]) for r in rows if r["phase"] == phase and r.get(f"Fp1_{band}")]
                finite = [x for x in values if math.isfinite(x)]
                powers[phase][band] = statistics.median(finite) if finite else None
        created = datetime.now(timezone.utc).isoformat()
        summary = {
            "id": session_id, "created": created, "name": name, "source": source,
            "rate": rate, "samples": qc["sample_count"], "good_samples": qc["quality_zero_samples"],
            "windows": qc["feature_windows"], "phase_windows": qc["phase_window_counts"],
            "calibratable": qc["ready_for_threshold_exploration"], "powers": powers,
        }
        summary.update(extra or {})
        return self.save(summary, features, json.dumps(qc), payload)

    def save(self, summary, features, qc, payload):
        session_id = summary["id"]
        compressed = gzip.compress(payload, compresslevel=1) if payload is not None else None
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO analysis_sessions VALUES (?, ?, ?, ?, ?, NULL)",
                       (session_id, summary["created"], json.dumps(summary, allow_nan=False), features, qc))
            if compressed is not None:
                db.execute("INSERT OR IGNORE INTO training_payloads VALUES (?, ?)", (session_id, compressed))
        return self.summary(self.get(session_id))

    def accept_capture(self, payload):
        session_id = hashlib.sha256(b"training-json-v1|" + payload).hexdigest()
        with closing(self.connect()) as db:
            prior = db.execute("SELECT summary, calibration FROM analysis_sessions WHERE id=?", (session_id,)).fetchone()
        if prior:
            return self.summary(prior)
        capture = CAPTURE.validate_json(payload)
        extra = {"kind": capture.kind, "outcome": capture.outcome, "started_at": capture.started_at.isoformat()}
        if isinstance(capture, AttentionCapture):
            with TemporaryDirectory() as tmp:
                artifacts = analyze_training_samples(capture.samples(), tmp, capture.sample_rate,
                                                     allow_empty_windows=True, partial=capture.outcome == "partial")
                return self.store_analysis(session_id, "Entrenamiento de atención", capture.sample_rate,
                                           capture.source, artifacts, extra=extra, payload=payload)
        count = sum(len(t.samples) for t in capture.trials)
        summary = {**extra, "id": session_id, "created": datetime.now(timezone.utc).isoformat(),
                   "name": "Entrenamiento de parpadeos", "source": capture.source, "samples": count,
                   "trials": len(capture.trials), "confirmed": sum(t.confirmed for t in capture.trials),
                   "calibratable": False}
        return self.save(summary, "", "{}", payload)

    def reanalyze(self, session_id: str) -> dict:
        """Procesa una sesión ya guardada usando el payload almacenado (sin CSV)."""
        with closing(self.connect()) as db:
            row = db.execute("SELECT summary, payload FROM training_payloads WHERE session_id=?", (session_id,)).fetchone()
            if row is None:
                raise ValueError("La sesión no tiene captura guardada.")
            summary = json.loads(row["summary"])
            payload = row["payload"]
        if summary.get("kind") != "attention":
            raise ValueError("Solo se puede analizar automáticamente sesiones de atención.")
        capture = CAPTURE.validate_json(payload)
        if not isinstance(capture, AttentionCapture):
            raise ValueError("La captura no es de tipo atención.")
        extra = {"kind": capture.kind, "outcome": capture.outcome, "started_at": capture.started_at.isoformat()}
        with TemporaryDirectory() as tmp:
            artifacts = analyze_training_samples(capture.samples(), tmp, capture.sample_rate,
                                                 allow_empty_windows=True, partial=capture.outcome == "partial")
            return self.store_analysis(session_id, "Entrenamiento de atención", capture.sample_rate,
                                       capture.source, artifacts, extra=extra, payload=payload)

    def delete_session(self, session_id: str) -> bool:
        """Elimina una sesión individual y todos sus datos asociados."""
        with closing(self.connect()) as db:
            row = db.execute("SELECT id FROM analysis_sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return False
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM training_payloads WHERE session_id=?", (session_id,))
            db.execute("DELETE FROM analysis_sessions WHERE id=?", (session_id,))
        return True

    def capture_payload(self, session_id):
        with closing(self.connect()) as db:
            row = db.execute("SELECT payload FROM training_payloads WHERE session_id=?", (session_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "La sesión seleccionada no tiene una captura automática.")
        return Response(row[0], media_type="application/json", headers={
            "Content-Encoding": "gzip", "Content-Disposition": 'attachment; filename="entrenamiento.json"'})

    def calibrate(self, session_id: str) -> dict:
        row = self.get(session_id)
        if row["calibration"]:
            return self.summary(row)
        if not self.summary(row)["calibratable"]:
            raise ValueError("Completa seis ciclos con ventanas válidas de reposo y atención en ajuste y prueba.")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            features, qc = root / "features.csv", root / "qc.json"
            features.write_text(row["features"], encoding="utf-8")
            qc.write_text(row["qc"], encoding="utf-8")
            result = calibrate_attention(features, qc, root / "calibration.json")
            report = result.read_text(encoding="utf-8")
        with closing(self.connect()) as db, db:
            db.execute("UPDATE analysis_sessions SET calibration = ? WHERE id = ?", (report, session_id))
        return self.summary(self.get(session_id))

    def auto_calibrate(self, session_id: str) -> dict:
        """Calibra automáticamente una sesión ya guardada (atención o parpadeos)."""
        row = self.get(session_id)
        if row["calibration"]:
            return self.summary(row)

        # Obtener el payload almacenado
        with closing(self.connect()) as db:
            payload_row = db.execute(
                "SELECT payload FROM training_payloads WHERE session_id=?", (session_id,)
            ).fetchone()
        if payload_row is None:
            raise ValueError("La sesión no tiene captura guardada.")
        payload = payload_row["payload"]

        capture = CAPTURE.validate_json(payload)

        if isinstance(capture, AttentionCapture):
            if not self.summary(row)["calibratable"]:
                raise ValueError("Completa seis ciclos con ventanas válidas de reposo y atención en ajuste y prueba.")
            with TemporaryDirectory() as temporary:
                root = Path(temporary)
                features, qc = root / "features.csv", root / "qc.json"
                features.write_text(row["features"], encoding="utf-8")
                qc.write_text(row["qc"], encoding="utf-8")
                result = calibrate_attention(features, qc, root / "calibration.json")
                report = result.read_text(encoding="utf-8")
        elif isinstance(capture, BlinkCapture):
            trials = _read_blink_trials(payload)
            report = json.dumps(calibrate_blink(trials), indent=2, ensure_ascii=False)
        else:
            raise ValueError("Tipo de captura no soportado para calibración automática.")

        with closing(self.connect()) as db, db:
            db.execute("UPDATE analysis_sessions SET calibration = ? WHERE id = ?", (report, session_id))
        return self.summary(self.get(session_id))


def local_request(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and urlparse(origin).hostname not in ("localhost", "127.0.0.1", "::1"):
        raise HTTPException(403, "Usa el laboratorio desde la página local de la laptop.")


def lab_router(db_path: Path = DATABASE) -> APIRouter:
    router = APIRouter(prefix="/api/v1")
    sessions = SessionStore(db_path)
    processing = asyncio.Lock()

    @router.get("/sessions")
    def history(limit: int = Query(50, ge=1, le=50), offset: int = Query(0, ge=0)):
        return sessions.history(limit, offset)

    @router.get("/sessions/{session_id}/capture")
    def export_capture(session_id: str):
        return sessions.capture_payload(session_id)

    @router.post("/training/uploads")
    async def upload(request: Request):
        local_request(request)
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            raise HTTPException(415, "Se requiere una captura JSON.")
        if processing.locked():
            raise HTTPException(409, "El laboratorio está procesando otra sesión.")
        async with processing:
            payload = bytearray()
            async for chunk in request.stream():
                if len(payload) + len(chunk) > 24 * 1024 * 1024:
                    raise HTTPException(413, "La sesión supera los 24 MiB.")
                payload.extend(chunk)
            try:
                return await run_in_threadpool(sessions.accept_capture, bytes(payload))
            except ValidationError as exc:
                raise HTTPException(422, "La captura de entrenamiento contiene campos inválidos.") from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except ImportError as exc:
                raise HTTPException(503, "Instala las dependencias de EEGProc en el backend local.") from exc

    @router.get("/sessions/{session_id}/features")
    def export_features(session_id: str):
        row = sessions.get(session_id)
        return Response(row["features"], media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="eeg-features.csv"'})

    @router.get("/sessions/{session_id}/qc")
    def export_qc(session_id: str):
        row = sessions.get(session_id)
        return Response(row["qc"], media_type="application/json",
                        headers={"Content-Disposition": 'attachment; filename="eeg-qc.json"'})

    @router.post("/analysis/process")
    async def analyze(request: Request, sample_rate: float = Query(gt=90, le=4096),
                      source: Literal["recording", "synthetic"] = Query(),
                      name: str = Query(min_length=1, max_length=120)):
        local_request(request)
        if request.headers.get("content-type", "").split(";")[0].strip() != "text/csv":
            raise HTTPException(415, "Selecciona un CSV exportado desde Attention Lab.")
        if processing.locked():
            raise HTTPException(409, "Hay un análisis en curso. Vuelve a intentar al terminar.")
        async with processing:
            payload = bytearray()
            async for chunk in request.stream():
                if len(payload) + len(chunk) > MAX_BYTES:
                    raise HTTPException(413, "El archivo supera los 16 MiB.")
                payload.extend(chunk)
            try:
                return await run_in_threadpool(sessions.analyze, payload, name, sample_rate, source)
            except ImportError as exc:
                raise HTTPException(503, "Instala requirements-analysis.txt en el entorno del servidor.") from exc
            except (ValueError, csv.Error) as exc:
                raise HTTPException(422, f"No se pudo procesar el CSV. {exc}") from exc

    @router.post("/analysis/auto")
    async def auto_analyze(request: Request, session_id: str):
        """Procesa automáticamente una sesión ya guardada (sin subir CSV)."""
        local_request(request)
        if processing.locked():
            raise HTTPException(409, "Hay un análisis en curso. Vuelve a intentar al terminar.")
        async with processing:
            try:
                return await run_in_threadpool(sessions.reanalyze, session_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except ImportError as exc:
                raise HTTPException(503, "Instala requirements-analysis.txt en el entorno del servidor.") from exc

    @router.post("/calibration/auto")
    async def auto_calibrate(request: Request, session_id: str):
        """Calibra automáticamente una sesión ya guardada (atención o parpadeos)."""
        local_request(request)
        if processing.locked():
            raise HTTPException(409, "Hay un análisis en curso. Vuelve a intentar al terminar.")
        async with processing:
            try:
                return await run_in_threadpool(sessions.auto_calibrate, session_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

    @router.delete("/sessions/{session_id}")
    async def delete_session_endpoint(request: Request, session_id: str):
        """Elimina una sesión individual y todos sus datos asociados."""
        local_request(request)
        if processing.locked():
            raise HTTPException(409, "Hay un análisis en curso. Vuelve a intentar al terminar.")
        async with processing:
            deleted = sessions.delete_session(session_id)
            if not deleted:
                raise HTTPException(404, "La sesión no existe.")
            return {"ok": True, "session_id": session_id}

    return router
