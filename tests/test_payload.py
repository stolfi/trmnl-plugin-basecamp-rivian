import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rivian_trmnl.config import VehicleConfig
from rivian_trmnl.derive import Mileage
from rivian_trmnl.location import Geo, Parked
from rivian_trmnl.payload import MAX_PAYLOAD_BYTES, Context, build_payload, encode
from rivian_trmnl.snapshot import CLOSURE_NAMES, LOCK_NAMES, RawVehicleData, VehicleSnapshot, build_snapshot
from rivian_trmnl.usage import Usage

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 9, 30, 23, 5, tzinfo=UTC)


def snapshot_from_fixture() -> VehicleSnapshot:
    raw = json.loads((FIXTURES / "raw" / "r2_plugged_in.json").read_text())
    return build_snapshot(RawVehicleData.from_dict(raw))


def context(**overrides) -> Context:
    base = Context(
        vehicle=VehicleConfig("TESTVIN0000000001", "https://usetrmnl.com/api/custom_plugins/abc"),
        tz=ZoneInfo("America/New_York"),
        now=NOW,
        fetched_at=NOW,
        stale_after=timedelta(minutes=120),
        mileage=Mileage(date(2026, 9, 30), 370.0, 12.4),
        parked=Parked(35.5951, -82.5515, datetime(2026, 9, 30, 19, 30, tzinfo=UTC)),
        geo=Geo(35.5951, -82.5515, "12 Example Street", "Asheville, NC"),
        map_url="https://example.com/map.png",
    )
    return replace(base, **overrides)


def test_r2_plugged_in_matches_the_golden_payload():
    expected = json.loads((FIXTURES / "payloads" / "plugged_in.json").read_text())

    assert build_payload(snapshot_from_fixture(), context()) == expected


def test_no_snapshot_yet_is_a_waiting_payload():
    assert build_payload(None, context()) == {"v": 1, "waiting": True}


def test_auth_error_is_flagged_with_or_without_data():
    assert build_payload(None, context(auth_error=True)) == {"v": 1, "auth_error": True, "waiting": True}
    assert build_payload(snapshot_from_fixture(), context(auth_error=True))["auth_error"] is True


def test_stale_only_after_the_threshold():
    snap = snapshot_from_fixture()

    assert "stale" not in build_payload(snap, context(fetched_at=NOW - timedelta(minutes=120)))
    assert build_payload(snap, context(fetched_at=NOW - timedelta(minutes=121)))["stale"] is True


def test_charging_block_only_while_charging():
    snap = replace(
        snapshot_from_fixture(),
        charger_state="charging_active",
        charge_power_kw=11.46,
        energy_added_kwh=12.0,
        time_to_full_min=95,
    )

    payload = build_payload(snap, context())

    assert payload["state"] == "charging"
    # 12 kWh x (217 mi / (70% of 91.36 kWh)) = 40.7 mi; full by 23:05Z + 95 min = 8:40 PM EDT
    assert payload["charging"] == {"kw": 11.5, "added_mi": 41, "full_by": "8:40 PM"}
    assert "charging" not in build_payload(snapshot_from_fixture(), context())


def test_driving_hides_parked_duration():
    snap = replace(snapshot_from_fixture(), gear="drive")

    payload = build_payload(snap, context())

    assert payload["state"] == "driving"
    assert "parked" not in payload


def test_unlocked_and_low_tire_are_reported():
    snap = replace(
        snapshot_from_fixture(),
        locked=False,
        unlocked=["Liftgate"],
        tire_status={"fl": "OK", "fr": "OK", "rl": "Warning", "rr": "OK"},
    )

    payload = build_payload(snap, context())

    assert payload["locked"] is False
    assert payload["unlocked"] == "Liftgate"
    assert payload["tires"] == {"psi": ["35", "36", "36", "37"], "low": ["RL"], "ok": False}


def test_trim_goes_between_model_and_year():
    snap = replace(snapshot_from_fixture(), model="R9")

    payload = build_payload(snap, context(vehicle=VehicleConfig("V", "https://x", trim="QUAD-MOTOR")))

    assert payload["subtitle"] == "R9 · QUAD-MOTOR · 2027"


def test_mapbox_place_is_used_when_rivian_has_no_saved_place():
    snap = replace(snapshot_from_fixture(), place_name=None)

    assert build_payload(snap, context())["place"] == "12 Example Street"


def test_all_unknown_snapshot_sends_only_what_is_known():
    payload = build_payload(VehicleSnapshot(vin="V"), context(mileage=None, parked=None, geo=None, map_url=None))

    assert payload == {"v": 1, "state": "parked", "updated": "7:05 PM"}


def test_worst_case_payload_fits_the_size_budget():
    snap = replace(
        snapshot_from_fixture(),
        name="A Very Long Vehicle Name That Someone Typed",
        charge_power_kw=250.0,
        energy_added_kwh=99.9,
        time_to_full_min=600,
        locked=False,
        unlocked=list(LOCK_NAMES.values()),
        closures=dict.fromkeys(CLOSURE_NAMES.values(), True),
        tire_status={"fl": "Warning", "fr": "Warning", "rl": "Warning", "rr": "Warning"},
        odometer_mi=999_999.0,
        update_version="2026.50.0",
        images={"side-charging": "https://rivian.com/" + "x" * 180},
    )
    ctx = context(
        vehicle=VehicleConfig("V", "https://x", trim="QUAD-MOTOR PERFORMANCE"),
        daily_miles={date(2026, 9, 30) - timedelta(days=n): 1234.0 for n in range(1, 7)},
        geo=Geo(35.5951, -82.5515, "12345 Extremely Long Street Name Boulevard Northwest", "Winston-Salem, NC"),
        map_url="https://api.mapbox.com/styles/v1/mapbox/light-v11/static/pin-s+000000(-82.55150,35.59510)/"
        "-82.55150,35.59510,14,0/512x256@2x?access_token=pk." + "x" * 120 + "&attribution=false&logo=false",
        auth_error=True,
        fetched_at=NOW - timedelta(days=3),
    )

    body = encode(build_payload(snap, ctx))

    assert len(body) <= MAX_PAYLOAD_BYTES, len(body)


