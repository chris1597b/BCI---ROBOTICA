"""Protocol tests for fragmented, binary-prefixed and authorized TGC streams."""

from __future__ import annotations

import json
import contextlib
import csv
import io
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.bci.thinkgear import ThinkGearClient, ThinkGearDecoder, ThinkGearError
from scripts.capture_eeg import capture
from scripts.replay_eeg import replay


class DecoderTests(unittest.TestCase):
    def test_fragmented_cr_delimited_packets(self) -> None:
        decoder = ThinkGearDecoder()
        self.assertEqual(decoder.feed(b'{"raw'), [])
        self.assertEqual(decoder.feed(b'Eeg":12}\r{"blinkStrength":'), [{"rawEeg": 12}])
        self.assertEqual(decoder.feed(b'155}\r'), [{"blinkStrength": 155}])
        self.assertEqual(decoder.invalid_packets, 0)

    def test_initial_binary_and_non_object_frames_do_not_abort(self) -> None:
        decoder = ThinkGearDecoder()
        packets = decoder.feed(b'\xaa\xff\r[]\r{"poorSignalLevel":0}\r')
        self.assertEqual(packets, [{"poorSignalLevel": 0}])
        self.assertEqual(decoder.invalid_packets, 2)

    def test_oversized_incomplete_frame_is_discarded(self) -> None:
        decoder = ThinkGearDecoder(max_buffer=8)
        self.assertEqual(decoder.feed(b"xxxxxxxxx"), [])
        self.assertEqual(decoder.feed(b'{"x":1}\r'), [{"x": 1}])
        self.assertEqual(decoder.invalid_packets, 1)


class FakeSocket:
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = iter(chunks)
        self.sent: list[bytes] = []
        self.timeout: float | None = None

    def __enter__(self) -> "FakeSocket":
        return self

    def __exit__(self, *_args: object) -> None:
        pass

    def settimeout(self, timeout: float) -> None:
        self.timeout = timeout

    def sendall(self, data: bytes) -> None:
        self.sent.append(data)

    def recv(self, _size: int) -> bytes:
        return next(self.chunks)


class ClientTests(unittest.TestCase):
    def test_authorized_client_configures_json_raw_and_yields_data(self) -> None:
        connection = FakeSocket([b'{"isAuthorized":true}\r{"rawEeg":42}\r'])
        stop = threading.Event()
        with patch("backend.bci.thinkgear.socket.create_connection", return_value=connection):
            stream = ThinkGearClient().packets(stop=stop)
            timestamp, packet = next(stream)
            stop.set()
            self.assertEqual(list(stream), [])
        self.assertIsInstance(timestamp, float)
        self.assertEqual(packet, {"rawEeg": 42})
        self.assertEqual(json.loads(connection.sent[0]), {
            "appName": "BCI Robot Lab", "appKey": "3a83c44d176caef64e46a8c3ea1d671168501a13"
        })
        self.assertEqual(json.loads(connection.sent[1]), {"enableRawOutput": True, "format": "Json"})

    def test_denied_authorization_does_not_yield_packets(self) -> None:
        connection = FakeSocket([b'{"isAuthorized":false}\r'])
        with patch("backend.bci.thinkgear.socket.create_connection", return_value=connection):
            stream = ThinkGearClient().packets()
            with self.assertRaises(ThinkGearError):
                next(stream)

    def test_non_local_host_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ThinkGearClient(host="192.168.0.20")


class RecordingTests(unittest.TestCase):
    def test_capture_writes_csv_jsonl_and_metadata(self) -> None:
        class RecordedClient:
            def __init__(self, **_kwargs: object) -> None:
                self.decoder = SimpleNamespace(invalid_packets=0)

            def packets(self, stop: threading.Event):
                yield 10.0, {"poorSignalLevel": 0, "eSense": {"attention": 78}}
                yield 10.1, {"rawEeg": 12}
                yield 10.2, {"rawEeg": -14}

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir)
            with patch("scripts.capture_eeg.ThinkGearClient", RecordedClient), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(capture(1.0, output_dir, "127.0.0.1", 13854), 0)
            with next(output_dir.glob("*.csv")).open(newline="", encoding="utf-8") as source:
                rows = list(csv.reader(source))
            self.assertEqual(rows[0], ["sample_index", "received_monotonic", "Fp1"])
            self.assertEqual(rows[1:], [["0", "10.1", "12"], ["1", "10.2", "-14"]])
            events = [json.loads(line) for line in next(output_dir.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 3)
            self.assertEqual(events[0]["relative_s"], 0)
            self.assertAlmostEqual(events[2]["relative_s"], 0.2)
            metadata = json.loads(next(output_dir.glob("*.metadata.json")).read_text(encoding="utf-8"))
            self.assertEqual(metadata["raw_sample_count"], 2)
            self.assertIn("eSense", metadata["observed_fields"])

    def test_replay_emits_forward_then_delayed_single_blink(self) -> None:
        packets = [
            {"relative_s": 0.0, "packet": {"poorSignalLevel": 0}},
            {"relative_s": 0.1, "packet": {"eSense": {"attention": 78}}},
            {"relative_s": 0.2, "packet": {"blinkStrength": 130}},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            fixture = Path(temp_dir) / "fixture.jsonl"
            fixture.write_text("\n".join(json.dumps(event) for event in packets) + "\n", encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(replay(fixture, speed=1, arm=True, no_wait=True, output=None), 0)
            states = [json.loads(line)["state"] for line in output.getvalue().splitlines()]
            commands = [state["command"] for state in states]
            self.assertEqual([command for index, command in enumerate(commands) if index == 0 or command != commands[index - 1]],
                             ["STOP", "FORWARD", "LEFT"])
            self.assertEqual(states[-1]["blink_event"], "SINGLE")


if __name__ == "__main__":
    unittest.main()
