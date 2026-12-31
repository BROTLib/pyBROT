import asyncio
import logging
import time
from typing import get_type_hints

from aiomqtt import Client, Message, MqttError

from .transport import DEFAULT_COMMAND_CHANNEL, LogLine, Transport

log = logging.getLogger(__name__)

# RA telemetry fields that legacy PLCs publish in hours (all other angles are degrees)
_RA_FIELDS = frozenset(
    {
        "OBJECT.EQUATORIAL.RA",
        "OBJECT.EQUATORIAL.RA_ICRS",
        "POSITION.EQUATORIAL.RA_ICRS",
        "POSITION.EQUATORIAL.RA_J2000",
    }
)

_POINTING_MODEL_PREFIX = "POINTING.MODEL."
_POINTING_MODEL_INFO_FIELDS = frozenset({"TYPE", "ID", "SOURCE"})

_INITIAL_BACKOFF = 1.0
_MAX_BACKOFF = 30.0

# upper bound for waiting on a connection plus the broker's PUBACK (QoS 1) in publish()
_PUBLISH_TIMEOUT = 10.0


def _split_field(field: str) -> tuple[str, str] | None:
    """Split an Influx line-protocol field set into (key, value), dropping an optional trailing timestamp."""
    key, sep, rest = field.partition("=")
    if not sep or not key:
        return None
    if rest.startswith('"'):
        # quoted string: runs to the closing unescaped quote and may contain spaces
        i = 1
        while i < len(rest) and rest[i] != '"':
            i += 2 if rest[i] == "\\" else 1
        return key, rest[: i + 1]
    return key, rest.partition(" ")[0]


def _unescape(text: str, escaped: str) -> str:
    """Remove the backslash in front of each character of ``escaped`` (a backslash before any other stays)."""
    out = []
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text) and text[i + 1] in escaped:
            i += 1
        out.append(text[i])
        i += 1
    return "".join(out)


def _split_unescaped(text: str, sep: str) -> list[str]:
    """Split at ``sep`` where it is not preceded by a backslash (the escapes stay in the parts)."""
    parts = []
    start = 0
    i = 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == sep:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    parts.append(text[start:])
    return parts


def parse_log_line(payload: str) -> tuple[str, str, str | None] | None:
    """Parse ``log,host=<host>,level=<LEVEL> message="<text>"`` into (level, message, host).

    Returns None for a line without a level or message. A message cut off before its closing quote is
    returned as far as it goes. An optional trailing timestamp is ignored.
    """
    # tag set and field set are separated by the first unescaped space
    text = payload.strip()
    head = _split_unescaped(text, " ")[0]
    if len(head) == len(text):
        return None
    tags: dict[str, str] = {}
    for tag in _split_unescaped(head, ",")[1:]:
        key, sep, value = tag.partition("=")
        if sep:
            tags[key] = _unescape(value, ", =\\")
    level = tags.get("level")

    # the message may contain unescaped spaces: it runs to its closing quote, not to the next space
    fields = text[len(head) + 1 :]
    if not fields.startswith('message="'):
        return None
    out = []
    i = len('message="')
    while i < len(fields) and fields[i] != '"':
        if fields[i] == "\\" and i + 1 < len(fields) and fields[i + 1] in '"\\':
            i += 1
        out.append(fields[i])
        i += 1
    if not level:
        return None
    return level, "".join(out), tags.get("host")


