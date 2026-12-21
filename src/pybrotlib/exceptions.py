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


class CommandRefused(Exception):
    """The PLC refused a command and said so on its log topic (``MQTT <verb> refused: <reason>``).

    ``local`` is True when the reason is the cabinet switch on Local: the PLC then refuses every command that moves
    something or resets it, until somebody turns the key back to Remote. Retrying does not help.
    """

    def __init__(self, verb: str, reason: str, message: str) -> None:
        super().__init__(message)
        self.verb = verb
        self.reason = reason
        self.message = message

    @property
    def local(self) -> bool:
        return self.reason.startswith(LOCAL_REASON)


# the reason BROTLib gives when the cabinet switch is on Local (FB_Comm_MQTT_Influx, F_MqttVerbIsMotion)
LOCAL_REASON = "cabinet switch on Local"


__all__ = ["CommandRefused", "LOCAL_REASON", "PointingModelError", "PointingModelRefused", "PointingModelUnconfirmed"]
