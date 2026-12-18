from enum import Enum

from ..telemetry import PointingModel
from ..transport import Transport
from .base import BROTBase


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
        topic = f"{self._telescope_name}/Telescope/SET"
        if self._transport.multi_field_commands:
            # one message: no buffer on the PLC that can go stale or mix two targets (BROTLib#39)
            await self._transport.publish(topic, f"command rightascension={ra},declination={dec},track=1")
            return
        await self._transport.publish(topic, f"command rightascension={ra}")
        await self._transport.publish(topic, f"command declination={dec}")
        await self._transport.publish(topic, "command track=1")

    async def move(self, alt: float, az: float) -> None:
        topic = f"{self._telescope_name}/Telescope/SET"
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
            f"{self._telescope_name}/Telescope/SET",
            f"command hourangleoffset={offset/3600.}",
        )

    @property
    def offset_dec(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.DEC.OFFSET * 3600.0

    async def set_offset_dec(self, offset: float) -> None:
        await self._transport.publish(
            f"{self._telescope_name}/Telescope/SET",
            f"command declinationoffset={offset/3600.}",
        )

    @property
    def offset_alt(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.ALT.OFFSET * 3600.0

    async def set_offset_alt(self, offset: float) -> None:
        await self._transport.publish(
            f"{self._telescope_name}/Telescope/SET",
            f"command elevationoffset={offset/3600.}",
        )

    @property
    def offset_az(self) -> float:
        return self._telemetry.POSITION.INSTRUMENTAL.AZ.OFFSET * 3600.0

    async def set_offset_az(self, offset: float) -> None:
        await self._transport.publish(
            f"{self._telescope_name}/Telescope/SET",
            f"command azimuthoffset={offset/3600.}",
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

    @property
    def initpark(self) -> float:
        return self._telemetry.TELESCOPE.READY_STATE * 100.0

    async def power_on(self) -> None:
        await self._transport.publish(f"{self._telescope_name}/Telescope/SET", "command power=1")

    async def power_on_closed(self) -> None:
        await self._transport.publish(f"{self._telescope_name}/Telescope/SET", "command power=2")

    async def stop(self) -> None:
        await self._transport.publish(f"{self._telescope_name}/Telescope/SET", "command stop=true")

    async def park(self) -> None:
        await self._transport.publish(f"{self._telescope_name}/Telescope/SET", "command park=true")

    async def reset(self) -> None:
        await self._transport.publish(f"{self._telescope_name}/Telescope/SET", "command reset=1")


__all__ = ["BROTTelescope", "TelescopeStatus", "GlobalTelescopeStatus"]
