import asyncio
import math
from collections.abc import Callable

import pytest

from pybrotlib import PointingModelError, PointingModelRefused, PointingModelUnconfirmed
from pybrotlib.components import BROTTelescope
from pybrotlib.components.telescope import _format_value
from pybrotlib.transport import LogLine, Transport

LOG = "brot/Log"
SET = "brot/Telescope/SET"
TERMS = {
    "AOFF": 0.25,
    "BNP": -0.1,
    "AN_A": 0.01,
    "AE_A": 0.02,
    "NPAE": 0.03,
    "EOFF": 0.5,
    "AN_E": 0.0,
    "AE_E": 1.5,
    "TF": 2.0,
}


class _FakeTransport(Transport):
    def __init__(self, multi_field_commands: bool = True) -> None:
        super().__init__(multi_field_commands=multi_field_commands)
        self.published: list[tuple[str, str]] = []
        # called after each publish, can feed log lines or telemetry like the PLC would
        self.on_publish: Callable[[str], None] = lambda message: None

    async def publish(self, topic: str, message: str, qos: int = 1) -> None:
        self.published.append((topic, message))
        self.on_publish(message)


def log(transport: Transport, level: str, message: str, topic: str = LOG) -> None:
    transport._emit_log(LogLine(topic=topic, level=level, message=message, host="h"))


def answer_with(transport: _FakeTransport, level: str, message: str, when: str = "pm_apply=1") -> None:
    def hook(sent: str) -> None:
        if when in sent:
            log(transport, level, message)

    transport.on_publish = hook


def changed(model_id: str, source: str = "mqtt") -> str:
    return f'pointing model changed, id "old" -> "{model_id}", source {source}'


def fields_of(transport: _FakeTransport) -> list[str]:
    return [f for _, m in transport.published for f in m.removeprefix("command ").split(",")]


async def test_sends_terms_id_apply_last_in_two_messages() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("fit1"))
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")
    assert len(transport.published) == 2
    assert all(t == SET and m.startswith("command ") for t, m in transport.published)
    assert fields_of(transport) == [
        *(f"pm_{n}={_format_value(v)}" for n, v in TERMS.items()),
        "pm_id=fit1",
        "pm_apply=1",
    ]


async def test_at_most_8_fields_and_240_chars_per_message() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("fit1"))
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")
    for _, message in transport.published:
        assert len(message.removeprefix("command ").split(",")) <= 8
        assert len(message) <= 240


@pytest.mark.parametrize("name_len", [4, 12, 15])
async def test_payload_limit_with_long_names_and_values(name_len: int) -> None:
    terms = {("T" * (name_len - 2)) + f"{i:02d}": -9.1234567891 for i in range(30)}
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("x"))
    await BROTTelescope(transport, "brot").set_pointing_model(terms, "x")
    assert all(len(m) <= 240 for _, m in transport.published)
    assert len(fields_of(transport)) == 32


def test_pack_boundaries() -> None:
    pack = BROTTelescope._pack_pointing_fields
    # a message of exactly 240 characters stays together, one more character starts a new message
    exact: list[str] = ["a" * 232]  # "command " (8) + 232 = 240
    assert pack(exact, True) == ["command " + "a" * 232]
    assert pack(["a" * 100, "b" * 131], True) == ["command " + "a" * 100 + "," + "b" * 131]  # 8+100+1+131 = 240
    assert pack(["a" * 100, "b" * 132], True) == ["command " + "a" * 100, "command " + "b" * 132]
    # field cap
    assert len(pack([f"f{i}" for i in range(8)], True)) == 1
    assert len(pack([f"f{i}" for i in range(9)], True)) == 2


async def test_one_field_per_message_without_multi_field_commands() -> None:
    transport = _FakeTransport(multi_field_commands=False)
    answer_with(transport, "INFO", changed("fit1"))
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")
    assert len(transport.published) == 11
    assert transport.published[-1] == (SET, "command pm_apply=1")
    assert transport.published[-2] == (SET, "command pm_id=fit1")
    assert all("," not in m for _, m in transport.published)


async def test_value_format() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("x"))
    terms = {"A": 1.0, "B": -0.0, "C": 1e-05, "D": 0.1234567891234, "E": 10, "F": -10.0}
    await BROTTelescope(transport, "brot").set_pointing_model(terms, "x")
    assert fields_of(transport)[:6] == [
        "pm_A=1",
        "pm_B=0",
        "pm_C=0.00001",
        "pm_D=0.1234567891",
        "pm_E=10",
        "pm_F=-10",
    ]


