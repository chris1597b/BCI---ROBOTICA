"""Capture ThinkGear packets and RAW samples for reproducible BCI experiments.

Run from the project root with ``py scripts/capture_eeg.py --duration 30``.
The JSONL can later be passed to ``scripts/replay_eeg.py``.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.bci.thinkgear import ThinkGearClient, ThinkGearError


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def capture(duration: float, output_dir: Path, host: str, port: int) -> int:
    if duration <= 0:
        raise ValueError("La duración debe ser positiva")
    output_dir.mkdir(parents=True, exist_ok=True)
    session_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    stem = output_dir / session_id
    csv_path = stem.with_suffix(".csv")
    events_path = stem.with_suffix(".jsonl")
    metadata_path = stem.with_suffix(".metadata.json")

    client = ThinkGearClient(host=host, port=port)
    stop = threading.Event()
    timer = threading.Timer(duration, stop.set)
    started_utc = utc_now()
    started_monotonic = time.monotonic()
    first_received: float | None = None
    first_raw_received: float | None = None
    last_raw_received: float | None = None
    raw_count = 0
    packet_count = 0
    observed_fields: set[str] = set()
    error: str | None = None

    timer.start()
    try:
        with csv_path.open("w", newline="", encoding="utf-8") as csv_file, events_path.open(
            "w", encoding="utf-8"
        ) as events_file:
            writer = csv.writer(csv_file)
            writer.writerow(("sample_index", "received_monotonic", "Fp1"))
            for received_at, packet in client.packets(stop=stop):
                if first_received is None:
                    first_received = received_at
                packet_count += 1
                observed_fields.update(packet)
                events_file.write(
                    json.dumps(
                        {
                            "relative_s": received_at - first_received,
                            "received_monotonic": received_at,
                            "packet": packet,
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                    + "\n"
                )
                raw = packet.get("rawEeg")
                if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
                    if first_raw_received is None:
                        first_raw_received = received_at
                    last_raw_received = received_at
                    writer.writerow((raw_count, received_at, raw))
                    raw_count += 1
    except (OSError, ThinkGearError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        stop.set()
        timer.cancel()
        elapsed = time.monotonic() - started_monotonic
        raw_span = (
            last_raw_received - first_raw_received
            if first_raw_received is not None and last_raw_received is not None
            else None
        )
        metadata = {
            "schema_version": 1,
            "session_id": session_id,
            "source": "thinkgear",
            "host": host,
            "port": port,
            "started_utc": started_utc,
            "ended_utc": utc_now(),
            "duration_requested_s": duration,
            "elapsed_s": elapsed,
            "packet_count": packet_count,
            "raw_sample_count": raw_count,
            "raw_observed_span_s": raw_span,
            "raw_samples_per_second_estimate": ((raw_count - 1) / raw_span) if raw_span and raw_span > 0 else None,
            "observed_fields": sorted(observed_fields),
            "invalid_packets": client.decoder.invalid_packets,
            "csv_path": str(csv_path),
            "events_path": str(events_path),
            "error": error,
        }
        metadata_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"Sesión: {session_id}")
    print(f"Paquetes: {packet_count} | RAW: {raw_count} | JSON inválidos: {client.decoder.invalid_packets}")
    print(f"CSV: {csv_path}\nEventos: {events_path}\nMetadatos: {metadata_path}")
    if error:
        print(f"Captura incompleta: {error}", file=sys.stderr)
        return 2
    if packet_count == 0:
        print("No se recibieron paquetes; revise ThinkGear Connector y el dispositivo.", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Capturar EEG RAW y eventos ThinkGear")
    parser.add_argument("--duration", type=float, default=30.0, help="segundos de captura (por defecto: 30)")
    parser.add_argument("--output-dir", type=Path, default=PROJECT_ROOT / "data" / "raw")
    parser.add_argument("--host", default="127.0.0.1", help="sólo se admite loopback local")
    parser.add_argument("--port", type=int, default=13854)
    args = parser.parse_args()
    try:
        return capture(args.duration, args.output_dir, args.host, args.port)
    except ValueError as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
