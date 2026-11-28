from __future__ import annotations

import unittest

from backend.bci.api import BCIRuntime


class LiveTelemetryTests(unittest.TestCase):
    def test_scanning_and_stale_raw_never_look_like_live_eeg(self) -> None:
        runtime = BCIRuntime(source="thinkgear")
        runtime.ingest(
            {"rawEeg": 42, "poorSignalLevel": 0, "eSense": {"attention": 70}},
            now=10.0,
        )
        self.assertEqual(runtime._snapshot(10.1)["raw_window"], [42.0])
        self.assertEqual(runtime._snapshot(11.1)["raw_window"], [])

        runtime.ingest({"status": "scanning", "poorSignalLevel": 200, "rawEeg": 99, "blinkStrength": 110}, now=11.2)
        status = runtime._snapshot(11.2)
        self.assertFalse(status["connected"])
        self.assertEqual(status["raw_window"], [])
        self.assertIsNone(status["attention"])
        self.assertEqual(status["signal_quality"], 200)
        self.assertEqual(status["command"], "STOP")
        self.assertEqual(status["blink_count"], 0)
        runtime.ingest({"rawEeg": 8}, now=11.3)
        self.assertEqual(runtime._snapshot(11.3)["raw_window"], [8])
        self.assertIsNone(runtime._snapshot(11.3)["signal_quality"])

    def test_fresh_raw_cannot_revive_old_samples_or_metrics(self) -> None:
        runtime = BCIRuntime(source="thinkgear")
        runtime.ingest({"rawEeg": 1, "poorSignalLevel": 0, "eSense": {"attention": 78, "meditation": 65}}, now=10)
        runtime.ingest({"rawEeg": 2}, now=10.5)
        runtime.ingest({"eSense": {"meditation": 34}}, now=12)
        runtime.ingest({"rawEeg": 3}, now=12.6)
        status = runtime._snapshot(12.7)
        self.assertTrue(status["connected"])
        self.assertEqual(status["raw_window"], [3])
        self.assertIsNone(status["signal_quality"])
        self.assertIsNone(status["attention"])
        self.assertEqual(status["meditation"], 34)
        runtime.ingest({"eSense": {"attention": 79}}, now=14)
        self.assertIsNone(runtime._snapshot(14.7)["meditation"])
        self.assertEqual(runtime._snapshot(14.7)["attention"], 79)


if __name__ == "__main__":
    unittest.main()
