"""Report field availability and basic quality from a ThinkGear JSONL capture."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path


def summarize(path: Path) -> dict:
    fields: Counter[str] = Counter()
    quality: Counter[int] = Counter()
    attention: list[int] = []
    meditation: list[int] = []
    blinks: list[int] = []
    statuses: Counter[str] = Counter()
    total = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        packet = json.loads(line)["packet"]
        total += 1
        fields.update(packet.keys())
        if isinstance(packet.get("poorSignalLevel"), int):
            quality[packet["poorSignalLevel"]] += 1
        esense = packet.get("eSense")
        if isinstance(esense, dict):
            if isinstance(esense.get("attention"), int):
                attention.append(esense["attention"])
            if isinstance(esense.get("meditation"), int):
                meditation.append(esense["meditation"])
        if isinstance(packet.get("blinkStrength"), int):
            blinks.append(packet["blinkStrength"])
        if "status" in packet:
            statuses[str(packet["status"])] += 1
    return {
        "packets": total,
        "field_counts": dict(fields),
        "quality_counts": dict(quality),
        "attention_count": len(attention),
        "attention_zero_count": attention.count(0),
        "attention_min_max": [min(attention), max(attention)] if attention else None,
        "meditation_count": len(meditation),
        "blink_count": len(blinks),
        "blink_min_max": [min(blinks), max(blinks)] if blinks else None,
        "status_counts": dict(statuses),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Resumir captura ThinkGear JSONL")
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.input), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
