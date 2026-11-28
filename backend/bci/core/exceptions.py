"""Core exceptions for the BCI platform."""


class BCIError(RuntimeError):
    """Base exception for all BCI domain errors."""


class DeviceError(BCIError):
    """Device acquisition or connection error."""


class DeviceNotConnectedError(DeviceError):
    """Raised when attempting to use a device that is not connected."""


class SessionError(BCIError):
    """Session management error."""


class CalibrationError(BCIError):
    """Calibration or profiling error."""


class SafetyError(BCIError):
    """Safety controller error."""


class ProcessingError(BCIError):
    """EEG processing error."""