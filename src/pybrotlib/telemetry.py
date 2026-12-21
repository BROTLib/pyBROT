"""Telemetry tree. All angles are in degrees, including right ascension (hours from legacy PLCs are
converted by the transport, see ``Transport.ra_in_hours``)."""

from dataclasses import dataclass, field


@dataclass
class TelescopeInfo:
    NAME: str = "Unknown"
    DIAMETER: float = 0.0
    CABINET: str = "Unknown"
    MANUFACTURER: str = "Unknown"


@dataclass
class TelescopeConfig:
    CAPABILITIES: int = 0
    MOUNTOPTIONS: str = "Unknown"
    MOUNT: str = "Unknown"


@dataclass
class TelescopeStatus:
    GLOBAL: int = 0
    LOCAL_MODE: int = 0


@dataclass
class Telescope:
    READY_STATE: float = 0.0
    MOTION_STATE: float = 0.0
    INFO: TelescopeInfo = field(default_factory=TelescopeInfo)
    CONFIG: TelescopeConfig = field(default_factory=TelescopeConfig)
    STATUS: TelescopeStatus = field(default_factory=TelescopeStatus)


@dataclass
class ObjectInstrumental:
    RA: float = 0.0
    DEC: float = 0.0
    HA: float = 0.0


@dataclass
class ObjectHorizontal:
    ALT: float = 0.0
    AZ: float = 0.0


@dataclass
class ObjectEquatorial:
    EPOCH: str = "Unknown"
    EQUINOX: str = "Unknown"
    RA_PM: float = 0.0
    DEC_PM: float = 0.0
    RA_RATE: float = 0.0
    DEC_RATE: float = 0.0
    RA: float = 0.0
    DEC: float = 0.0
    DEC_APPARENT: float = 0.0
    HA_APPARENT: float = 0.0


@dataclass
class Object:
    INSTRUMENTAL: ObjectInstrumental = field(default_factory=ObjectInstrumental)
    HORIZONTAL: ObjectHorizontal = field(default_factory=ObjectHorizontal)
    EQUATORIAL: ObjectEquatorial = field(default_factory=ObjectEquatorial)


@dataclass
class PointingOffsets:
    HA: float = 0.0
    DEC: float = 0.0
    ALT: float = 0.0
    AZ: float = 0.0


@dataclass
class PointingModel:
    """Active pointing model, as published by PLCs with a runtime pointing model.

    ``None``/empty means "not published", not zero. ``TERMS`` maps the term names, in the case the PLC publishes
    them (the same names the ``pm_*`` commands use), to degrees.
    """

    TYPE: str | None = None
    ID: str | None = None
    SOURCE: str | None = None
    TERMS: dict[str, float] = field(default_factory=dict)


@dataclass
class Pointing:
    OFFSETS: PointingOffsets = field(default_factory=PointingOffsets)
    SLEWTIME: float = 0.0
    MODEL: PointingModel = field(default_factory=PointingModel)


@dataclass
class PositionLocal:
    SIDEREAL_TIME: float = 0.0
    JD: float = 0.0
    LATITUDE: float = 0.0
    LONGITUDE: float = 0.0
    HEIGHT: float = 0.0


@dataclass
class PositionAxis:
    POWER_STATE: float = 0.0
    ERROR_STATE: str = ""
    MOTION_STATE: int = 0
    REFERENCED: float = 0.0
    REALPOS: float = 0.0
    CURRPOS: float = 0.0
    TARGETPOS: float = 0.0
    CURRSPEED: float = 0.0
    TARGETDISTANCE: float = 0.0
    OFFSET: float = 0.0
    # derotator only (MONETcommon#338): the part of OFFSET already applied to the setpoint during a ramp
    OFFSET_APPLIED: float = 0.0


@dataclass
class PositionInstrumental:
    HA: PositionAxis = field(default_factory=PositionAxis)
    DEC: PositionAxis = field(default_factory=PositionAxis)
    ALT: PositionAxis = field(default_factory=PositionAxis)
    AZ: PositionAxis = field(default_factory=PositionAxis)
    FOCUS: PositionAxis = field(default_factory=PositionAxis)
    DEROT: PositionAxis = field(default_factory=PositionAxis)


@dataclass
class PositionHorizontal:
    ALT: float = 0.0
    AZ: float = 0.0
    DOME: float = 0.0


@dataclass
class PositionEquatorial:
    RA_ICRS: float = 0.0
    DEC_ICRS: float = 0.0
    RA_J2000: float = 0.0
    DEC_J2000: float = 0.0
    HA_APPARENT: float = 0.0
    DEC_APPARENT: float = 0.0


@dataclass
class Position:
    LOCAL: PositionLocal = field(default_factory=PositionLocal)
    INSTRUMENTAL: PositionInstrumental = field(default_factory=PositionInstrumental)
    HORIZONTAL: PositionHorizontal = field(default_factory=PositionHorizontal)
    EQUATORIAL: PositionEquatorial = field(default_factory=PositionEquatorial)


@dataclass
class Dome:
    REALPOS: float = 0.0
    TARGETPOS: float = 0.0
    ERROR_STATE: int = 0
    READY_STATE: float = 0.0
    MOTION_STATE: float = 0.0
    AZ: float = 0.0


@dataclass
class Cover:
    REALPOS: float = 0.0


@dataclass
class Sensor:
    NAME: str = ""
    DESCRIPTION: str = ""
    VALUE: float = 0.0
    UNIT: str = ""


class SensorList(dict[int, Sensor]):
    def __getitem__(self, i: int) -> Sensor:
        if i not in self:
            self[i] = Sensor()
        return super().__getitem__(i)


@dataclass
class Auxiliary:
    DOME: Dome = field(default_factory=Dome)
    COVER: Cover = field(default_factory=Cover)
    SENSOR: dict[int, Sensor] = field(default_factory=SensorList)


@dataclass
class Telemetry:
    TELESCOPE: Telescope = field(default_factory=Telescope)
    OBJECT: Object = field(default_factory=Object)
    POINTING: Pointing = field(default_factory=Pointing)
    POSITION: Position = field(default_factory=Position)
    AUXILIARY: Auxiliary = field(default_factory=Auxiliary)
