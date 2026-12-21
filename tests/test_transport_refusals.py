import dataclasses
import time

import pytest

from pybrotlib import CommandRefused
from pybrotlib.transport import LogLine, Transport
from pybrotlib.transport.transport import REFUSAL_REPEAT


def _line(message: str, level: str = "WARNING") -> LogLine:
    return LogLine(topic="MONETN/Log", level=level, message=message, host="MONETN")


def test_local_refusal_recorded() -> None:
    t = Transport()
    t._emit_log(_line("MQTT power refused: cabinet switch on Local"))
    refusal = t.last_refusal("power")
    assert refusal is not None
    assert refusal.verb == "power"
    assert refusal.reason == "cabinet switch on Local"
    assert refusal.local


def test_other_refusal_not_local() -> None:
    t = Transport()
    t._emit_log(_line("MQTT focus rejected: telescope not online: READY_STATE 0"))
    refusal = t.last_refusal("focus")
    assert refusal is not None
    assert refusal.reason == "telescope not online: READY_STATE 0"
    assert not refusal.local


def test_repeat_suffix_still_local() -> None:
    t = Transport()
    t._emit_log(_line("MQTT park refused: cabinet switch on Local (3 repeats not shown)"))
    refusal = t.last_refusal("park")
    assert refusal is not None and refusal.local


@pytest.mark.parametrize(
    "message,level",
    [
        ("MQTT power refused: cabinet switch on Local", "INFO"),
        ("MQTT command: fields must be separated by commas, ignored", "WARNING"),
        ("pointing model changed", "WARNING"),
    ],
)
def test_not_a_refusal(message: str, level: str) -> None:
    t = Transport()
    t._emit_log(_line(message, level))
    assert t._refusals == {}


def test_other_verb_not_reported() -> None:
    t = Transport()
    t._emit_log(_line("MQTT dome_open refused: cabinet switch on Local"))
    assert t.last_refusal("power") is None
    assert t.last_refusal(["power", "dome_open"]) is not None


def test_since_ignores_old_refusal() -> None:
    t = Transport()
    t._emit_log(_line("MQTT power refused: cabinet switch on Local"))
    at = t._refusals["power"].at
    # within the repeat window before the command: counts, the PLC would not log the repeat
    assert t.last_refusal("power", since=at + REFUSAL_REPEAT - 0.1) is not None
    # older than that: ignored
    assert t.last_refusal("power", since=at + REFUSAL_REPEAT + 0.1) is None


def test_most_recent_of_several_verbs() -> None:
    t = Transport()
    t._emit_log(_line("MQTT track refused: cabinet switch on Local"))
    t._refusals["track"] = dataclasses.replace(t._refusals["track"], at=1.0)
    t._emit_log(_line("MQTT slew refused: azimuth/elevation incomplete"))
    refusal = t.last_refusal(["track", "slew"])
    assert refusal is not None and refusal.verb == "slew"


def test_raise_if_refused() -> None:
    t = Transport()
    since = time.monotonic()
    t.raise_if_refused("power", since)  # nothing yet
    t._emit_log(_line("MQTT power refused: cabinet switch on Local"))
    with pytest.raises(CommandRefused) as info:
        t.raise_if_refused("power", since)
    assert info.value.local
    assert info.value.verb == "power"
    assert str(info.value) == "MQTT power refused: cabinet switch on Local"


def test_listeners_still_called() -> None:
    t = Transport()
    seen: list[LogLine] = []
    t.add_log_listener(seen.append)
    t._emit_log(_line("MQTT power refused: cabinet switch on Local"))
    assert len(seen) == 1
