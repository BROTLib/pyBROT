import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass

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


class Transport:
    def __init__(self, ra_in_hours: bool = False, multi_field_commands: bool = False) -> None:
        # Legacy PLCs publish RA telemetry in hours, newer ones in degrees (BROTLib#37). Set True for
        # legacy PLCs: RA fields are then multiplied by 15 on receipt, so Telemetry always holds degrees.
        self.ra_in_hours = ra_in_hours
        # PLCs with BROTLib#39 parse several parameter=value pairs per message, so track()/move() can send one
        # message instead of three. Older PLCs only read the first pair and would drop the rest: keep False there.
        self.multi_field_commands = multi_field_commands
        self.data: dict[str, str] = {}
        # upper-case keys of every telemetry field received so far, see has_field()
        self._received_fields: set[str] = set()
        self.telemetry = Telemetry()
        self._connected = False
        # PLC presence from the retained {site}/Telemetry/status last-will topic; None = unknown
        # (no status message seen yet, broker connection down, or PLC without last-will support)
        self.plc_online: bool | None = None
        self._closing = asyncio.Event()
        self._last_message_at: float | None = None
        self._log_listeners: list[LogListener] = []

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

    def add_log_listener(self, listener: LogListener) -> None:
        """Call ``listener(line)`` for every line received on a log topic. Must not block."""
        self._log_listeners.append(listener)

    def remove_log_listener(self, listener: LogListener) -> None:
        if listener in self._log_listeners:
            self._log_listeners.remove(listener)

    def _emit_log(self, line: LogLine) -> None:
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
