"""Normalize raw Rivian data into a VehicleSnapshot in US units."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any

KM_TO_MI = 0.621371
METRES_PER_MILE = 1609.344
BAR_TO_PSI = 14.5038

# plugConnectionStatus values seen on an R2 that was plugged in: 1 (Sep 2026) and 2 (Dec 2026, charge complete,
# asleep). Rivian does not document the enum, and the unplugged value has not been observed yet.
PLUG_CONNECTED = {1, 2}

# vehicleState.chargerStatus values, as reported by other owners; not yet observed on an R2. They name the cable
# state outright, so they win over the undocumented plugConnectionStatus numbers.
CHARGER_STATUS_PLUGGED = {
    "chrgr_sts_not_connected": False,
    "chrgr_sts_connected_charging": True,
    "chrgr_sts_connected_no_chrg": True,
}

# geoLocation values that mean "not at a saved place". Provisional.
NO_PLACE_VALUES = {"", "UNKNOWN", "NONE", "NULL"}

TIRES = {"fl": "FrontLeft", "fr": "FrontRight", "rl": "RearLeft", "rr": "RearRight"}

# Parallax lock keys -> short display names, in display order.
LOCK_NAMES = {
    "doorFrontLeftLocked": "Front left door",
    "doorFrontRightLocked": "Front right door",
    "doorRearLeftLocked": "Rear left door",
    "doorRearRightLocked": "Rear right door",
    "closureFrunkLocked": "Frunk",
    "closureLiftgateLocked": "Liftgate",
    "closureTailgateLocked": "Tailgate",
    "closureTonneauLocked": "Tonneau",
    "closureSideBinLeftLocked": "Left gear tunnel",
    "closureSideBinRightLocked": "Right gear tunnel",
}

# Parallax closure keys -> short names, in display order. Rivian reports no window state for the R2.
CLOSURE_NAMES = {
    "doorFrontLeftClosed": "FL",
    "doorFrontRightClosed": "FR",
    "doorRearLeftClosed": "RL",
    "doorRearRightClosed": "RR",
    "closureFrunkClosed": "Frunk",
    "closureLiftgateClosed": "Trunk",
    "closureTailgateClosed": "Tailgate",
    "closureTonneauClosed": "Tonneau",
    "closureSideBinLeftClosed": "Left gear tunnel",
    "closureSideBinRightClosed": "Right gear tunnel",
}


@dataclass
class RawVehicleData:
    """What the Rivian source returns for one vehicle, before normalization."""

    vehicle: dict[str, Any]  # user-info vehicles[] entry: id, vin, name, vehicle{model, modelYear}
    state: dict[str, Any] = field(default_factory=dict)  # vehicleState: field -> {timeStamp, value} | None
    parallax: dict[str, dict[str, Any]] = field(default_factory=dict)  # topic -> decoded fields
    ota: dict[str, str] = field(default_factory=dict)  # software versions: current, available
    images: dict[str, str] = field(default_factory=dict)  # view name -> URL

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawVehicleData:
        return cls(
            vehicle=data["vehicle"],
            state=data.get("state") or {},
            parallax=data.get("parallax") or {},
            ota=data.get("ota") or {},
            images=data.get("images") or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VehicleSnapshot:
    vin: str
    name: str | None = None
    model: str | None = None
    year: int | None = None
    soc_pct: int | None = None
    soc: float | None = None  # unrounded
    range_mi: int | None = None
    charge_limit_pct: int | None = None
    pack_kwh: float | None = None
    odometer_mi: float | None = None
    odometer_at: datetime | None = None  # when the odometer last changed
    charger_state: str | None = None
    plugged_in: bool | None = None
    charging_display_status: int | None = None
    charge_power_kw: float | None = None
    energy_added_kwh: float | None = None
    time_to_full_min: int | None = None
    locked: bool | None = None
    unlocked: list[str] = field(default_factory=list)
    closures: dict[str, bool] = field(default_factory=dict)  # short name -> is it open?
    cabin_f: int | None = None
    preconditioning: str | None = None
    tire_psi: dict[str, int] = field(default_factory=dict)
    tire_status: dict[str, str] = field(default_factory=dict)
    lat: float | None = None
    lng: float | None = None
    place_name: str | None = None
    power_state: str | None = None
    gear: str | None = None
    online: bool | None = None
    update_version: str | None = None  # software update waiting to be installed
    images: dict[str, str] = field(default_factory=dict)  # Rivian's pictures of this car: view name -> URL

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"odometer_at": self.odometer_at.isoformat() if self.odometer_at else None}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VehicleSnapshot:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known} | {"odometer_at": _time(data.get("odometer_at"))})


def build_snapshot(raw: RawVehicleData) -> VehicleSnapshot:
    """Merge vehicleState and Parallax into one snapshot. Parallax wins when both have a value."""
    # Rivian changes its schema without notice: any value may be missing or the wrong type.
    # A bad value blanks that one field; it must never raise and take the whole screen down.
    st, px = _d(raw.state), _d(raw.parallax)
    info = _d(_d(raw.vehicle).get("vehicle"))

    battery = _d(px.get("energy.high_voltage.battery_state"))
    charging = _d(px.get("charging.session.status"))
    breakdown = _d(px.get("energy_edge_compute.graphs.charge_session_breakdown"))
    estimate = _d(px.get("charging.session.time_estimation"))
    locks = _d(px.get("body.locks.states"))
    closures = _d(px.get("body.closures.states"))
    tires = _d(px.get("dynamics.tires.state"))
    gnss = _d(_d(px.get("dynamics.vehicle.gnss")).get("gnssLocation"))
    cloud = _d(st.get("cloudConnection"))

    soc = _first(_num(battery.get("soc")), _num(_value(st, "batteryLevel")))
    range_km = _num(_value(st, "distanceToEmpty"))
    odometer_m = _first(
        _num(_d(px.get("dynamics.vehicle.odometer")).get("vehicleMileage")),
        _num(_value(st, "vehicleMileage")),
    )
    cabin_c = _num(_d(px.get("comfort.cabin.cabin_temperatures")).get("cabinClimateInteriorTemperature"))
    plug = _int(charging.get("plugConnectionStatus"))
    time_to_full = _first(_num(estimate.get("timeToEndOfCharge")), _num(_value(st, "timeToEndOfCharge")))
    place = _value(st, "geoLocation")
    ota = _d(raw.ota)
    available = _str(ota.get("available"))

    return VehicleSnapshot(
        vin=str(_d(raw.vehicle).get("vin", "")),
        name=_str(_d(raw.vehicle).get("name")),
        model=_str(info.get("model")),
        year=_int(info.get("modelYear")),
        soc_pct=_round(soc),
        soc=soc,
        range_mi=_round(range_km * KM_TO_MI) if range_km is not None else None,
        charge_limit_pct=_round(_num(_value(st, "batteryLimit"))),
        pack_kwh=_num(battery.get("packEnergyKwh")),
        odometer_mi=round(odometer_m / METRES_PER_MILE, 1) if odometer_m is not None else None,
        odometer_at=_time(_d(st.get("vehicleMileage")).get("timeStamp")),
        charger_state=_str(_value(st, "chargerState")),
        plugged_in=_first(
            CHARGER_STATUS_PLUGGED.get(_str(_value(st, "chargerStatus"))),
            (plug in PLUG_CONNECTED) if plug is not None else None,
        ),
        charging_display_status=_int(charging.get("displayStatus")),
        charge_power_kw=_num(breakdown.get("power")),
        energy_added_kwh=_num(breakdown.get("totalChargedEnergy")),
        time_to_full_min=_round(time_to_full) if time_to_full else None,
        locked=all(v == "locked" for v in locks.values()) if locks else None,
        unlocked=[LOCK_NAMES.get(k, k) for k in _lock_order(locks) if locks[k] != "locked"],
        closures={
            name: closures[key] == "open" for key, name in CLOSURE_NAMES.items() if closures.get(key) in ("open", "closed")
        },
        cabin_f=_round(cabin_c * 9 / 5 + 32) if cabin_c is not None else None,
        preconditioning=_str(
            _d(px.get("comfort.cabin.cabin_preconditioning_status")).get("cabinPreconditioningStatus")
        ),
        tire_psi={
            short: _round(_num(tires.get(f"tirePressure{long}")) * BAR_TO_PSI)
            for short, long in TIRES.items()
            if _num(tires.get(f"tirePressure{long}")) is not None
        },
        tire_status={
            short: status
            for short, long in TIRES.items()
            if (status := _str(tires.get(f"tirePressureStatus{long}"))) is not None
        },
        lat=_num(gnss.get("latitude")),
        lng=_num(gnss.get("longitude")),
        place_name=str(place).title() if place and str(place).upper() not in NO_PLACE_VALUES else None,
        power_state=_str(_d(px.get("vehicle.power.state")).get("powerState")),
        gear=_str(_value(st, "gearStatus")),
        online=cloud.get("isOnline") if isinstance(cloud.get("isOnline"), bool) else None,
        images=_d(raw.images),
        update_version=available if available != ota.get("current") else None,
    )


def _d(value: Any) -> dict[str, Any]:
    """The value if it is a dict, else an empty dict."""
    return value if isinstance(value, dict) else {}


def _num(value: Any) -> float | None:
    """A finite number, or None. Strings, booleans, NaN and infinity are not numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _int(value: Any) -> int | None:
    number = _num(value)
    return None if number is None else int(number)


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _time(value: Any) -> datetime | None:
    """An ISO timestamp with a time zone, or None."""
    try:
        moment = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else None


def _value(state: dict[str, Any], key: str) -> Any:
    entry = state.get(key)
    return entry.get("value") if isinstance(entry, dict) else None


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def _round(value: Any) -> int | None:
    return None if value is None else int(round(float(value)))


def _lock_order(locks: dict[str, str]) -> list[str]:
    known = [k for k in LOCK_NAMES if k in locks]
    return known + sorted(k for k in locks if k not in LOCK_NAMES)
