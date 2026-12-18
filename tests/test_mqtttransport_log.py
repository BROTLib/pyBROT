import asyncio

import pytest
from aiomqtt import Message

from pybrotlib.transport import LogLine, MQTTTransport
from pybrotlib.transport.mqtttransport import parse_log_line


def _msg(payload: str | bytes, topic: str = "brot/Log") -> Message:
    data = payload if isinstance(payload, bytes) else payload.encode()
    return Message(topic=topic, payload=data, qos=0, retain=False, mid=0, properties=None)


def _transport() -> MQTTTransport:
    return MQTTTransport(host="localhost", port=1883)


def test_parse_warning() -> None:
    line = 'log,host=MONETN,level=WARNING message="MQTT pm_apply refused: telescope busy"'
    assert parse_log_line(line) == ("WARNING", "MQTT pm_apply refused: telescope busy", "MONETN")


def test_parse_info_with_quotes_in_message() -> None:
    line = 'log,host=MONETN,level=INFO message="pointing model changed, id \\"a\\" -> \\"b\\", source mqtt"'
    assert parse_log_line(line) == ("INFO", 'pointing model changed, id "a" -> "b", source mqtt', "MONETN")


def test_parse_backslash_in_message() -> None:
    assert parse_log_line('log,host=h,level=INFO message="a\\\\b"') == ("INFO", "a\\b", "h")


def test_parse_escaped_space_comma_equals_in_host() -> None:
    line = 'log,host=my\\ host\\,x\\=y,level=ERROR message="x y"'
    assert parse_log_line(line) == ("ERROR", "x y", "my host,x=y")


def test_parse_without_host() -> None:
    assert parse_log_line('log,level=INFO message="x"') == ("INFO", "x", None)


def test_parse_trailing_timestamp_ignored() -> None:
    assert parse_log_line('log,host=h,level=INFO message="a b" 1791449700123456700') == ("INFO", "a b", "h")


def test_parse_message_ends_at_closing_quote() -> None:
    # the unescaped space after the closing quote belongs to a timestamp, not to the message
    parsed = parse_log_line('log,host=h,level=INFO message="a" 12')
    assert parsed is not None
    assert parsed[1] == "a"


def test_parse_truncated_message() -> None:
    assert parse_log_line('log,host=h,level=WARNING message="MQTT pm_apply refu') == (
        "WARNING",
        "MQTT pm_apply refu",
        "h",
    )


def test_parse_truncated_after_backslash() -> None:
    assert parse_log_line('log,host=h,level=INFO message="a\\') == ("INFO", "a\\", "h")


@pytest.mark.parametrize(
    "line",
    [
        "",
        "log",
        'log,host=h message="no level"',
        "log,host=h,level=INFO",
        "log,host=h,level=INFO other=1",
        "0 POINTING.SLEWTIME=1.0",
    ],
)
def test_parse_malformed(line: str) -> None:
    assert parse_log_line(line) is None


async def test_listener_gets_line() -> None:
    transport = _transport()
    lines: list[LogLine] = []
    transport.add_log_listener(lines.append)
    await transport._process_message(_msg('log,host=h,level=WARNING message="x"'))
    assert lines == [LogLine(topic="brot/Log", level="WARNING", message="x", host="h")]


async def test_malformed_line_is_not_emitted() -> None:
    transport = _transport()
    lines: list[LogLine] = []
    transport.add_log_listener(lines.append)
    await transport._process_message(_msg("garbage"))
    assert lines == []


async def test_non_utf8_payload() -> None:
    transport = _transport()
    lines: list[LogLine] = []
    transport.add_log_listener(lines.append)
    await transport._process_message(_msg(b'log,host=h,level=INFO message="a\xffb"'))
    assert len(lines) == 1
    assert lines[0].message.startswith("a") and lines[0].message.endswith("b")


async def test_listener_exception_does_not_stop_others() -> None:
    transport = _transport()
    lines: list[LogLine] = []

    def bad(line: LogLine) -> None:
        raise RuntimeError("boom")

    transport.add_log_listener(bad)
    transport.add_log_listener(lines.append)
    await transport._process_message(_msg('log,host=h,level=INFO message="x"'))
    assert len(lines) == 1


async def test_remove_listener() -> None:
    transport = _transport()
    lines: list[LogLine] = []
    transport.add_log_listener(lines.append)
    transport.remove_log_listener(lines.append)
    transport.remove_log_listener(lines.append)  # removing twice is fine
    await transport._process_message(_msg('log,host=h,level=INFO message="x"'))
    assert lines == []


async def test_process_log_hook_still_called() -> None:
    seen: list[Message] = []

    class Hooked(MQTTTransport):
        async def _process_log(self, msg: Message) -> None:
            seen.append(msg)

    transport = Hooked(host="localhost", port=1883)
    await transport._process_message(_msg("garbage"))
    assert len(seen) == 1


async def test_watch_log_filters_topic_and_unregisters() -> None:
    transport = _transport()
    async with transport.watch_log("brot/Log") as queue:
        await transport._process_message(_msg('log,host=h,level=INFO message="mine"', "brot/Log"))
        await transport._process_message(_msg('log,host=h,level=INFO message="other"', "other/Log"))
        assert queue.qsize() == 1
        assert (await asyncio.wait_for(queue.get(), 1)).message == "mine"
    assert transport._log_listeners == []
    await transport._process_message(_msg('log,host=h,level=INFO message="late"', "brot/Log"))
    assert queue.empty()


async def test_watch_log_unregisters_on_error() -> None:
    transport = _transport()
    with pytest.raises(RuntimeError):
        async with transport.watch_log("brot/Log"):
            raise RuntimeError
    assert transport._log_listeners == []


async def test_telemetry_topic_is_not_a_log() -> None:
    transport = _transport()
    lines: list[LogLine] = []
    transport.add_log_listener(lines.append)
    await transport._process_message(_msg("0 TELESCOPE.READY_STATE=1.0", "brot/Telescope/Telemetry"))
    assert lines == []
