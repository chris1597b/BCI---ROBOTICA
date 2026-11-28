"""Replay recorded ThinkGear JSONL through the deterministic decision engine.

Run ``py scripts/replay_eeg.py data/raw/<session>.jsonl --arm --no-wait``.
Only command/state transitions are printed, so high-rate RAW does not flood stdout.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.bci.control import DecisionEngine


def read_events(path: Path) -> Iterator[tuple[float, dict]]:
    previous = -1.0
    with path.open("r", encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
                relative_s = float(event["relative_s"])
                packet = event["packet"]
            except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
                raise ValueError(f"Línea {line_number}: evento JSONL inválido") from exc
            if not math.isfinite(relative_s) or relative_s < 0 or relative_s < previous:
                raise ValueError(f"Línea {line_number}: relative_s debe ser creciente y no negativo")
            if not isinstance(packet, dict):
                raise ValueError(f"Línea {line_number}: packet debe ser un objeto JSON")
            previous = relative_s
            yield relative_s, packet


def replay(path: Path, speed: float, arm: bool, no_wait: bool, output: Path | None) -> int:
    if speed <= 0 or not math.isfinite(speed):
        raise ValueError("--speed debe ser positivo y finito")
    engine = DecisionEngine(source="replay")
    if arm:
        engine.set_armed(True, 0.0)
    started = time.monotonic()
    count = 0
    last_at = 0.0
    previous_state: tuple[str, str, int | None] | None = None
    output_file = None
    try:
        if output is not None:
            output.parent.mkdir(parents=True, exist_ok=True)
            output_file = output.open("w", encoding="utf-8")

        def publish(at: float) -> None:
            nonlocal previous_state
            snapshot = engine.snapshot(at)
            state = (snapshot["command"], snapshot["reason"], snapshot["event_id"])
            if state == previous_state:
                return
            previous_state = state
            record = {"relative_s": at, "state": snapshot}
            line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            print(line)
            if output_file is not None:
                output_file.write(line + "\n")

        publish(0.0)
        for at, packet in read_events(path):
            if not no_wait:
                delay = at / speed - (time.monotonic() - started)
                if delay > 0:
                    time.sleep(delay)
            engine.ingest(packet, at)
            publish(at)
            count += 1
            last_at = at
        if count == 0:
            raise ValueError("El archivo no contiene eventos")
        tail_at = last_at + engine.config.blink_window_s + 0.001
        if not no_wait:
            delay = tail_at / speed - (time.monotonic() - started)
            if delay > 0:
                time.sleep(delay)
        publish(tail_at)
    finally:
        if output_file is not None:
            output_file.close()
    print(f"Replay completo: {count} paquetes; último tiempo relativo {last_at:.3f} s", file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Reproducir eventos ThinkGear JSONL")
    parser.add_argument("input", type=Path, help="archivo .jsonl de captura o fixture")
    parser.add_argument("--speed", type=float, default=1.0, help="factor de velocidad de reproducción")
    parser.add_argument("--arm", action="store_true", help="habilitar comandos del motor durante el replay")
    parser.add_argument("--no-wait", action="store_true", help="procesar sin pausas de tiempo real")
    parser.add_argument("--output", type=Path, help="guardar transiciones en JSONL")
    args = parser.parse_args()
    try:
        return replay(args.input, args.speed, args.arm, args.no_wait, args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