def test_encode_wraps_in_merge_variables():
    assert json.loads(encode({"v": 1, "name": "Café"})) == {"merge_variables": {"v": 1, "name": "Café"}}


@pytest.mark.parametrize("name", ["charging", "plugged_in", "parked_stale", "driving", "auth_error", "waiting", "minimal"])
def test_payload_fixtures_are_valid_and_small(name):
    payload = json.loads((FIXTURES / "payloads" / f"{name}.json").read_text())

    assert payload["v"] == 1
    assert len(encode(payload)) <= MAX_PAYLOAD_BYTES
    assert None not in payload.values()


def test_many_unlocked_closures_are_summarized_so_the_footer_fits():
    names = ["Front left door", "Front right door", "Rear left door", "Rear right door", "Frunk", "Liftgate"]

    many = build_payload(replace(snapshot_from_fixture(), locked=False, unlocked=names), context())
    two = build_payload(replace(snapshot_from_fixture(), locked=False, unlocked=names[:2]), context())

    assert many["unlocked"] == "6 closures"
    assert two["unlocked"] == "Front left door, Front right door"


def test_open_closures_are_named_and_many_are_summarized():
    base = dict.fromkeys(("FL", "FR", "RL", "RR", "Frunk", "Trunk"), False)

    def closures(**opened):
        return build_payload(replace(snapshot_from_fixture(), closures=base | opened), context())["closures"]

    assert closures(FL=True, Trunk=True) == {
        "doors": "FL",
        "frunk": "Closed",
        "trunk": "Open",
        "open": "FL, Trunk",
    }
    many = closures(FL=True, FR=True, RL=True)
    assert (many["doors"], many["open"]) == ("3 open", "FL, FR, RL")
    assert closures(FL=True, FR=True, RL=True, RR=True, Frunk=True)["open"] == "5 closures"


def test_closures_rivian_did_not_report_are_left_out():
    payload = build_payload(replace(snapshot_from_fixture(), closures={"Frunk": False}), context())
    assert payload["closures"] == {"frunk": "Closed"}
    assert "closures" not in build_payload(replace(snapshot_from_fixture(), closures={}), context())


def test_week_chart_marks_unknown_days_and_totals_only_full_weeks():
    today = date(2026, 9, 30)  # a Wednesday; context() gives 12 mi so far today
    daily = {today - timedelta(days=n): float(n * 10) for n in range(1, 7)}

    full = build_payload(snapshot_from_fixture(), context(daily_miles=daily))["week"]
    assert [d["d"] for d in full["days"]] == list("TFSSMTW")
    assert full["days"][0] == {"d": "T", "mi": 60, "h": 100} and full["days"][-1]["mi"] == 12
    assert full["total"] == 222

    del daily[today - timedelta(days=3)]
    gap = build_payload(snapshot_from_fixture(), context(daily_miles=daily))["week"]
    assert gap["days"][3] == {"d": "S"} and "total" not in gap


def test_no_week_chart_until_a_day_is_finished():
    assert "week" not in build_payload(snapshot_from_fixture(), context())


def test_a_week_without_driving_does_not_divide_by_zero():
    daily = {date(2026, 9, 29): 0.0}
    week = build_payload(snapshot_from_fixture(), context(daily_miles=daily, mileage=None))["week"]
    assert week["days"][5] == {"d": "T", "mi": 0, "h": 0}


@pytest.mark.parametrize(
    ("changes", "view"),
    [
        ({}, "side-charging"),
        ({"charger_state": "charging_active"}, "side-charging"),
        ({"gear": "drive"}, "in-use"),
        ({"plugged_in": False}, "three-quarter"),
    ],
)
def test_picture_follows_the_state(changes, view):
    images = {name: f"https://r/{name}" for name in ("three-quarter", "side-charging", "in-use")}
    payload = build_payload(replace(snapshot_from_fixture(), images=images, **changes), context())
    assert (payload["image_view"], payload["image_url"]) == (view, f"https://r/{view}")


def test_parked_picture_is_used_when_rivian_has_none_for_the_state():
    payload = build_payload(replace(snapshot_from_fixture(), images={"three-quarter": "https://r/x"}), context())
    assert (payload["image_view"], payload["image_url"]) == ("three-quarter", "https://r/x")


def test_no_picture_when_rivian_has_none():
    payload = build_payload(replace(snapshot_from_fixture(), images={"in-use": "https://r/x"}), context())
    assert "image_url" not in payload and "image_view" not in payload


def test_drive_stats():
    usage = Usage(
        at=NOW, odometer_mi=381.5, soc=69.0, state="parked", still_since=NOW - timedelta(hours=20),
        idle_since=NOW - timedelta(hours=14), idle_soc=70.2, drive_mi=8.4, drive_end=NOW - timedelta(hours=20),
        days={date(2026, 9, 30): (31.0, 10.0)},
    )  # fmt: skip
    p = build_payload(replace(snapshot_from_fixture(), plugged_in=False), context(usage=usage))

    assert (p["parked"], p["idle_loss"]) == ("20 h", "−1.2% in 14 h")
    assert p["last_drive"] == {"mi": 8, "at": "Tue 11:05 PM"}
    assert (p["mi_per_kwh"], p["measured"]) == (3.1, True)
    assert "last_drive" not in build_payload(replace(snapshot_from_fixture(), gear="drive"), context(usage=usage))
