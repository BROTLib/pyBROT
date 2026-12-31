import pytest
from aiomqtt import Message

from pybrotlib import BROT
from pybrotlib.transport import MQTTTransport, Transport
from pybrotlib.weather import WeatherPublisher
from pybrotlib.weather.source import WeatherReading, WeatherSource


class _FakeTransport(Transport):
    def __init__(self, command_channel: str = "Telescope") -> None:
        super().__init__(command_channel=command_channel)
        self.topics: set[str] = set()

    async def publish(self, topic: str, message: str, qos: int = 1) -> None:
        self.topics.add(topic)


class _Source(WeatherSource):
    async def read(self) -> WeatherReading | None:
        return WeatherReading(temperature=10.0)


@pytest.mark.parametrize(
    ("kwargs", "topic"), [({}, "50cm/Telescope/SET"), ({"command_channel": "Local"}, "50cm/Local/SET")]
)
async def test_every_command_uses_the_channel(kwargs: dict[str, str], topic: str) -> None:
    transport = _FakeTransport(**kwargs)
    brot = BROT(transport, "50cm")
    await brot.telescope.track(10.0, 20.0)
    await brot.telescope.stop()
    await brot.telescope.power_on()
    await brot.telescope.set_offset_ha(0.1)
    await brot.focus.set(20.0)
    await brot.dome.open()
    await brot.roof.open()
    await brot.mirrorcovers.open()
    await WeatherPublisher(transport, "50cm", _Source())._publish_once()
    assert transport.topics == {topic}


async def test_field_age() -> None:
    transport = MQTTTransport("localhost", 1883)
    assert transport.field_age("TELESCOPE.STATUS.LOCAL_MODE") is None
    payload = b"telescope TELESCOPE.STATUS.LOCAL_MODE=1i"
    await transport._process_message(Message("50cm/Telemetry", payload, qos=0, retain=False, mid=0, properties=None))
    age = transport.field_age("telescope.status.local_mode")
    assert age is not None and age < 1.0
