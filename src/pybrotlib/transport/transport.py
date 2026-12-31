import asyncio
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass

from ..exceptions import LOCAL_REASON, CommandRefused
from ..telemetry import Telemetry

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LogLine:
    """One line of the PLC log topic (``{site}/Log``)."""

    topic: str
    level: str
    message: str
    host: str | None = None


LogListener = Callable[[LogLine], None]

# "MQTT <verb> refused: <reason>" or "... rejected: ...", from BROTLib FB_Comm_MQTT_Influx._Refuse. A detail may follow
# the reason after ": ", and "(<n> repeats not shown)" may be appended.
_REFUSAL = re.compile(r"^MQTT (?P<verb>\S+) (?:refused|rejected): (?P<reason>.+)$")

# The PLC sends the same refusal text to the log topic at most once in this time (BROTLib tRefusalRepeat, T#5S).
# A command repeated within it is refused without a new log line, so a refusal this much older than the command
# still counts for it.
REFUSAL_REPEAT = 5.0

DEFAULT_COMMAND_CHANNEL = "Telescope"


@dataclass(frozen=True)
class CommandRefusal:
    """The last refusal of one command verb seen on a log topic."""

    verb: str
    reason: str
    message: str
    at: float  # time.monotonic() when it was received

    @property
    def local(self) -> bool:
        return self.reason.startswith(LOCAL_REASON)


class Transport:
    def __init__(
        self,
        ra_in_hours: bool = False,
        multi_field_commands: bool = False,
        command_channel: str = DEFAULT_COMMAND_CHANNEL,
    ) -> None:
        # Legacy PLCs publish RA telemetry in hours, newer ones in degrees (BROTLib#37). Set True for
        # legacy PLCs: RA fields are then multiplied by 15 on receipt, so Telemetry always holds degrees.
        self.ra_in_hours = ra_in_hours
        # PLCs with BROTLib#39 parse several parameter=value pairs per message, so track()/move() can send one
        # message instead of three. Older PLCs only read the first pair and would drop the rest: keep False there.
        self.multi_field_commands = multi_field_commands
        # Commands go to {site}/{command_channel}/SET. PLCs with a second command topic (BROTLib sTopicSubLocal,
        # IAG50cm: "Local") accept that one in both positions of the cabinet key, and the default one only in Remote.
        self.command_channel = command_channel
        self.data: dict[str, str] = {}
        # upper-case keys of every telemetry field received so far, see has_field()
        self._received_fields: set[str] = set()
        # time.monotonic() of the last value of each field since the broker connection was (re)established
        self._field_times: dict[str, float] = {}
        self.telemetry = Telemetry()
        self._connected = False
        # PLC presence from the retained {site}/Telemetry/status last-will topic; None = unknown
        # (no status message seen yet, broker connection down, or PLC without last-will support)
        self.plc_online: bool | None = None
        self._closing = asyncio.Event()
        self._last_message_at: float | None = None
        self._log_listeners: list[LogListener] = []
        # last refusal per command verb, see last_refusal()
        self._refusals: dict[str, CommandRefusal] = {}

    async def close(self) -> None:
        self._closing.set()

    async def run(self) -> None:
        pass

    async def publish(self, topic: str, message: str, qos: int = 1) -> None:
        pass

    @property
    def connected(self) -> bool:
        return self._connected

    def telemetry_age(self) -> float | None:
        """Seconds since the last message was received, or None if none ever was."""
        if self._last_message_at is None:
            return None
        return time.monotonic() - self._last_message_at

    def has_field(self, key: str) -> bool:
        """Whether the PLC has published the telemetry field ``key`` since the transport was created.

        Case-insensitive, e.g. ``POSITION.INSTRUMENTAL.DEROT.TARGETDISTANCE``. Fields of :class:`Telemetry` default to
        0 or empty, so this tells a field the PLC does not publish (older firmware) from one that is really zero.
        """
        return key.upper() in self._received_fields

    def field_age(self, key: str) -> float | None:
        """Seconds since the telemetry field ``key`` was last received, None if not since the last (re)connect.

        Case-insensitive like :meth:`has_field`. After a reconnect the value in :class:`Telemetry` is still the old one
        until the PLC publishes the field again, so check this before relying on a value that must be current.
        """
        at = self._field_times.get(key.upper())
        return None if at is None else time.monotonic() - at

    def command_topic(self, site: str) -> str:
        """Topic for commands to the PLC of ``site``."""
        return f"{site}/{self.command_channel}/SET"

    def add_log_listener(self, listener: LogListener) -> None:
        """Call ``listener(line)`` for every line received on a log topic. Must not block."""
        self._log_listeners.append(listener)

    def remove_log_listener(self, listener: LogListener) -> None:
        if listener in self._log_listeners:
            self._log_listeners.remove(listener)

    def last_refusal(self, verbs: str | Iterable[str], since: float | None = None) -> CommandRefusal | None:
        """The most recent refusal of one of ``verbs``, or None.

        ``since`` is a ``time.monotonic()`` value, normally taken just before sending the command. Refusals received
        before ``since - REFUSAL_REPEAT`` are ignored: the PLC does not log a repeated refusal within that window, so an
        older line can't be told apart from an answer to the new command. The window means that a refusal of up to
        5 s before the command is also reported, e.g. right after the key went back to Remote.
        """
        if isinstance(verbs, str):
            verbs = [verbs]
        found = [self._refusals[v] for v in verbs if v in self._refusals]
        if since is not None:
            found = [r for r in found if r.at >= since - REFUSAL_REPEAT]
        if not found:
            return None
        return max(found, key=lambda r: r.at)

    def raise_if_refused(self, verbs: str | Iterable[str], since: float | None = None) -> None:
        """Raise :class:`CommandRefused` if :meth:`last_refusal` finds one."""
        refusal = self.last_refusal(verbs, since)
        if refusal is not None:
            raise CommandRefused(refusal.verb, refusal.reason, refusal.message)

    def _record_refusal(self, line: LogLine) -> None:
        if line.level.upper() not in ("WARNING", "ERROR"):
            return
        match = _REFUSAL.match(line.message)
        if match is None:
            return
        refusal = CommandRefusal(
            verb=match.group("verb"), reason=match.group("reason"), message=line.message, at=time.monotonic()
        )
        self._refusals[refusal.verb] = refusal
        if refusal.local:
            log.warning("PLC refused %s: %s", refusal.verb, refusal.reason)

    def _emit_log(self, line: LogLine) -> None:
        self._record_refusal(line)
        # a failing listener must not stop the others or the message loop
        for listener in list(self._log_listeners):
            try:
                listener(line)
            except Exception:
                log.exception("Error in log listener for %s.", line.topic)

    @asynccontextmanager
    async def watch_log(self, topic: str) -> AsyncIterator["asyncio.Queue[LogLine]"]:
        """Collect the lines of one log topic (exact match) while the context is open.

        Open it before sending the command whose answer is wanted, the PLC may answer while still sending.
        """
        queue: asyncio.Queue[LogLine] = asyncio.Queue()

        def listener(line: LogLine) -> None:
            if line.topic == topic:
                queue.put_nowait(line)

        self.add_log_listener(listener)
        try:
            yield queue
        finally:
            self.remove_log_listener(listener)
