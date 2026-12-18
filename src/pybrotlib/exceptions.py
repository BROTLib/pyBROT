class PointingModelError(Exception):
    """Base class for errors of ``set_pointing_model`` / ``reset_pointing_model``."""


class PointingModelRefused(PointingModelError):
    """The PLC refused or dropped the set; ``message`` is the log line it answered with."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class PointingModelUnconfirmed(PointingModelError):
    """Neither a refusal nor a confirmation arrived in time. The set may or may not be active:
    check ``BROTTelescope.pointing_model``."""


__all__ = ["PointingModelError", "PointingModelRefused", "PointingModelUnconfirmed"]
