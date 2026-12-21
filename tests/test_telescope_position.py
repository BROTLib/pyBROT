from aiomqtt import Message

from pybrotlib.brot import BROT
from pybrotlib.transport import MQTTTransport


def _msg(payload: str) -> Message:
    return Message(
        topic="brot/Telescope/Telemetry", payload=payload.encode(), qos=0, retain=False, mid=0, properties=None
    )


async def _brot(*lines: str) -> BROT:
    transport = MQTTTransport(host="localhost", port=1883, ra_in_hours=True)
    for line in lines:
        await transport._process_message(_msg(line))
    return BROT(transport, "brot")


async def test_position_from_icrs() -> None:
    brot = await _brot("0 POSITION.EQUATORIAL.RA_ICRS=1.5", "0 POSITION.EQUATORIAL.DEC_ICRS=-20.0")
    assert brot.telescope.right_ascension == 22.5
    assert brot.telescope.declination == -20.0


async def test_position_falls_back_to_j2000() -> None:
    # e.g. MONETN only publishes *_J2000 (RA in hours here, converted to degrees)
    brot = await _brot("0 POSITION.EQUATORIAL.RA_J2000=2.5", "0 POSITION.EQUATORIAL.DEC_J2000=30.0")
    assert brot.telescope.right_ascension == 37.5
    assert brot.telescope.declination == 30.0


async def test_position_prefers_icrs_when_both_published() -> None:
    brot = await _brot("0 POSITION.EQUATORIAL.RA_J2000=2.5", "0 POSITION.EQUATORIAL.RA_ICRS=1.5")
    assert brot.telescope.right_ascension == 22.5


async def test_derotator_offset_from_telemetry() -> None:
    brot = await _brot("0 POSITION.INSTRUMENTAL.DEROT.OFFSET=40.0")
    assert brot.telescope.offset_derot == 40.0


async def test_derotator_angle_from_telemetry() -> None:
    brot = await _brot("0 POSITION.INSTRUMENTAL.DEROT.CURRPOS=91.6", "0 POSITION.INSTRUMENTAL.DEROT.OFFSET=40.0")
    assert brot.telescope.derot_angle == 91.6
    assert brot.telescope.offset_derot == 40.0


async def test_derotator_feedback_from_telemetry() -> None:
    brot = await _brot(
        "0 POSITION.INSTRUMENTAL.DEROT.OFFSET=40.0",
        "0 POSITION.INSTRUMENTAL.DEROT.OFFSET_APPLIED=12.5",
        "0 POSITION.INSTRUMENTAL.DEROT.TARGETDISTANCE=27.5",
    )
    assert brot.telescope.has_derot_feedback
    assert brot.telescope.offset_derot_applied == 12.5
    assert brot.telescope.derot_target_distance == 27.5


async def test_no_derotator_feedback_from_older_plc() -> None:
    # MONETcommon < 0.41.0 publishes only OFFSET and CURRPOS
    brot = await _brot("0 POSITION.INSTRUMENTAL.DEROT.OFFSET=40.0", "0 POSITION.INSTRUMENTAL.DEROT.CURRPOS=91.6")
    assert not brot.telescope.has_derot_feedback
    assert brot.telescope.derot_target_distance == 0.0


async def test_has_field_is_case_insensitive() -> None:
    brot = await _brot("0 position.instrumental.derot.targetdistance=1.0")
    assert brot.transport.has_field("POSITION.INSTRUMENTAL.DEROT.TARGETDISTANCE")
    assert brot.telescope.has_derot_feedback
