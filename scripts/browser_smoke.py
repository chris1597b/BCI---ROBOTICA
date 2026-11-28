"""Inspect the local Chrome debugging session used for visual QA."""

from __future__ import annotations

import argparse
import base64
import json
import time
from pathlib import Path
from urllib.request import urlopen

from websockets.sync.client import connect


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--debug-port", type=int, default=9223)
    parser.add_argument("--width", type=int, default=1440)
    parser.add_argument("--height", type=int, default=1000)
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--live", action="store_true", help="also exercise the UI against the demo backend")
    args = parser.parse_args()
    with urlopen(f"http://127.0.0.1:{args.debug_port}/json", timeout=3) as response:
        tabs = json.load(response)
    tab = next(tab for tab in tabs if tab.get("type") == "page" and tab.get("url") == "http://127.0.0.1:8000/")
    with connect(tab["webSocketDebuggerUrl"], open_timeout=3) as websocket:
        next_id = 100

        def evaluate(expression: str):
            nonlocal next_id
            next_id += 1
            request_id = next_id
            websocket.send(json.dumps({"id": request_id, "method": "Runtime.evaluate", "params": {
                "expression": expression, "returnByValue": True,
            }}))
            while True:
                item = json.loads(websocket.recv(timeout=3))
                if item.get("id") == request_id:
                    if "exceptionDetails" in item.get("result", {}):
                        raise RuntimeError(item["result"]["exceptionDetails"])
                    return item["result"]["result"].get("value")

        websocket.send(json.dumps({"id": 9, "method": "Emulation.setDeviceMetricsOverride", "params": {
            "width": args.width, "height": args.height, "deviceScaleFactor": 1, "mobile": False,
        }}))
        websocket.send(json.dumps({"id": 10, "method": "Runtime.enable"}))
        websocket.send(json.dumps({"id": 11, "method": "Log.enable"}))
        websocket.send(json.dumps({"id": 12, "method": "Page.reload", "params": {"ignoreCache": True}}))
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            try:
                event = json.loads(websocket.recv(timeout=0.5))
            except TimeoutError:
                continue
            if event.get("method") == "Runtime.exceptionThrown":
                raise RuntimeError(json.dumps(event["params"], ensure_ascii=True))
        websocket.send(json.dumps({
            "id": 1,
            "method": "Runtime.evaluate",
            "params": {
                "expression": "JSON.stringify({ready:document.readyState,rootLength:document.querySelector('#root')?.innerHTML.length,body:document.body.innerText.slice(0,300),scrollWidth:document.documentElement.scrollWidth,viewportWidth:window.innerWidth})",
                "returnByValue": True,
            },
        }))
        while True:
            response = json.loads(websocket.recv(timeout=3))
            if response.get("id") == 1:
                value = json.loads(response["result"]["result"]["value"])
                if not value["rootLength"]:
                    raise RuntimeError("React no renderizó el simulador")
                if value["scrollWidth"] > value["viewportWidth"]:
                    raise RuntimeError("El contenido excede el ancho del navegador")
                preview = json.dumps(value["body"][:80], ensure_ascii=True)
                print(f"OK: React renderizo {value['rootLength']} caracteres de DOM; ancho {value['scrollWidth']}/{value['viewportWidth']}; {preview}")
                break
        if args.screenshot:
            websocket.send(json.dumps({"id": 2, "method": "Page.captureScreenshot", "params": {"format": "png"}}))
            while True:
                response = json.loads(websocket.recv(timeout=3))
                if response.get("id") == 2:
                    args.screenshot.parent.mkdir(parents=True, exist_ok=True)
                    args.screenshot.write_bytes(base64.b64decode(response["result"]["data"]))
                    print(f"Captura: {args.screenshot}")
                    break
        if args.live:
            evaluate("document.querySelectorAll('input[type=checkbox]')[1].click()")
            evaluate("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.includes('Conectar backend')).click()")
            for _ in range(20):
                if evaluate("document.querySelector('.mode-pill').textContent.includes('EN VIVO')"):
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("La UI no conectó al WebSocket demo")
            evaluate("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.includes('Armar control')).click()")
            try:
                for _ in range(50):
                    if evaluate("document.querySelector('.command-label').textContent.includes('AVANZAR')"):
                        break
                    time.sleep(0.2)
                else:
                    raise RuntimeError("La UI no mostró FORWARD desde el backend demo")
            finally:
                evaluate("Array.from(document.querySelectorAll('button')).find(b=>b.textContent.includes('STOP')).click()")
            time.sleep(0.3)
            if not evaluate("document.querySelector('.command-label').textContent.includes('DETENIDO')"):
                raise RuntimeError("La UI no mostró STOP tras desarmar")
            print("OK: UI conecto WebSocket, mostro FORWARD y volvio a STOP")


if __name__ == "__main__":
    main()
