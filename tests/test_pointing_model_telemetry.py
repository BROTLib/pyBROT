from aiomqtt import Message

from pybrotlib.brot import BROT
from pybrotlib.transport.mqtttransport import MQTTTransport


def _msg(payload: str) -> Message:
    return Message(
        topic="brot/Telemetry/telescope", payload=payload.encode(), qos=0, retain=False, mid=0, properties=None
    )


async def _transport(*lines: str) -> MQTTTransport:
    transport = MQTTTransport(host="localhost", port=1883)
    for line in lines:
        await transport._process_message(_msg(line))
    return transport


async def test_nothing_published_is_none_and_empty() -> None:
    transport = await _transport("0 TELESCOPE.READY_STATE=1.0")
    model = transport.telemetry.POINTING.MODEL
    assert model.TYPE is None
    assert model.ID is None
    assert model.SOURCE is None
    assert model.TERMS == {}
    assert BROT(transport, "brot").telescope.pointing_model is None


async def test_info_fields_are_strings() -> None:
    transport = await _transport(
        '0 POINTING.MODEL.TYPE="ALTAZ9"',
        '0 POINTING.MODEL.ID="2026-12-18"',
        '0 POINTING.MODEL.SOURCE="mqtt"',
    )
    model = transport.telemetry.POINTING.MODEL
    assert (model.TYPE, model.ID, model.SOURCE) == ("ALTAZ9", "2026-12-18", "mqtt")
    assert model.TERMS == {}


async def test_empty_id_is_empty_string_not_none() -> None:
    transport = await _transport('0 POINTING.MODEL.ID=""')
    assert transport.telemetry.POINTING.MODEL.ID == ""


async def test_terms_keep_original_case() -> None:
    transport = await _transport(
        "0 POINTING.MODEL.AOFF=0.25",
        "0 POINTING.MODEL.AN_A=-0.001",
        "0 POINTING.MODEL.C_mAl_tau=1e-05",
    )
    assert transport.telemetry.POINTING.MODEL.TERMS == {"AOFF": 0.25, "AN_A": -0.001, "C_mAl_tau": 1e-05}


async def test_terms_with_int_suffix_and_timestamp() -> None:
    transport = await _transport("0 POINTING.MODEL.TF=1i", "0 POINTING.MODEL.NPAE=0.5 1791449700123456700")
    assert transport.telemetry.POINTING.MODEL.TERMS == {"TF": 1.0, "NPAE": 0.5}


async def test_term_value_is_updated() -> None:
    transport = await _transport("0 POINTING.MODEL.AOFF=0.25", "0 POINTING.MODEL.AOFF=0.5")
    assert transport.telemetry.POINTING.MODEL.TERMS == {"AOFF": 0.5}


async def test_raw_keys_in_data() -> None:
    transport = await _transport("0 POINTING.MODEL.C_mAl_tau=1.5", '0 POINTING.MODEL.TYPE="ALTAZ9"')
    assert transport.data["POINTING.MODEL.C_mAl_tau"] == "1.5"
    assert transport.data["POINTING.MODEL.TYPE"] == '"ALTAZ9"'


async def test_type_change_clears_terms() -> None:
    transport = await _transport('0 POINTING.MODEL.TYPE="ALTAZ9"', "0 POINTING.MODEL.AOFF=0.25")
    await transport._process_message(_msg('0 POINTING.MODEL.TYPE="ALTAZ9"'))
    assert transport.telemetry.POINTING.MODEL.TERMS == {"AOFF": 0.25}
    await transport._process_message(_msg('0 POINTING.MODEL.TYPE="EQ"'))
    assert transport.telemetry.POINTING.MODEL.TERMS == {}
    assert transport.telemetry.POINTING.MODEL.TYPE == "EQ"


async def test_first_type_keeps_terms_received_before_it() -> None:
    # the terms may arrive before TYPE (separate lines, QoS 0, no ordering guarantee)
    transport = await _transport("0 POINTING.MODEL.AOFF=0.25", '0 POINTING.MODEL.TYPE="ALTAZ9"')
    assert transport.telemetry.POINTING.MODEL.TERMS == {"AOFF": 0.25}


async def test_malformed_term_does_not_touch_other_fields() -> None:
    transport = await _transport("0 POINTING.MODEL.AOFF=0.25")
    try:
        await transport._process_message(_msg("0 POINTING.MODEL.BNP=abc"))
    except ValueError:
        pass  # run() logs and goes on
    assert transport.telemetry.POINTING.MODEL.TERMS == {"AOFF": 0.25}


async def test_pointing_model_property() -> None:
    transport = await _transport('0 POINTING.MODEL.TYPE="ALTAZ9"', "0 POINTING.MODEL.AOFF=0.25")
    model = BROT(transport, "brot").telescope.pointing_model
    assert model is not None
    assert model.TYPE == "ALTAZ9"
    assert model.TERMS == {"AOFF": 0.25}


async def test_other_pointing_fields_unaffected() -> None:
    transport = await _transport("0 POINTING.SLEWTIME=12.5", "0 POINTING.OFFSETS.AZ=0.1")
    assert transport.telemetry.POINTING.SLEWTIME == 12.5
    assert transport.telemetry.POINTING.OFFSETS.AZ == 0.1
