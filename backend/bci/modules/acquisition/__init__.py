"""Acquisition module __init__."""

from .manager import AcquisitionManager, acquisition_manager
from .adapters import (
    ThinkGearAdapter,
    SerialEEGAdapter,
    ReplayAdapter,
    MockEEGAdapter,
)

__all__ = [
    "AcquisitionManager",
    "acquisition_manager",
    "ThinkGearAdapter",
    "SerialEEGAdapter",
    "ReplayAdapter",
    "MockEEGAdapter",
]