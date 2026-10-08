import copy
import json
from pathlib import Path

import pytest

from rivian_trmnl.snapshot import RawVehicleData, VehicleSnapshot, build_snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "raw"


def load_raw(name: str) -> RawVehicleData:
    return RawVehicleData.from_dict(json.loads((FIXTURES / f"{name}.json").read_text()))


def test_r2_plugged_in_fixture_maps_to_us_units():
    snap = build_snapshot(load_raw("r2_plugged_in"))

    assert snap.vin == "TESTVIN0000000001"
    assert snap.name == "Test R2"
    assert (snap.model, snap.year) == ("R2", 2027)
    assert snap.soc_pct == 70  # Parallax soc 69.7
    assert snap.range_mi == 217  # 350 km
    assert snap.charge_limit_pct == 70
    assert snap.pack_kwh == 91.36
    assert snap.odometer_mi == 381.5  # 614000 m
    assert snap.charger_state == "charging_ready"
    assert snap.plugged_in is True
    assert snap.charge_power_kw is None
    assert snap.time_to_full_min is None  # timeToEndOfCharge 0 means not charging
    assert snap.locked is True
    assert snap.unlocked == []
    assert snap.cabin_f == 97  # 35.9 C
    assert snap.preconditioning == "off"
    assert snap.tire_psi == {"fl": 35, "fr": 36, "rl": 36, "rr": 37}
    assert snap.tire_status == {"fl": "OK", "fr": "OK", "rl": "OK", "rr": "OK"}
    assert (snap.lat, snap.lng) == (35.5951, -82.5515)
    assert snap.place_name == "Home"
    assert snap.power_state == "sleep"
    assert snap.gear is None
    assert snap.online is False


def test_parallax_values_win_over_vehicle_state():
    raw = load_raw("r2_plugged_in")
    raw.state["batteryLevel"]["value"] = 10.0
    raw.state["vehicleMileage"]["value"] = 1.0

    snap = build_snapshot(raw)

    assert snap.soc_pct == 70
    assert snap.odometer_mi == 381.5


def test_vehicle_state_is_the_fallback_when_parallax_is_missing():
    raw = load_raw("r2_plugged_in")
    raw.parallax = {}

    snap = build_snapshot(raw)

    assert snap.soc_pct == 70  # batteryLevel 69.7
    assert snap.odometer_mi == 381.5
    assert snap.locked is None
    assert snap.tire_psi == {}
    assert snap.lat is None


def test_empty_raw_data_yields_an_all_unknown_snapshot():
    snap = build_snapshot(RawVehicleData(vehicle={"vin": "V"}))

    assert snap == VehicleSnapshot(vin="V")


def test_unlocked_closures_are_listed_in_display_order():
    raw = load_raw("r2_plugged_in")
    raw.parallax["body.locks.states"].update(
        {"closureLiftgateLocked": "unlocked", "doorFrontLeftLocked": "unlocked", "mysteryLocked": "unlocked"}
    )

    snap = build_snapshot(raw)

    assert snap.locked is False
    assert snap.unlocked == ["Front left door", "Liftgate", "mysteryLocked"]


@pytest.mark.parametrize("value", ["UNKNOWN", "", None])
def test_no_saved_place_means_no_place_name(value):
    raw = load_raw("r2_plugged_in")
    raw.state["geoLocation"]["value"] = value

    assert build_snapshot(raw).place_name is None


def test_charging_values_come_from_parallax_breakdown_and_estimate():
    raw = load_raw("r2_plugged_in")
    raw.parallax["energy_edge_compute.graphs.charge_session_breakdown"] = {"power": 11.5, "totalChargedEnergy": 12.0}
    raw.parallax["charging.session.time_estimation"] = {"timeToEndOfCharge": 95}

    snap = build_snapshot(raw)

    assert snap.charge_power_kw == 11.5
    assert snap.energy_added_kwh == 12.0
    assert snap.time_to_full_min == 95


def test_snapshot_round_trips_through_dict_and_ignores_unknown_keys():
    snap = build_snapshot(load_raw("r2_plugged_in"))
    data = copy.deepcopy(snap.to_dict())
    data["field_from_a_newer_version"] = 1

    assert VehicleSnapshot.from_dict(data) == snap
