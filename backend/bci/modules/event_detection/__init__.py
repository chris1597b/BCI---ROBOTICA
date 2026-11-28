"""Event Detection Engine module __init__ (M07)."""

from .detectors import (
    AttentionDetector,
    BlinkDetector,
    AttentionConfig,
    BlinkConfig,
    BlinkStateMachine,
    BLINK_SINGLE,
    BLINK_DOUBLE,
    BLINK_NATURAL,
    BLINK_UNKNOWN,
    BLINK_REJECTED,
)

__all__ = [
    "AttentionDetector",
    "BlinkDetector",
    "AttentionConfig",
    "BlinkConfig",
    "BlinkStateMachine",
    "BLINK_SINGLE",
    "BLINK_DOUBLE",
    "BLINK_NATURAL",
    "BLINK_UNKNOWN",
    "BLINK_REJECTED",
]