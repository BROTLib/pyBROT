import asyncio
import math
import re
from collections.abc import Callable, Mapping
from enum import Enum

from ..exceptions import PointingModelRefused, PointingModelUnconfirmed
from ..telemetry import PointingModel
from ..transport import LogLine, Transport
from .base import BROTBase

# pm_* commands (BROTLib 0.38.0): limits of the PLC's message parser
_PM_MAX_FIELDS = 8  # fields per message, the rest is ignored
_PM_MAX_PAYLOAD = 240  # characters per message; the PLC drops a set from 255 on (buffer), this leaves a margin
_PM_MAX_ABS_VALUE = 10.0  # the PLC's number window (deg)
_PM_TERM_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,14}$")  # STRING(15) on the PLC
_PM_RESERVED_NAMES = frozenset({"TYPE", "ID", "SOURCE", "TERMS", "APPLY", "RESET"})  # clash with pm_ verbs/telemetry
_PM_MODEL_ID = re.compile(r"^[A-Za-z0-9_.:+-]{1,31}$")  # STRING(31), no space/comma/quote: the PLC does not unquote
_PM_REFUSAL_PREFIXES = ("MQTT pm_", "MQTT pointing ", "MQTT command: fields", "MQTT more than 8 fields")
_PM_CHANGED = re.compile(r'pointing model changed, id ".*" -> "([^"]*)", source (\w+)$')
_PM_POLL = 0.1  # s, how often the telemetry is checked while waiting for a log line


def _format_value(value: float) -> str:
    """Fixed point without exponent (the PLC's exponent parsing is unverified), 10 decimals, no trailing zeros."""
    text = f"{value:.10f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


class TelescopeStatus(Enum):
    PARKED = "parked"
    ONLINE = "online"
    ERROR = "error"
    INITIALIZING = "initializing"
    CALIBRATING = "calibrating"
    PARKING = "parking"
    UNKNOWN = "unknown"


class MotionState(Enum):
    UNKNOWN = "unknown"
    STOPPED = "stopped"
    SLEWING = "slewing"
    TRACKING = "tracking"


class GlobalTelescopeStatus(Enum):
    NOTELESCOPE = "notelescope"
    OPERATIONAL = "operational"
    PANIC = "panic"
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
    UNKNOWN = "unknown"


class BROTAxis(BROTBase):
    def __init__(self, name: str, transport: Transport, telescope_name: str) -> None:
        super().__init__(transport, telescope_name)
        self._axis_name = name

    @property
    def error_state(self) -> int:
        return int(getattr(self._telemetry.POSITION.INSTRUMENTAL, self._axis_name).ERROR_STATE)


