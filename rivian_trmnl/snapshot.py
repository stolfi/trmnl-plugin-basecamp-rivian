"""Normalize raw Rivian data into a VehicleSnapshot in US units."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

KM_TO_MI = 0.621371
METRES_PER_MILE = 1609.344
BAR_TO_PSI = 14.5038

# Provisional: plugConnectionStatus was 1 while plugged in during the spike.
# Confirmed or corrected from a real capture in the live-verification task.
PLUG_CONNECTED = 1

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


@dataclass
class RawVehicleData:
    """What the Rivian source returns for one vehicle, before normalization."""

    vehicle: dict[str, Any]  # user-info vehicles[] entry: id, vin, name, vehicle{model, modelYear}
    state: dict[str, Any] = field(default_factory=dict)  # vehicleState: field -> {timeStamp, value} | None
    parallax: dict[str, dict[str, Any]] = field(default_factory=dict)  # topic -> decoded fields

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawVehicleData:
        return cls(
            vehicle=data["vehicle"],
            state=data.get("state") or {},
            parallax=data.get("parallax") or {},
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
    range_mi: int | None = None
    charge_limit_pct: int | None = None
    pack_kwh: float | None = None
    odometer_mi: float | None = None
    charger_state: str | None = None
    plugged_in: bool | None = None
    charging_display_status: int | None = None
    charge_power_kw: float | None = None
    energy_added_kwh: float | None = None
    time_to_full_min: int | None = None
    locked: bool | None = None
    unlocked: list[str] = field(default_factory=list)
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VehicleSnapshot:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def build_snapshot(raw: RawVehicleData) -> VehicleSnapshot:
    """Merge vehicleState and Parallax into one snapshot. Parallax wins when both have a value."""
    st, px = raw.state, raw.parallax
    info = raw.vehicle.get("vehicle") or {}

    battery = px.get("energy.high_voltage.battery_state") or {}
    charging = px.get("charging.session.status") or {}
    breakdown = px.get("energy_edge_compute.graphs.charge_session_breakdown") or {}
    estimate = px.get("charging.session.time_estimation") or {}
    locks = px.get("body.locks.states") or {}
    tires = px.get("dynamics.tires.state") or {}
    gnss = (px.get("dynamics.vehicle.gnss") or {}).get("gnssLocation") or {}
    cloud = st.get("cloudConnection") or {}

    soc = _first(battery.get("soc"), _value(st, "batteryLevel"))
    range_km = _value(st, "distanceToEmpty")
    odometer_m = _first(
        (px.get("dynamics.vehicle.odometer") or {}).get("vehicleMileage"),
        _value(st, "vehicleMileage"),
    )
    cabin_c = (px.get("comfort.cabin.cabin_temperatures") or {}).get("cabinClimateInteriorTemperature")
    plug = charging.get("plugConnectionStatus")
    time_to_full = _first(estimate.get("timeToEndOfCharge"), _value(st, "timeToEndOfCharge"))
    place = _value(st, "geoLocation")

    return VehicleSnapshot(
        vin=raw.vehicle.get("vin", ""),
        name=raw.vehicle.get("name") or None,
        model=info.get("model"),
        year=info.get("modelYear"),
        soc_pct=_round(soc),
        range_mi=_round(range_km * KM_TO_MI) if range_km is not None else None,
        charge_limit_pct=_round(_value(st, "batteryLimit")),
        pack_kwh=battery.get("packEnergyKwh"),
        odometer_mi=round(odometer_m / METRES_PER_MILE, 1) if odometer_m is not None else None,
        charger_state=_value(st, "chargerState"),
        plugged_in=(plug == PLUG_CONNECTED) if plug is not None else None,
        charging_display_status=charging.get("displayStatus"),
        charge_power_kw=breakdown.get("power"),
        energy_added_kwh=breakdown.get("totalChargedEnergy"),
        time_to_full_min=_round(time_to_full) if time_to_full else None,
        locked=all(v == "locked" for v in locks.values()) if locks else None,
        unlocked=[LOCK_NAMES.get(k, k) for k in _lock_order(locks) if locks[k] != "locked"],
        cabin_f=_round(cabin_c * 9 / 5 + 32) if cabin_c is not None else None,
        preconditioning=(px.get("comfort.cabin.cabin_preconditioning_status") or {}).get(
            "cabinPreconditioningStatus"
        ),
        tire_psi={
            short: _round(tires[f"tirePressure{long}"] * BAR_TO_PSI)
            for short, long in TIRES.items()
            if tires.get(f"tirePressure{long}") is not None
        },
        tire_status={
            short: tires[f"tirePressureStatus{long}"]
            for short, long in TIRES.items()
            if tires.get(f"tirePressureStatus{long}") is not None
        },
        lat=gnss.get("latitude"),
        lng=gnss.get("longitude"),
        place_name=str(place).title() if place and str(place).upper() not in NO_PLACE_VALUES else None,
        power_state=(px.get("vehicle.power.state") or {}).get("powerState"),
        gear=_value(st, "gearStatus"),
        online=cloud.get("isOnline"),
    )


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
