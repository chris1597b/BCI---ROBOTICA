"""Exercise the local upload, SQLite history and calibration as one HTTP workflow."""

import asyncio
import gzip
import importlib.util
import json
import math
from pathlib import Path
import tempfile
import unittest
from urllib.parse import urlencode

from fastapi import FastAPI

from backend.bci.lab import lab_router
from test_training_analysis import write_training


async def call(app, path, query=None, body=None, origin="http://127.0.0.1:8001", content_type="text/csv"):
    messages = []
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "scheme": "http", "method": "GET" if body is None else "POST", "path": path,
        "query_string": urlencode(query or {}).encode(), "headers": [
            (b"content-type", content_type.encode()), (b"origin", origin.encode()),
        ], "client": ("127.0.0.1", 54200), "server": ("127.0.0.1", 8001),
    }

    async def receive():
        return {"type": "http.request", "body": body or b"", "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)
    return messages[0]["status"], b"".join(msg.get("body", b"") for msg in messages[1:])


@unittest.skipUnless(importlib.util.find_spec("eegproc"), "EEGProc extra required")
class LocalLabWorkflow(unittest.TestCase):
    def test_direct_attention_upload_and_retry(self):
        started = "2026-11-26T15:00:00Z"
        rows = []
        fs = 128
        for cycle in range(1, 7):
            for phase in ("rest", "focus"):
                focus = phase == "focus"
                for offset in range(7 * fs):
                    raw = round(100 * math.sin(2 * math.pi * (18 if focus else 10) * offset / fs))
                    rows.append([round(len(rows) * 1000 / fs), started, raw, phase, cycle,
                                 0, 80 if focus else 25, 45, focus,
                                 5 if focus else None, 5 if focus else None, True if focus else None])
        capture = dict(version=1, started_at=started, kind="attention", source="recording",
                       outcome="complete", sample_rate=fs, rows=rows)
        payload = json.dumps(capture).encode()
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "history.sqlite3"
            app = FastAPI()
            app.include_router(lab_router(db))
            def post(app, body):
                return asyncio.run(call(app, "/api/v1/training/uploads", body=body, content_type="application/json"))
            status, result = post(app, payload)
            self.assertEqual(status, 200, result[:500])
            session = json.loads(result)
            self.assertEqual((session["kind"], session["samples"], session["calibratable"]),
                             ("attention", len(rows), True))
            self.assertGreater(session["windows"], 0)
            reopened = FastAPI()
            reopened.include_router(lab_router(db))
            self.assertEqual(json.loads(post(reopened, payload)[1]), session)
            _, history = asyncio.run(call(reopened, "/api/v1/sessions"))
            self.assertEqual([s["id"] for s in json.loads(history)], [session["id"]])
            _, raw = asyncio.run(call(reopened, f"/api/v1/sessions/{session['id']}/capture"))
            self.assertEqual(gzip.decompress(raw), payload)
            partial = json.dumps({**capture, "rows": rows[:2], "outcome": "partial"}).encode()
            status, result = post(reopened, partial)
            self.assertEqual(status, 200, result[:500])
            saved = json.loads(result)
            self.assertEqual((saved["outcome"], saved["samples"], saved["windows"], saved["calibratable"]),
                             ("partial", 2, 0, False))

    def test_direct_blink_upload_and_invalid_requests(self):
        trial = dict(number=1, cue="SINGLE_BLINK", prediction="SINGLE", confirmed=True,
                     started=10000, signalOK=True, nativeObserved=True, threshold=90,
                     minInterval=150, maxInterval=600, pulses=[[20, 150]], samples=[])
        capture = dict(version=1, kind="blink", source="synthetic", outcome="partial",
                       started_at="2026-11-26T15:00:00Z", trials=[trial])
        with tempfile.TemporaryDirectory() as tmp:
            app = FastAPI()
            app.include_router(lab_router(Path(tmp) / "lab.sqlite3"))
            def post(capture, **kwargs):
                return asyncio.run(call(app, "/api/v1/training/uploads", body=json.dumps(capture).encode(),
                                        **{"content_type": "application/json", **kwargs}))
            self.assertEqual(post(capture, content_type="text/csv")[0], 415)
            self.assertEqual(post(capture, origin="https://example.com")[0], 403)
            self.assertEqual(post({**capture, "trials": []})[0], 422)
            self.assertEqual(post({**capture, "outcome": "complete"})[0], 422)
            _, history = asyncio.run(call(app, "/api/v1/sessions"))
            self.assertEqual(json.loads(history), [])
            status, result = post(capture)
            self.assertEqual(status, 200, result[:500])
            session = json.loads(result)
            self.assertEqual((session["kind"], session["source"], session["trials"], session["confirmed"]),
                             ("blink", "synthetic", 1, 1))
            _, raw = asyncio.run(call(app, f"/api/v1/sessions/{session['id']}/capture"))
            self.assertEqual(json.loads(gzip.decompress(raw)), capture)

    def test_csv_to_features_to_persistent_calibration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            database = root / "lab.sqlite3"
            source = root / "example.csv"
            write_training(source)
            app = FastAPI()
            app.include_router(lab_router(database))
            options = {"name": "Ejemplo.csv", "source": "synthetic", "sample_rate": 128}
            status, report = asyncio.run(call(app, "/api/v1/analysis/process", options, source.read_bytes()))
            self.assertEqual(status, 200, report[:500])
            session = json.loads(report)
            self.assertEqual((session["source"], session["calibratable"]), ("synthetic", True))
            self.assertGreater(session["powers"]["rest"]["alpha"], 0)
            session_id = session["id"]
            _, features = asyncio.run(call(app, f"/api/v1/sessions/{session_id}/features"))
            self.assertIn(b"Fp1_alpha", features)
            status, result = asyncio.run(call(app, "/api/v1/calibration/generate", {"session_id": session_id}, b""))
            self.assertEqual(status, 200)
            self.assertFalse(json.loads(result)["calibration"]["applied_to_live_control"])
            # Reopen the application on the same database and repeat the original POST.
            reopened = FastAPI()
            reopened.include_router(lab_router(database))
            status, repeated = asyncio.run(call(reopened, "/api/v1/analysis/process", options, source.read_bytes()))
            self.assertEqual(status, 200)
            self.assertIsNotNone(json.loads(repeated)["calibration"])
            _, history = asyncio.run(call(reopened, "/api/v1/sessions"))
            self.assertEqual([session_id], [item["id"] for item in json.loads(history)])

    def test_bad_input_does_not_create_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = FastAPI()
            app.include_router(lab_router(Path(tmp) / "lab.sqlite3"))
            options = {"name": "incompleto.csv", "source": "recording", "sample_rate": 512}
            status, _ = asyncio.run(call(app, "/api/v1/analysis/process", options, b"Fp1\n1\n"))
            self.assertEqual(status, 422)
            status, _ = asyncio.run(call(app, "/api/v1/analysis/process", options, b"Fp1", "https://example.com"))
            self.assertEqual(status, 403)
            _, history = asyncio.run(call(app, "/api/v1/sessions"))
            self.assertEqual(json.loads(history), [])
