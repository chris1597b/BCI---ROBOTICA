from __future__ import annotations

import unittest

from backend.bci.control import ControlConfig, DecisionEngine


def metrics(attention: int = 78, quality: int = 0) -> dict:
    return {"poorSignalLevel": quality, "eSense": {"attention": attention, "meditation": 44}}


class DecisionEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = DecisionEngine()
        self.engine.set_armed(True, 0.0)
        self.engine.ingest(metrics(), 0.1)

    def test_start_requires_fresh_good_metrics_and_explicit_arm(self) -> None:
        empty = DecisionEngine()
        self.assertEqual(empty.snapshot(0)["command"], "STOP")
        empty.set_armed(True, 0)
        self.assertEqual(empty.snapshot(0)["reason"], "disconnected")
        empty.ingest({"rawEeg": 2}, 0.1)
        self.assertEqual(empty.snapshot(0.1)["reason"], "stale_quality")
        empty.ingest(metrics(), 0.2)
        self.assertEqual(empty.snapshot(0.2)["command"], "FORWARD")

    def test_attention_hysteresis_and_zero_are_safe(self) -> None:
        self.assertEqual(self.engine.snapshot(0.1)["command"], "FORWARD")
        self.engine.ingest(metrics(60), 0.3)
        self.assertEqual(self.engine.snapshot(0.3)["command"], "FORWARD")
        self.engine.ingest(metrics(50), 0.4)
        self.assertEqual(self.engine.snapshot(0.4)["command"], "STOP")
        self.engine.ingest(metrics(0), 0.5)
        self.assertEqual(self.engine.snapshot(0.5)["reason"], "invalid_attention")
        self.engine.ingest(metrics(78), 0.6)
        self.assertEqual(self.engine.snapshot(0.6)["command"], "FORWARD")

    def test_poor_or_stale_signal_stops_and_requires_fresh_high_attention(self) -> None:
        self.engine.ingest({"poorSignalLevel": 200}, 0.2)
        self.assertEqual(self.engine.snapshot(0.2)["reason"], "poor_signal")
        self.engine.ingest({"poorSignalLevel": 0}, 0.3)
        self.assertEqual(self.engine.snapshot(0.3)["command"], "STOP")
        self.engine.ingest(metrics(), 0.4)
        self.assertEqual(self.engine.snapshot(0.4)["command"], "FORWARD")
        self.assertEqual(self.engine.snapshot(3.1)["command"], "STOP")

    def test_single_blink_waits_then_turns_for_bounded_duration(self) -> None:
        self.engine.ingest({"blinkStrength": 130}, 0.2)
        self.assertEqual(self.engine.snapshot(0.3)["command"], "FORWARD")
        self.assertIsNone(self.engine.snapshot(0.3)["blink_event"])
        turned = self.engine.snapshot(0.71)
        self.assertEqual(turned["command"], "LEFT")
        self.assertEqual(turned["blink_event"], "SINGLE")
        self.assertEqual(turned["event_id"], 1)
        self.assertEqual(self.engine.snapshot(1.12)["command"], "FORWARD")

    def test_double_blink_emits_only_right(self) -> None:
        self.engine.ingest({"blinkStrength": 130}, 0.2)
        self.engine.ingest({"blinkStrength": 140}, 0.4)
        status = self.engine.snapshot(0.4)
        self.assertEqual(status["blink_event"], "DOUBLE")
        self.assertEqual(status["command"], "RIGHT")
        self.assertEqual(status["event_id"], 1)
        self.assertEqual(self.engine.snapshot(0.8)["command"], "FORWARD")

    def test_low_attention_cancels_pending_and_active_turns(self) -> None:
        self.engine.ingest({"blinkStrength": 130}, 0.2)
        self.engine.ingest(metrics(45), 0.3)
        self.engine.ingest({"blinkStrength": 140}, 0.4)
        self.assertEqual(self.engine.snapshot(1.0)["command"], "STOP")
        self.assertIsNone(self.engine.snapshot(1.0)["blink_event"])

        self.engine.ingest(metrics(80), 1.1)
        self.engine.ingest({"blinkStrength": 130}, 1.2)
        self.engine.ingest({"blinkStrength": 140}, 1.4)
        self.assertEqual(self.engine.snapshot(1.4)["command"], "RIGHT")
        self.engine.ingest(metrics(50), 1.45)
        stopped = self.engine.snapshot(1.45)
        self.assertEqual(stopped["command"], "STOP")
        self.assertIsNone(stopped["blink_event"])

    def test_silent_link_requires_rearming_even_without_polling(self) -> None:
        for poll_during_gap in (False, True):
            with self.subTest(poll_during_gap=poll_during_gap):
                engine = DecisionEngine()
                engine.set_armed(True, 0.0)
                engine.ingest(metrics(), 0.1)
                if poll_during_gap:
                    stalled = engine.snapshot(3.0)
                    self.assertFalse(stalled["armed"])
                    self.assertFalse(stalled["connected"])
                engine.ingest(metrics(), 3.2)
                returned = engine.snapshot(3.2)
                self.assertTrue(returned["connected"])
                self.assertFalse(returned["armed"])
                self.assertEqual(returned["command"], "STOP")
                engine.set_armed(True, 3.3)
                engine.ingest(metrics(), 3.4)
                self.assertEqual(engine.snapshot(3.4)["command"], "FORWARD")

    def test_disarm_and_disconnect_stop(self) -> None:
        self.engine.set_armed(False, 0.2)
        self.assertEqual(self.engine.snapshot(0.2)["command"], "STOP")
        self.assertEqual(self.engine.snapshot(0.2)["reason"], "disarmed")
        self.engine.set_armed(True, 0.3)
        self.engine.ingest(metrics(), 0.4)
        self.engine.disconnect()
        self.assertEqual(self.engine.snapshot(0.4)["reason"], "disarmed")

    def test_invalid_configuration_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ControlConfig(attention_low=70, attention_high=50)


if __name__ == "__main__":
    unittest.main()
