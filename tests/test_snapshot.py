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


def test_non_numeric_values_blank_only_that_field():
    raw = load_raw("r2_plugged_in")
    raw.state["distanceToEmpty"] = {"value": "350"}
    raw.state["vehicleMileage"] = None
    raw.parallax["dynamics.vehicle.odometer"]["vehicleMileage"] = "lots"
    raw.parallax["comfort.cabin.cabin_temperatures"]["cabinClimateInteriorTemperature"] = "warm"
    raw.parallax["dynamics.tires.state"]["tirePressureFrontLeft"] = "2.4"

    snap = build_snapshot(raw)

    assert snap.range_mi is None and snap.odometer_mi is None and snap.cabin_f is None
    assert "fl" not in snap.tire_psi and snap.tire_psi["fr"] == 36
    assert snap.soc_pct == 70 and snap.locked is True and snap.model == "R2"


def test_nan_and_infinity_are_not_numbers():
    raw = load_raw("r2_plugged_in")
    raw.parallax["energy.high_voltage.battery_state"]["soc"] = float("nan")
    raw.state["distanceToEmpty"] = {"value": float("inf")}

    snap = build_snapshot(raw)

    assert snap.soc_pct == 70  # falls back to vehicleState.batteryLevel
    assert snap.range_mi is None


def test_wrong_container_types_are_ignored():
    raw = load_raw("r2_plugged_in")
    raw.vehicle["vehicle"] = "R2"
    raw.parallax["body.locks.states"] = ["not", "a", "dict"]
    raw.parallax["dynamics.tires.state"] = None
    raw.state["cloudConnection"] = "online"

    snap = build_snapshot(raw)

    assert (snap.model, snap.year) == (None, None)
    assert snap.locked is None and snap.unlocked == []
    assert snap.tire_psi == {} and snap.online is None
    assert snap.soc_pct == 70


def test_both_observed_plug_values_read_as_plugged_in():
    for value, expected in ((1, True), (2, True), (0, False)):
        raw = load_raw("r2_plugged_in")
        raw.parallax["charging.session.status"]["plugConnectionStatus"] = value
        assert build_snapshot(raw).plugged_in is expected


@pytest.mark.parametrize(
    ("status", "plug", "expected"),
    [
        ("chrgr_sts_not_connected", 1, False),
        ("chrgr_sts_connected_charging", 0, True),
        ("chrgr_sts_connected_no_chrg", None, True),
        ("something_new", 1, True),
        (None, None, None),
    ],
)
def test_charger_status_wins_over_the_plug_number(status, plug, expected):
    raw = load_raw("r2_plugged_in")
    raw.state["chargerStatus"] = {"value": status}
    raw.parallax["charging.session.status"] = {"plugConnectionStatus": plug}
    assert build_snapshot(raw).plugged_in is expected


def test_closures_ignore_unexpected_values():
    raw = load_raw("r2_plugged_in")
    raw.parallax["body.closures.states"] = {"doorFrontLeftClosed": "open", "closureFrunkClosed": "closed", "doorRearLeftClosed": 7}

    assert build_snapshot(raw).closures == {"FL": True, "Frunk": False}


def test_update_is_reported_only_when_newer_software_is_waiting():
    raw = load_raw("r2_plugged_in")
    for ota, expected in (
        ({"current": "2026.46.0"}, None),
        ({"current": "2026.46.0", "available": "2026.46.0"}, None),
        ({"current": "2026.46.0", "available": "2026.50.0"}, "2026.50.0"),
    ):
        raw.ota = ota
        assert build_snapshot(raw).update_version == expected
