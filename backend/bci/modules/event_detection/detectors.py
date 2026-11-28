"""Event Detection Engine (M07).

Independent detectors for attention and blink events. These are pure domain
components with no dependency on ThinkGear, EEGProc, frontend, or Arduino.

They consume normalized EEGSample data and produce classified events.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from backend.bci.core.event_bus import (
    bci_attention_classified,
    bci_blink_classified,
    event_bus,
)
from backend.bci.domain.entities.eeg import BlinkEvent, EEGSample


# ── Attention Detector ─────────────────────────────────────────────────

@dataclass
class AttentionConfig:
    high_threshold: int = 70
    low_threshold: int = 50
    min_high_samples: int = 2   # consecutive samples above high to activate
    max_low_samples: int = 2    # consecutive samples below low to deactivate
    metric_timeout_ms: int = 2500  # data freshness window


@dataclass
class AttentionState:
    active: bool = False
    high_run: int = 0
    low_run: int = 0
    last_attention_ms: float | None = None
    last_quality_ms: float | None = None
    attention: int | None = None
    quality: int | None = None


class AttentionDetector:
    """Classifies attention level using eSense with hysteresis and freshness checks.

    Output events: ATTENTION_HIGH, ATTENTION_LOW, ATTENTION_MAINTAINED, ATTENTION_INVALID.
    """

    def __init__(self, config: AttentionConfig | None = None) -> None:
        self.config = config or AttentionConfig()
        self._state = AttentionState()
        self._last_classification: str | None = None

    def classify(
        self,
        attention: int | None,
        quality: int | None,
        now_ms: float,
    ) -> str:
        """Return the current attention classification.

        Rules:
        - attention == 0 or quality missing/stale → ATTENTION_INVALID
        - attention >= high_threshold for min_high_samples → ATTENTION_HIGH
        - attention <= low_threshold for max_low_samples → ATTENTION_LOW
        - otherwise → maintain previous state (ATTENTION_MAINTAINED)
        """
        # Freshness check
        if (
            attention is None
            or attention == 0
            or quality is None
            or quality > 200
            or self._state.last_attention_ms is None
            or now_ms - self._state.last_attention_ms > self.config.metric_timeout_ms
        ):
            self._state.active = False
            self._state.high_run = 0
            self._state.low_run = 0
            classification = "ATTENTION_INVALID"
        else:
            self._state.attention = attention
            self._state.quality = quality
            self._state.last_attention_ms = now_ms

            if attention >= self.config.high_threshold:
                self._state.high_run += 1
                self._state.low_run = 0
            elif attention <= self.config.low_threshold:
                self._state.low_run += 1
                self._state.high_run = 0
            else:
                # Between thresholds: maintain, decay runs
                self._state.high_run = max(0, self._state.high_run - 1)
                self._state.low_run = max(0, self._state.low_run - 1)

            if not self._state.active and self._state.high_run >= self.config.min_high_samples:
                self._state.active = True
            elif self._state.active and self._state.low_run >= self.config.max_low_samples:
                self._state.active = False

            if self._state.active:
                classification = "ATTENTION_HIGH"
            else:
                classification = "ATTENTION_LOW"

        # Only publish on change
        if classification != self._last_classification:
            self._last_classification = classification
            event_bus.publish(
                bci_attention_classified(
                    session_id="",
                    classification=classification,
                    confidence=1.0 if classification != "ATTENTION_INVALID" else 0.0,
                )
            )

        return classification

    def is_active(self) -> bool:
        return self._state.active

    def reset(self) -> None:
        self._state = AttentionState()
        self._last_classification = None


# ── Blink Detector ─────────────────────────────────────────────────────

BLINK_SINGLE = "SINGLE"
BLINK_DOUBLE = "DOUBLE"
BLINK_NATURAL = "NATURAL"
BLINK_UNKNOWN = "UNKNOWN"
BLINK_REJECTED = "REJECTED"


@dataclass
class BlinkConfig:
    double_window_ms: float = 600.0
    min_interval_ms: float = 150.0
    cooldown_ms: float = 800.0
    min_amplitude: int = 90   # calibrated by user
    min_duration_ms: float = 50.0
    max_duration_ms: float = 400.0


@dataclass
class BlinkCandidate:
    timestamp_ms: float
    amplitude: int
    duration_ms: float | None = None


class BlinkStateMachine:
    """States: IDLE → FIRST_BLINK_CANDIDATE → WAITING_SECOND_BLINK →
    SINGLE_CONFIRMED / DOUBLE_CONFIRMED → COOLDOWN → IDLE"""

    IDLE = "IDLE"
    FIRST_CANDIDATE = "FIRST_BLINK_CANDIDATE"
    WAITING_SECOND = "WAITING_SECOND_BLINK"
    SINGLE_CONFIRMED = "SINGLE_CONFIRMED"
    DOUBLE_CONFIRMED = "DOUBLE_CONFIRMED"
    COOLDOWN = "COOLDOWN"


@dataclass
class BlinkState:
    state: str = BlinkStateMachine.IDLE
    first_blink: BlinkCandidate | None = None
    last_blink_ms: float = 0.0
    cooldown_until: float = 0.0
    pending_since_ms: float = 0.0


class BlinkDetector:
    """Detects and classifies blinks using two interchangeable strategies.

    NativeBlinkDetector: uses BlinkStrength from ThinkGear.
    RawBlinkDetector: analyzes EEG RAW waveform for ocular artifacts.

    Output events: bci.blink.classified with classification SINGLE/DOUBLE/etc.
    """

    def __init__(
        self,
        config: BlinkConfig | None = None,
        strategy: str = "native",  # "native" | "raw"
    ) -> None:
        self.config = config or BlinkConfig()
        self.strategy = strategy
        self._state = BlinkState()
        self._recent_blinks: deque[BlinkCandidate] = deque(maxlen=16)
        self._last_classification: str | None = None

    # ── public API ──

    def classify(
        self,
        sample: EEGSample | None,
        blink_strength: int | None,
        now_ms: float,
    ) -> BlinkEvent | None:
        """Process one normalized sample and return a BlinkEvent if classified.

        Returns None when no classification is ready (e.g. waiting for second
        blink within the double window).
        """
        if self.strategy == "native":
            return self._classify_native(sample, blink_strength, now_ms)
        else:
            return self._classify_raw(sample, blink_strength, now_ms)

    # ── Native strategy (uses ThinkGear BlinkStrength) ──

    def _classify_native(
        self,
        sample: EEGSample | None,
        blink_strength: int | None,
        now_ms: float,
    ) -> BlinkEvent | None:
        # Cooldown check
        if now_ms < self._state.cooldown_until:
            return None

        # Detect a blink candidate from blink_strength
        if blink_strength is not None and blink_strength >= self.config.min_amplitude:
            candidate = BlinkCandidate(
                timestamp_ms=now_ms,
                amplitude=blink_strength,
            )
            return self._process_candidate(candidate, now_ms)

        # Check if pending first blink has expired the double window
        if (
            self._state.state == BlinkStateMachine.WAITING_SECOND
            and now_ms - self._state.pending_since_ms >= self.config.double_window_ms
        ):
            return self._confirm_single(now_ms)

        return None

    # ── RAW strategy (waveform-based ocular artifact detection) ──

    def _classify_raw(
        self,
        sample: EEGSample | None,
        blink_strength: int | None,
        now_ms: float,
    ) -> BlinkEvent | None:
        # In RAW mode we look for deflections in the EEG signal.
        # A blink produces a large, fast deflection in the frontal electrode.
        if sample is None or math.isnan(sample.fp1):
            return None

        if now_ms < self._state.cooldown_until:
            return None

        amplitude = abs(sample.fp1)
        if amplitude >= self.config.min_amplitude:
            candidate = BlinkCandidate(
                timestamp_ms=now_ms,
                amplitude=int(amplitude),
                duration_ms=None,  # would need waveform analysis for duration
            )
            return self._process_candidate(candidate, now_ms)

        if (
            self._state.state == BlinkStateMachine.WAITING_SECOND
            and now_ms - self._state.pending_since_ms >= self.config.double_window_ms
        ):
            return self._confirm_single(now_ms)

        return None

    # ── State machine core ──

    def _process_candidate(
        self,
        candidate: BlinkCandidate,
        now_ms: float,
    ) -> BlinkEvent | None:
        state = self._state.state

        if state == BlinkStateMachine.IDLE:
            self._state.state = BlinkStateMachine.FIRST_CANDIDATE
            self._state.first_blink = candidate
            self._state.last_blink_ms = candidate.timestamp_ms
            self._state.pending_since_ms = candidate.timestamp_ms
            return None  # waiting to see if a second blink follows

        if state == BlinkStateMachine.FIRST_CANDIDATE:
            interval = candidate.timestamp_ms - self._state.last_blink_ms
            if interval < self.config.min_interval_ms:
                # Too close: reject as noise / same blink
                self._state.state = BlinkStateMachine.IDLE
                self._state.first_blink = None
                return self._emit(BLINK_REJECTED, candidate, now_ms, "interval_too_short")

            if interval <= self.config.double_window_ms:
                # Second blink within window → DOUBLE
                self._state.state = BlinkStateMachine.COOLDOWN
                self._state.cooldown_until = now_ms + self.config.cooldown_ms
                self._state.first_blink = None
                return self._emit(BLINK_DOUBLE, candidate, now_ms, f"interval={interval:.0f}ms")
            else:
                # Second blink outside window → first was a SINGLE
                self._confirm_single(now_ms)
                # Start new first candidate
                self._state.state = BlinkStateMachine.FIRST_CANDIDATE
                self._state.first_blink = candidate
                self._state.last_blink_ms = candidate.timestamp_ms
                self._state.pending_since_ms = candidate.timestamp_ms
                return None

        if state == BlinkStateMachine.WAITING_SECOND:
            interval = candidate.timestamp_ms - self._state.last_blink_ms
            if interval <= self.config.double_window_ms:
                self._state.state = BlinkStateMachine.COOLDOWN
                self._state.cooldown_until = now_ms + self.config.cooldown_ms
                self._state.first_blink = None
                return self._emit(BLINK_DOUBLE, candidate, now_ms, f"interval={interval:.0f}ms")
            else:
                return self._confirm_single(now_ms)

        return None

    def _confirm_single(self, now_ms: float) -> BlinkEvent:
        self._state.state = BlinkStateMachine.COOLDOWN
        self._state.cooldown_until = now_ms + self.config.cooldown_ms
        fb = self._state.first_blink
        self._state.first_blink = None
        self._state.last_blink_ms = now_ms
        return self._emit(BLINK_SINGLE, fb, now_ms, "single_confirmed")

    def _emit(
        self,
        classification: str,
        candidate: BlinkCandidate | None,
        now_ms: float,
        detail: str = "",
    ) -> BlinkEvent:
        event = BlinkEvent(
            event_id=f"blink_{int(now_ms * 1000)}",
            session_id="",
            classification=classification,
            confidence=0.9 if classification in (BLINK_SINGLE, BLINK_DOUBLE) else 0.0,
            amplitude=candidate.amplitude if candidate else None,
            duration_ms=candidate.duration_ms if candidate else None,
            interval_ms=None,
            timestamp_ms=now_ms,
            detector=self.strategy,
        )
        self._last_classification = classification
        self._recent_blinks.append(candidate or BlinkCandidate(timestamp_ms=now_ms, amplitude=0))

        event_bus.publish(
            bci_blink_classified(
                session_id="",
                classification=classification,
                confidence=event.confidence,
            )
        )
        return event

    def reset(self) -> None:
        self._state = BlinkState()
        self._recent_blinks.clear()
        self._last_classification = None

    @property
    def state(self) -> str:
        return self._state.state