@pytest.mark.parametrize(
    "terms",
    [
        {},
        {"A": math.nan},
        {"A": math.inf},
        {"A": -math.inf},
        {"A": 10.1},
        {"A": -10.1},
        {"A": True},
        {"A": "1.0"},
        {"A": None},
        {"1A": 1.0},
        {"": 1.0},
        {"A B": 1.0},
        {"A,B": 1.0},
        {"A=B": 1.0},
        {"A" * 16: 1.0},
        {"ID": 1.0},
        {"type": 1.0},
        {"Source": 1.0},
        {"terms": 1.0},
        {"apply": 1.0},
        {"RESET": 1.0},
        {"AOFF": 1.0, "aoff": 2.0},
    ],
)
async def test_invalid_terms_send_nothing(terms: dict) -> None:
    transport = _FakeTransport()
    with pytest.raises(ValueError):
        await BROTTelescope(transport, "brot").set_pointing_model(terms, "fit1")
    assert transport.published == []


@pytest.mark.parametrize("model_id", ["", "a b", "a,b", 'a"b', "a=b", "a\\b", "x" * 32, "ä", "a\nb"])
async def test_invalid_id_sends_nothing(model_id: str) -> None:
    transport = _FakeTransport()
    with pytest.raises(ValueError):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, model_id)
    assert transport.published == []


@pytest.mark.parametrize("model_id", ["x", "x" * 31, "2026-12-18", "fit_1.2:3+4"])
async def test_valid_ids(model_id: str) -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed(model_id))
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, model_id)
    assert f"pm_id={model_id}" in fields_of(transport)


async def test_terms_must_match_active_model() -> None:
    transport = _FakeTransport()
    transport.telemetry.POINTING.MODEL.TERMS = dict(TERMS)
    answer_with(transport, "INFO", changed("fit1"))
    telescope = BROTTelescope(transport, "brot")
    partial = {k: v for k, v in TERMS.items() if k != "TF"}
    with pytest.raises(ValueError):
        await telescope.set_pointing_model(partial, "fit1")
    with pytest.raises(ValueError):
        await telescope.set_pointing_model({**TERMS, "EXTRA": 1.0}, "fit1")
    with pytest.raises(ValueError):
        await telescope.set_pointing_model({**partial, "tf": 1.0}, "fit1")
    assert transport.published == []
    await telescope.set_pointing_model(TERMS, "fit1")


async def test_refusal_raises_with_line() -> None:
    transport = _FakeTransport()
    answer_with(transport, "WARNING", "MQTT pm_apply refused: telescope busy")
    with pytest.raises(PointingModelRefused) as exc:
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")
    assert exc.value.message == "MQTT pm_apply refused: telescope busy"
    assert isinstance(exc.value, PointingModelError)


@pytest.mark.parametrize(
    "message",
    [
        "MQTT pm_apply refused: cabinet switch on Local",
        "MQTT pm_AOFF rejected: not a number or out of range: pm_AOFF=11",
        "MQTT pointing field refused: the message fills the buffer and may be cut",
        "MQTT pointing set dropped: no pm_apply in time",
        "MQTT command: fields must be separated by commas, ignored: a b",
        "MQTT more than 8 fields in one message, the rest is ignored",
        "MQTT pm_apply refused: not understood or no such device",
    ],
)
async def test_refusal_lines(message: str) -> None:
    transport = _FakeTransport()
    answer_with(transport, "WARNING", message)
    with pytest.raises(PointingModelRefused):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")


async def test_refusal_while_still_sending_is_found() -> None:
    transport = _FakeTransport(multi_field_commands=False)
    answer_with(transport, "WARNING", "MQTT pm_AOFF rejected: not a number or out of range: x", when="pm_AOFF")
    with pytest.raises(PointingModelRefused):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")


async def test_unrelated_lines_are_ignored() -> None:
    transport = _FakeTransport()

    def hook(sent: str) -> None:
        if "pm_apply" in sent:
            log(transport, "WARNING", "something else entirely")
            log(transport, "INFO", "MQTT pm_apply refused: telescope busy")  # not a WARNING
            log(transport, "WARNING", "MQTT pm_apply refused: telescope busy", topic="other/Log")
            log(transport, "INFO", changed("other-id"))
            log(transport, "INFO", changed("fit1", source="default"))
            log(transport, "INFO", changed("fit1"))

    transport.on_publish = hook
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")


