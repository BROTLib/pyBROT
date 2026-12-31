# pyBROTlib

Python interface to BROT telescopes, talking to the telescope's TwinCAT/PLC control system
over MQTT.

## Installation

```bash
uv add pybrotlib
```

## Usage

Connect a transport (currently MQTT) to a named telescope and drive it through the `BROT`
object:

```python
import asyncio

from pybrotlib import BROT
from pybrotlib.transport import MQTTTransport


async def main() -> None:
    transport = MQTTTransport(host="localhost", port=1883)
    brot = BROT(transport, "MyTelescope")

    # the transport needs its own task to receive telemetry/publish commands
    asyncio.create_task(transport.run())
    await asyncio.sleep(2)  # give it a moment to connect and receive first telemetry

    await brot.telescope.track(ra=10.5, dec=41.2)
    print(brot.telescope.status)


asyncio.run(main())
```

`transport.telemetry` holds the live telemetry tree (see `pybrotlib/telemetry.py`), which is
kept up to date by messages received on `<telescope>/.../Telemetry` topics and read by the
component properties below.

## Units

All angles in the telemetry and in the `BROTTelescope` properties are degrees, including right
ascension, and `track()` takes degrees too. Legacy PLCs (before BROTLib#37) publish RA telemetry
in hours; for those, pass `MQTTTransport(..., ra_in_hours=True)` and pybrotlib converts on receipt.
The default (`ra_in_hours=False`) is for PLCs that already publish degrees. The unit cannot be
detected from the message, so set this per telescope, together with the PLC update.

## Pointing model

PLCs with a runtime pointing model (BROTLib 0.38.0 and later) take a new set of terms over MQTT. Read the
active model from `brot.telescope.pointing_model` (`None` while the PLC does not publish one; `TYPE`, `ID`,
`SOURCE` and `TERMS`, term names as in the model, values in degrees).

```python
await brot.telescope.set_pointing_model(
    {"AOFF": 0.1, "BNP": -0.02, "AN_A": 0.0, "AE_A": 0.0, "NPAE": 0.0, "EOFF": 0.2, "AN_E": 0.0, "AE_E": 0.0, "TF": 0.0},
    model_id="2026-12-18",
)
await brot.telescope.reset_pointing_model()  # back to the values built into the PLC
```

- All terms of the model are required, names are case sensitive, values must be finite and at most 10 deg
  (the PLC has tighter limits per term). `model_id` is 1 to 31 characters of `A-Z a-z 0-9 _ . : + -`. Invalid
  input raises `ValueError` before anything is sent.
- The PLC answers only on the log topic (`<telescope>/Log`). The call waits up to `timeout` (5 s) after the last
  message: `PointingModelRefused` (with the PLC's log line in `.message`) if it refused or dropped the set,
  `PointingModelUnconfirmed` if there was no answer. Then the set may or may not be active, check
  `pointing_model`. Confirmation is the INFO line of MONETcommon or, for other PLCs, telemetry showing the new
  set.
- The PLC refuses while the cabinet switch is on Local and while the telescope is tracking or slewing, and
  clears the alt/az offsets after accepting a set.
- Other clients (BROTgui, another pyobs) sending a set to the same PLC at the same time are not locked out, their
  terms would merge with yours on the PLC.
- Log lines are available to your own code too: `transport.add_log_listener(callback)` or
  `async with transport.watch_log(f"{name}/Log") as queue`.

## Components

Each `BROT` instance exposes one component per subsystem, all constructed from the same
transport and telescope name:

- **`telescope`** (`BROTTelescope`) — pointing (`track`, `move`), offsets (`set_offset_ha`,
  `set_offset_dec`, `set_offset_alt`, `set_offset_az`), power/park/stop/reset, and status
  (`status`, `motion_state`, `global_status`).
- **`focus`** (`BROTFocus`) — `position`, `set(focus)`, `powered`, `referenced`.
- **`dome`** (`BROTDome`) — shutter/tracking state, `open`, `close`, `start_tracking`,
  `stop_tracking`, `park`, `reset`.
- **`roof`** (`BROTRoof`) — roll-off roof state, `open`, `close`, `stop`, `reset`.
- **`mirrorcovers`** (`BROTMirrorCovers`) — `status`, `open`, `close`.

Commands go to `{site}/Telescope/SET`. A PLC with a second command topic (BROTLib `sTopicSubLocal`, IAG50cm) accepts
that one also with the cabinet key on Local. A client that has to work in both positions uses it with
`MQTTTransport(..., command_channel="Local")`, which publishes everything to `{site}/Local/SET`.

All commands are fire-and-forget MQTT publishes; callers are expected to poll telemetry
(directly, or via the component's status properties) to observe the result.

## Weather

`pybrotlib.weather` publishes live temperature/humidity/pressure onto a telescope's
command topic (`{site}/Telescope/SET` by default), for sites where a Python process has access to a weather source.
Pick a `WeatherSource` and hand it to a `WeatherPublisher` alongside your transport:

```python
from pybrotlib.weather import PyobsWeatherSource, WeatherPublisher
# or: from pybrotlib.weather import FileWeatherSource

source = PyobsWeatherSource("https://weather.example.org")
weather = WeatherPublisher(transport, "MyTelescope", source, interval=60, max_age=300)

asyncio.create_task(weather.run())
```

`max_age` (seconds) guards against publishing a stale reading: BROTLib has no way to tell a fresh
value from a stale one once it's received, so a source that's alive but returning an old cached
reading is caught here instead. A reading missing one field (e.g. a broken pressure sensor) still
publishes the fields it does have.

## Development

```bash
uv sync --group dev
uv run pytest
```

## Telescope readiness

`brot.telescope.status` maps `TELESCOPE.READY_STATE`: 0 parked, 0.3 parking,
0.7 initializing, 0.8 calibrating, 1 online, and -1 error. Calibration includes
automatic startup positioning; updated PLC controllers publish 1 only once the
whole startup has finished. Normal subsequent movement remains online and has
its own motion state. Older firmware that publishes 1 early still needs updating.
