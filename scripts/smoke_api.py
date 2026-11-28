"""Smoke test del backend BCI local.

Comportamiento esperado: sin dispositivo conectado no debe haber señales.
El arranque por defecto usa ``--source thinkgear`` y no inicia adquisición
hasta que se llama a ``POST /api/device/connect``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect


def get_json(url: str) -> dict:
    with urlopen(url, timeout=3) as response:
        return json.load(response)


def post_json(url: str, payload: dict) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=3) as response:
        return json.load(response)


async def smoke(port: int) -> None:
    base = f"http://127.0.0.1:{port}"

    # 1. Sin dispositivo conectado: no hay señales, comando STOP, origen thinkgear.
    status = get_json(base + "/api/status")
    assert status["source"] == "thinkgear", f"origen inesperado: {status['source']}"
    assert status["synthetic"] is False
    assert status["connected"] is False
    assert status["command"] == "STOP"
    assert not status["armed"]
    assert status["raw_window"] == []
    assert status["attention"] is None
    assert status["blink_strength"] is None

    # 2. Activar modo demo explícitamente: solo entonces aparecen señales sintéticas.
    info = post_json(base + "/api/device/connect", {"source": "demo"})
    assert info["ok"] is True
    assert info["synthetic"] is True
    status = get_json(base + "/api/status")
    assert status["source"] == "demo"
    assert status["synthetic"] is True

    # 3. Desconectar: vuelve a no haber señales.
    post_json(base + "/api/device/disconnect", {})
    status = get_json(base + "/api/status")
    assert status["source"] == "thinkgear"
    assert status["synthetic"] is False
    assert status["connected"] is False
    assert status["command"] == "STOP"
    assert status["raw_window"] == []
    assert status["attention"] is None

    print("OK: sin dispositivo no hay señales; solo modo demo explícito genera sintéticos")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    asyncio.run(smoke(args.port))


if __name__ == "__main__":
    main()