class MQTTTransport(Transport):
    def __init__(
        self,
        host: str,
        port: int,
        ra_in_hours: bool = False,
        multi_field_commands: bool = False,
        command_channel: str = DEFAULT_COMMAND_CHANNEL,
    ) -> None:
        super().__init__(
            ra_in_hours=ra_in_hours, multi_field_commands=multi_field_commands, command_channel=command_channel
        )

        self.host = host
        self.port = port
        self._client: Client | None = None
        self._connected_event = asyncio.Event()

    def __str__(self) -> str:
        return f"MQTT(host={self.host}, port={self.port})"

    async def publish(self, topic: str, message: str, qos: int = 1) -> None:
        # reuse the persistent connection from run() instead of opening a fresh one per
        # call -- each connect/publish/disconnect cycle used to expose every command to
        # paho-mqtt's blocking (non-executor) socket send, which could stall the whole
        # event loop for several seconds on a slow/congested broker connection.
        # QoS 1 (default): the broker delivers at the lower of publisher and subscriber QoS, and the
        # PLC subscribes to SET at QoS 1. The call waits for the PUBACK, so it raises TimeoutError
        # (or MqttError) instead of silently losing a command on a dead connection.
        await asyncio.wait_for(self._publish(topic, message, qos), timeout=_PUBLISH_TIMEOUT)

    async def _publish(self, topic: str, message: str, qos: int) -> None:
        await self._connected_event.wait()
        assert self._client is not None
        await self._client.publish(topic, payload=message.encode("utf-8"), qos=qos)

    async def run(self) -> None:
        backoff = _INITIAL_BACKOFF
        while not self._closing.is_set():
            try:
                async with Client(self.host, self.port) as client:
                    self._client = client
                    self._connected = True
                    self._connected_event.set()
                    backoff = _INITIAL_BACKOFF
                    await client.subscribe("#")
                    async for message in client.messages:
                        if self._closing.is_set():
                            return
                        self._last_message_at = time.monotonic()
                        try:
                            await self._process_message(message)
                        except Exception:
                            log.exception("Error processing message on %s.", message.topic.value)
                        # _process_message has no await -- yield here so a queued
                        # backlog can't starve every other task on this loop.
                        await asyncio.sleep(0)
            except MqttError as e:
                self._connected = False
                self.plc_online = None
                self._field_times.clear()
                self._connected_event.clear()
                if self._closing.is_set():
                    return
                log.warning(
                    "MQTT connection to %s:%d lost (%s), reconnecting in %.1fs.",
                    self.host,
                    self.port,
                    e,
                    backoff,
                )
                try:
                    await asyncio.wait_for(self._closing.wait(), timeout=backoff)
                    return
                except TimeoutError:
                    pass
                backoff = min(backoff * 2, _MAX_BACKOFF)
            finally:
                self._connected = False
                self.plc_online = None
                self._field_times.clear()
                self._connected_event.clear()

    async def _process_message(self, msg: Message) -> None:
        # PLC presence (MQTT last-will): plain "online"/"offline", not Influx line protocol
        if msg.topic.value.endswith("/Telemetry/status"):
            if isinstance(msg.payload, bytes):
                text = msg.payload.decode("utf-8", errors="replace").strip()
                if text in ("online", "offline"):
                    self.plc_online = text == "online"
                else:
                    log.warning("Unexpected PLC status on %s: %r", msg.topic.value, text)
            return

        # Telemetry handling
        if "Telemetry" in msg.topic.value:
            # we only want bytes...
            if not isinstance(msg.payload, bytes):
                return

            # analyse message
            text = msg.payload.decode("utf-8", errors="replace")
            _, _, field = text.partition(" ")
            parsed = _split_field(field)
            if parsed is None:
                log.warning("Malformed telemetry on %s: %r", msg.topic.value, text)
                return
            key, value = parsed
            s = key.upper().split(".")
            obj = self.telemetry

            # dict with ALL telemetry
            self.data[key] = value
            self._received_fields.add(key.upper())

            # active pointing model: the term names are not known in advance, so they can't go through the walk below
            if key.upper().startswith(_POINTING_MODEL_PREFIX):
                self._process_pointing_model(key, value)
                return

            # find object in telemetry tree
            for token in s[:-1]:
                is_list = False
                if "[" in token:
                    is_list = True
                    idx = int(token.split("[")[1].split("]")[0])
                    token = token.split("[")[0]
                if hasattr(obj, token):
                    obj = getattr(obj, token)
                    if is_list:
                        obj = obj[idx]
                else:
                    return

            # does it exist?
            val: bool | int | float | str
            if hasattr(obj, s[-1]):
                typ = get_type_hints(obj)[s[-1]]
                if typ is bool:
                    val = value.lower() == "true"
                elif typ is int:
                    val = int(value.removesuffix("i"))
                elif typ is float:
                    val = float(value.removesuffix("i"))
                    if self.ra_in_hours and ".".join(s) in _RA_FIELDS:
                        val *= 15.0
                else:
                    val = value.removeprefix('"').removesuffix('"')
                setattr(obj, s[-1], val)
                self._field_times[key.upper()] = time.monotonic()

        if "Log" in msg.topic.value:
            if isinstance(msg.payload, bytes):
                parsed = parse_log_line(msg.payload.decode("utf-8", errors="replace"))
                if parsed is None:
                    log.debug("Malformed log line on %s: %r", msg.topic.value, msg.payload)
                else:
                    level, message, host = parsed
                    self._emit_log(LogLine(topic=msg.topic.value, level=level, message=message, host=host))
            await self._process_log(msg)
            pass
            # payload = str(msg.payload)[2:-2].split(' message="')
            # log_message = payload[1]
            # log_level = payload[0].split("level=")[1]
            # self.logMessageReceived.emit(log_level, log_message)

    def _process_pointing_model(self, key: str, value: str) -> None:
        """Store a ``POINTING.MODEL.*`` field: TYPE/ID/SOURCE as strings, every other name as a term in degrees."""
        model = self.telemetry.POINTING.MODEL
        name = key[len(_POINTING_MODEL_PREFIX) :]
        upper = name.upper()
        if upper in _POINTING_MODEL_INFO_FIELDS:
            text = value.removeprefix('"').removesuffix('"')
            if upper == "TYPE" and model.TYPE is not None and text != model.TYPE:
                # another model type has other terms: don't keep the old ones around
                model.TERMS.clear()
            setattr(model, upper, text)
        elif name:
            # original case, so that the keys are exactly the pm_ names
            model.TERMS[name] = float(value.removesuffix("i"))

    async def _process_log(self, msg: Message) -> None: ...