async def test_first_line_decides() -> None:
    transport = _FakeTransport()

    def hook(sent: str) -> None:
        if "pm_apply" in sent:
            log(transport, "INFO", changed("fit1"))
            log(transport, "WARNING", "MQTT pm_apply refused: no terms collected")  # QoS 1 duplicate

    transport.on_publish = hook
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")


async def test_timeout_without_answer() -> None:
    transport = _FakeTransport()
    with pytest.raises(PointingModelUnconfirmed):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1", timeout=0.2)
    assert len(transport.published) == 2


async def test_no_refusal_is_not_success() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", "some other info line")
    with pytest.raises(PointingModelUnconfirmed):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1", timeout=0.2)


def _publish_model(transport: Transport, model_id: str, source: str, terms: dict[str, float]) -> None:
    model = transport.telemetry.POINTING.MODEL
    model.TYPE, model.ID, model.SOURCE = "ALTAZ9", model_id, source
    model.TERMS = dict(terms)


async def test_telemetry_fallback_confirms() -> None:
    transport = _FakeTransport()

    def hook(sent: str) -> None:
        if "pm_apply" in sent:
            asyncio.get_running_loop().call_later(0.15, _publish_model, transport, "fit1", "mqtt", TERMS)

    transport.on_publish = hook
    await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1", timeout=2.0)


async def test_telemetry_fallback_needs_matching_terms() -> None:
    transport = _FakeTransport()
    _publish_model(transport, "fit1", "mqtt", {**TERMS, "AOFF": 0.0})  # same id, other values: the old set
    with pytest.raises(PointingModelUnconfirmed):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1", timeout=0.3)


async def test_telemetry_fallback_wrong_source_or_id() -> None:
    for model_id, source in [("other", "mqtt"), ("fit1", "stored"), ("fit1", "default")]:
        transport = _FakeTransport()
        _publish_model(transport, model_id, source, TERMS)
        with pytest.raises(PointingModelUnconfirmed):
            await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1", timeout=0.3)


async def test_refusal_beats_telemetry_state() -> None:
    transport = _FakeTransport()
    answer_with(transport, "WARNING", "MQTT pm_apply refused: telescope busy")
    # telemetry shows nothing matching: the refusal decides
    with pytest.raises(PointingModelRefused):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")


async def test_publish_error_propagates_and_unregisters() -> None:
    transport = _FakeTransport()

    def hook(sent: str) -> None:
        raise TimeoutError

    transport.on_publish = hook
    with pytest.raises(TimeoutError):
        await BROTTelescope(transport, "brot").set_pointing_model(TERMS, "fit1")
    assert transport._log_listeners == []


async def test_calls_are_serialised() -> None:
    transport = _FakeTransport()
    order: list[str] = []

    async def slow_publish(topic: str, message: str, qos: int = 1) -> None:
        order.append(message)
        await asyncio.sleep(0.02)
        if "pm_apply" in message:
            log(transport, "INFO", changed(message.split("pm_id=")[1].split(",")[0]))

    transport.publish = slow_publish  # type: ignore[method-assign]
    telescope = BROTTelescope(transport, "brot")
    await asyncio.gather(telescope.set_pointing_model(TERMS, "a"), telescope.set_pointing_model(TERMS, "b"))
    ids = [m for m in order if "pm_id=" in m]
    first_apply = next(i for i, m in enumerate(order) if "pm_apply" in m)
    assert "pm_id=a" in ids[0]
    assert "pm_id=b" not in "".join(order[: first_apply + 1])


async def test_reset_sends_pm_reset_and_waits_for_default() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("", source="default"), when="pm_reset")
    await BROTTelescope(transport, "brot").reset_pointing_model()
    assert transport.published == [(SET, "command pm_reset=1")]


async def test_reset_refused() -> None:
    transport = _FakeTransport()
    answer_with(transport, "WARNING", "MQTT pm_reset refused: cabinet switch on Local", when="pm_reset")
    with pytest.raises(PointingModelRefused):
        await BROTTelescope(transport, "brot").reset_pointing_model()


async def test_reset_ignores_mqtt_source_line_and_times_out() -> None:
    transport = _FakeTransport()
    answer_with(transport, "INFO", changed("fit1", source="mqtt"), when="pm_reset")
    with pytest.raises(PointingModelUnconfirmed):
        await BROTTelescope(transport, "brot").reset_pointing_model(timeout=0.2)


async def test_reset_telemetry_fallback() -> None:
    transport = _FakeTransport()
    transport.telemetry.POINTING.MODEL.SOURCE = "default"
    await BROTTelescope(transport, "brot").reset_pointing_model(timeout=0.5)