class BROTTelescope(BROTBase):
    def __init__(self, transport: Transport, telescope_name: str) -> None:
        super().__init__(transport, telescope_name)
        self.alt = BROTAxis("ALT", transport, telescope_name)
        self.az = BROTAxis("AZ", transport, telescope_name)
        self.ha = BROTAxis("HA", transport, telescope_name)
        self.dec = BROTAxis("DEC", transport, telescope_name)
        self.focus = BROTAxis("FOCUS", transport, telescope_name)
        self._pointing_model_lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return self._telemetry.TELESCOPE.INFO.NAME

    @property
    def diameter(self) -> float:
        return self._telemetry.TELESCOPE.INFO.DIAMETER

    @property
    def cabinet(self) -> str:
        return self._telemetry.TELESCOPE.INFO.CABINET

    @property
    def manufacturer(self) -> str:
        return self._telemetry.TELESCOPE.INFO.MANUFACTURER

    @property
    def mount_options(self) -> str:
        return self._telemetry.TELESCOPE.CONFIG.MOUNTOPTIONS

    @property
    def mount(self) -> str:
        return self._telemetry.TELESCOPE.CONFIG.MOUNT

    @property
    def right_ascension(self) -> float:
        """Current RA in degrees. Prefers ICRS, falls back to J2000 for PLCs that only publish that."""
        eq = self._telemetry.POSITION.EQUATORIAL
        if (
            "POSITION.EQUATORIAL.RA_ICRS" not in self._transport.data
            and "POSITION.EQUATORIAL.RA_J2000" in self._transport.data
        ):
            return eq.RA_J2000
        return eq.RA_ICRS

    @property
    def declination(self) -> float:
        """Current Dec in degrees. Prefers ICRS, falls back to J2000 for PLCs that only publish that."""
        eq = self._telemetry.POSITION.EQUATORIAL
        if (
            "POSITION.EQUATORIAL.DEC_ICRS" not in self._transport.data
            and "POSITION.EQUATORIAL.DEC_J2000" in self._transport.data
        ):
            return eq.DEC_J2000
        return eq.DEC_ICRS

    async def track(self, ra: float, dec: float) -> None:
        topic = self._transport.command_topic(self._telescope_name)
        if self._transport.multi_field_commands:
            # one message: no buffer on the PLC that can go stale or mix two targets (BROTLib#39)
            await self._transport.publish(topic, f"command rightascension={ra},declination={dec},track=1")
            return
        await self._transport.publish(topic, f"command rightascension={ra}")
        await self._transport.publish(topic, f"command declination={dec}")
        await self._transport.publish(topic, "command track=1")

    async def move(self, alt: float, az: float) -> None:
        topic = self._transport.command_topic(self._telescope_name)
        if self._transport.multi_field_commands:
            await self._transport.publish(topic, f"command elevation={alt},azimuth={az},slew=1")
            return
        await self._transport.publish(topic, f"command elevation={alt}")
        await self._transport.publish(topic, f"command azimuth={az}")
        await self._transport.publish(topic, "command slew=1")

    @property
    def offset_ha(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.HA.OFFSET * 3600.0

    async def set_offset_ha(self, offset: float) -> None:
        await self._transport.publish(
            self._transport.command_topic(self._telescope_name),
            f"command hourangleoffset={offset/3600.}",
        )

    @property
    def offset_dec(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.DEC.OFFSET * 3600.0

    async def set_offset_dec(self, offset: float) -> None:
        await self._transport.publish(
            self._transport.command_topic(self._telescope_name),
            f"command declinationoffset={offset/3600.}",
        )

    @property
    def offset_alt(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.ALT.OFFSET * 3600.0

    async def set_offset_alt(self, offset: float) -> None:
        await self._transport.publish(
            self._transport.command_topic(self._telescope_name),
            f"command elevationoffset={offset/3600.}",
        )

    @property
    def offset_az(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.AZ.OFFSET * 3600.0

    async def set_offset_az(self, offset: float) -> None:
        await self._transport.publish(
            self._transport.command_topic(self._telescope_name),
            f"command azimuthoffset={offset/3600.}",
        )

    @property
    def derot_angle(self) -> float:
        """Absolute derotator angle in degrees, including the tracking angle and the offset."""
        return self._telemetry.POSITION.INSTRUMENTAL.DEROT.CURRPOS

    @property
    def offset_derot(self) -> float:
        """Derotator offset on top of the tracking angle in degrees (not arcseconds like the other offsets)."""
        return self._telemetry.POSITION.INSTRUMENTAL.DEROT.OFFSET

    @property
    def offset_derot_applied(self) -> float:
        """Part of the derotator offset already applied to the setpoint in degrees. Differs from offset_derot while
        the PLC ramps a new offset during a track. Needs MONETcommon >= 0.41.0, see has_derot_feedback."""
        return self._telemetry.POSITION.INSTRUMENTAL.DEROT.OFFSET_APPLIED

    @property
    def derot_target_distance(self) -> float:
        """Distance of the derotator from where it ends up, including the rest of an offset ramp, in degrees. Needs
        MONETcommon >= 0.41.0, see has_derot_feedback."""
        return self._telemetry.POSITION.INSTRUMENTAL.DEROT.TARGETDISTANCE

    @property
    def has_derot_feedback(self) -> bool:
        """Whether the PLC publishes the applied derotator offset and target distance (MONETcommon >= 0.41.0)."""
        return self._transport.has_field("POSITION.INSTRUMENTAL.DEROT.TARGETDISTANCE")

    async def set_offset_derot(self, offset: float) -> None:
        """Set the derotator offset on top of the tracking angle.

        Args:
            offset: Offset in degrees, the PLC accepts +-360.
        """
        await self._transport.publish(
            self._transport.command_topic(self._telescope_name),
            f"command derotatoroffset={offset}",
        )

    @property
    def status(self) -> TelescopeStatus:
        match self._telemetry.TELESCOPE.READY_STATE:
            case 0.0:
                return TelescopeStatus.PARKED
            case 0.3:
                return TelescopeStatus.PARKING
            case 0.7:
                return TelescopeStatus.INITIALIZING
            case 0.8:
                return TelescopeStatus.CALIBRATING
            case 1.0:
                return TelescopeStatus.ONLINE
            case -1.0:
                return TelescopeStatus.ERROR
            case _:
                return TelescopeStatus.UNKNOWN

    @property
    def motion_state(self) -> MotionState:
        match self._telemetry.TELESCOPE.MOTION_STATE:
            case 0.0:
                return MotionState.STOPPED
            case 1.0:
                return MotionState.SLEWING
            case 8.0:
                return MotionState.TRACKING
            case _:
                return MotionState.UNKNOWN

    @property
    def global_status(self) -> GlobalTelescopeStatus:
        match self._telemetry.TELESCOPE.STATUS.GLOBAL:
            case -1.0:
                return GlobalTelescopeStatus.NOTELESCOPE
            case 0.0:
                return GlobalTelescopeStatus.OPERATIONAL
            case 1.0:
                return GlobalTelescopeStatus.PANIC
            case 2.0:
                return GlobalTelescopeStatus.ERROR
            case 4.0:
                return GlobalTelescopeStatus.WARNING
            case 8.0:
                return GlobalTelescopeStatus.INFO
            case _:
                return GlobalTelescopeStatus.UNKNOWN

    @property
    def pointing_model(self) -> PointingModel | None:
        """Active pointing model, or None while the PLC does not publish one."""
        model = self._telemetry.POINTING.MODEL
        return model if model.TYPE is not None else None

    async def set_pointing_model(self, terms: Mapping[str, float], model_id: str, timeout: float = 5.0) -> None:
        """Send a complete pointing model term set to the PLC and wait for its answer.

        Args:
            terms: Term name (case sensitive, as the model defines it) to value in degrees. All terms of the model
                are required, the PLC refuses a partial set.
            model_id: Free text identifying the set (e.g. the fit date), 1 to 31 characters of A-Z a-z 0-9 _ . : + -.
            timeout: Seconds to wait after the last message for the PLC's answer.

        Raises:
            ValueError: Invalid input, nothing was sent.
            PointingModelRefused: The PLC refused or dropped the set.
            PointingModelUnconfirmed: No answer in time. The set may or may not be active, check ``pointing_model``.
        """
        values = self._validate_pointing_terms(terms, model_id)
        fields = [f"pm_{name}={_format_value(value)}" for name, value in values.items()]
        fields += [f"pm_id={model_id}", "pm_apply=1"]

        def confirmed(line: LogLine) -> bool:
            match = _PM_CHANGED.search(line.message)
            return match is not None and match.group(1) == model_id and match.group(2) == "mqtt"

        def active() -> bool:
            # fallback for PLCs without the INFO line; the terms are compared too, so a set that was active
            # before (same id) does not count as the answer to a new one
            model = self._telemetry.POINTING.MODEL
            return (
                model.SOURCE == "mqtt"
                and model.ID == model_id
                and set(model.TERMS) == set(values)
                and all(math.isclose(model.TERMS[n], v, rel_tol=1e-6, abs_tol=1e-6) for n, v in values.items())
            )

        await self._send_pointing_command(fields, timeout, confirmed, active)

    async def reset_pointing_model(self, timeout: float = 5.0) -> None:
        """Go back to the pointing model built into the PLC. Same answer handling and errors as
        ``set_pointing_model``."""

        def confirmed(line: LogLine) -> bool:
            match = _PM_CHANGED.search(line.message)
            return match is not None and match.group(2) == "default"

        def active() -> bool:
            return self._telemetry.POINTING.MODEL.SOURCE == "default"

        await self._send_pointing_command(["pm_reset=1"], timeout, confirmed, active)

    def _validate_pointing_terms(self, terms: Mapping[str, float], model_id: str) -> dict[str, float]:
        if not terms:
            raise ValueError("No pointing model terms given.")
        if not _PM_MODEL_ID.match(model_id):
            raise ValueError(f"Invalid model id {model_id!r}: 1 to 31 characters of A-Z a-z 0-9 _ . : + - expected.")
        values: dict[str, float] = {}
        for name, value in terms.items():
            if not _PM_TERM_NAME.match(name) or name.upper() in _PM_RESERVED_NAMES:
                raise ValueError(f"Invalid pointing model term name {name!r}.")
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise ValueError(f"Pointing model term {name} is not a number: {value!r}.")
            if not math.isfinite(value) or abs(value) > _PM_MAX_ABS_VALUE:
                raise ValueError(f"Pointing model term {name} out of range (finite, at most 10 deg): {value!r}.")
            values[name] = float(value)
        if len({name.upper() for name in values}) != len(values):
            raise ValueError("Pointing model term names differ only in case.")
        known = self._telemetry.POINTING.MODEL.TERMS
        if known and set(known) != set(values):
            raise ValueError(
                f"Terms {sorted(values)} do not match the active model's terms {sorted(known)}: "
                "the PLC needs all terms and refuses unknown ones."
            )
        return values

    @staticmethod
    def _pack_pointing_fields(fields: list[str], multi_field: bool) -> list[str]:
        """Pack the fields into as few ``command`` messages as the PLC's limits allow."""
        if not multi_field:
            return [f"command {field}" for field in fields]
        messages: list[str] = []
        current: list[str] = []
        for field in fields:
            candidate = "command " + ",".join([*current, field])
            if current and (len(current) >= _PM_MAX_FIELDS or len(candidate) > _PM_MAX_PAYLOAD):
                messages.append("command " + ",".join(current))
                current = []
            current.append(field)
        messages.append("command " + ",".join(current))
        return messages

    async def _send_pointing_command(
        self,
        fields: list[str],
        timeout: float,
        confirmed: Callable[[LogLine], bool],
        active: Callable[[], bool],
    ) -> None:
        messages = self._pack_pointing_fields(fields, self._transport.multi_field_commands)
        topic = self._transport.command_topic(self._telescope_name)
        async with self._pointing_model_lock:
            # open the watcher first: refusals of the data fields arrive while the messages are still going out
            async with self._transport.watch_log(f"{self._telescope_name}/Log") as queue:
                for message in messages:
                    await self._transport.publish(topic, message)
                await self._wait_for_pointing_answer(queue, timeout, confirmed, active)

    @staticmethod
    async def _wait_for_pointing_answer(
        queue: "asyncio.Queue[LogLine]",
        timeout: float,
        confirmed: Callable[[LogLine], bool],
        active: Callable[[], bool],
    ) -> None:
        """The first relevant line decides, later ones (e.g. "no terms collected" after a QoS 1 duplicate) don't."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                line = queue.get_nowait()
            except asyncio.QueueEmpty:
                if active():
                    return
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise PointingModelUnconfirmed(
                        f"No answer from the PLC within {timeout} s, the pointing model may or may not be active."
                    ) from None
                try:
                    line = await asyncio.wait_for(queue.get(), min(_PM_POLL, remaining))
                except TimeoutError:
                    continue
            if line.level.upper() in ("WARNING", "ERROR") and line.message.startswith(_PM_REFUSAL_PREFIXES):
                raise PointingModelRefused(line.message)
            if confirmed(line):
                return

    @property
    def initpark(self) -> float:
        return self._telemetry.TELESCOPE.READY_STATE * 100.0

    async def power_on(self) -> None:
        await self._transport.publish(self._transport.command_topic(self._telescope_name), "command power=1")

    async def power_on_closed(self) -> None:
        await self._transport.publish(self._transport.command_topic(self._telescope_name), "command power=2")

    async def stop(self) -> None:
        await self._transport.publish(self._transport.command_topic(self._telescope_name), "command stop=true")

    async def park(self) -> None:
        # a number, not true: Telegraf also stores the commands, and InfluxDB drops a point whose field type differs
        await self._transport.publish(self._transport.command_topic(self._telescope_name), "command park=1")

    async def reset(self) -> None:
        await self._transport.publish(self._transport.command_topic(self._telescope_name), "command reset=1")


__all__ = ["BROTTelescope", "TelescopeStatus", "GlobalTelescopeStatus"]
