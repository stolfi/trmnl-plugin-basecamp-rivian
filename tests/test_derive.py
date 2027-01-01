from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from rivian_trmnl.derive import (
    CHARGING,
    DRIVING,
    PARKED,
    PLUGGED_IN,
    Mileage,
    display_state,
    format_clock,
    format_duration,
    format_miles,
    local_date,
    miles_per_kwh,
    range_at,
    record_days,
    roll_mileage,
)
from rivian_trmnl.snapshot import VehicleSnapshot

NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"gear": "drive", "charger_state": "charging_active"}, DRIVING),
        ({"power_state": "go"}, DRIVING),
        ({"charger_state": "charging_active"}, CHARGING),
        ({"charge_power_kw": 7.2, "plugged_in": True}, CHARGING),
        ({"plugged_in": True, "charger_state": "charging_ready"}, PLUGGED_IN),
        ({"plugged_in": None, "charger_state": "charging_complete"}, PLUGGED_IN),
        ({"plugged_in": False, "charger_state": "charging_ready"}, PARKED),
        ({"plugged_in": None, "charger_state": "charging_ready"}, PARKED),
        ({"plugged_in": False, "charger_state": "charging_active"}, PARKED),
        ({"plugged_in": False, "charge_power_kw": 7.2}, PARKED),
        ({"plugged_in": True, "charger_state": "charging_complete", "charge_power_kw": 7.2}, PLUGGED_IN),
        ({"power_state": "sleep"}, PARKED),
        ({}, PARKED),
    ],
)
def test_display_state(fields, expected):
    assert display_state(VehicleSnapshot(vin="V", **fields)) == expected


D = date(2026, 10, 7)


def test_first_reading_sets_the_baseline():
    assert roll_mileage(None, 1000.0, D) == Mileage(D, 1000.0, complete=False)


def test_same_day_keeps_the_baseline():
    prev = Mileage(D, 1000.0, 12.0)

    rolled = roll_mileage(prev, 1023.4, D)

    assert rolled is prev
    assert rolled.today_mi(1023.4) == pytest.approx(23.4)


def test_next_day_records_yesterday_and_rebases():
    rolled = roll_mileage(Mileage(D, 1000.0), 1031.0, D + timedelta(days=1))

    assert rolled == Mileage(D + timedelta(days=1), 1031.0, 31.0)


def test_gap_of_two_days_forgets_yesterday():
    rolled = roll_mileage(Mileage(D, 1000.0, 5.0), 1100.0, D + timedelta(days=2))

    assert rolled == Mileage(D + timedelta(days=2), 1100.0, None)


def test_odometer_going_backwards_rebases_without_negative_miles():
    rolled = roll_mileage(Mileage(D, 1000.0, 5.0), 990.0, D)

    assert rolled == Mileage(D, 990.0, 5.0)
    assert rolled.today_mi(990.0) == 0.0


def test_clock_going_backwards_starts_over():
    assert roll_mileage(Mileage(D, 1000.0, 5.0), 1001.0, D - timedelta(days=1)) == Mileage(
        D - timedelta(days=1), 1001.0, complete=False
    )


def test_mileage_round_trips_through_dict():
    m = Mileage(D, 1000.5, None)

    assert Mileage.from_dict(m.to_dict()) == m


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2026, 3, 8, 4, 59, tzinfo=UTC), date(2026, 3, 7)),  # 23:59 EST
        (datetime(2026, 3, 8, 5, 0, tzinfo=UTC), date(2026, 3, 8)),  # 00:00 EST, DST starts later that night
        (datetime(2026, 11, 1, 3, 59, tzinfo=UTC), date(2026, 10, 31)),  # 23:59 EDT
        (datetime(2026, 11, 1, 4, 0, tzinfo=UTC), date(2026, 11, 1)),  # 00:00 EDT, DST ends later that night
    ],
)
def test_local_date_follows_the_configured_time_zone(utc, expected):
    assert local_date(utc, NY) == expected


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((217, 70, 70), 217),
        ((217, 70, 100), 310),
        ((194, 62, 80), 250),
        ((None, 70, 100), None),
        ((217, 0, 100), None),
        ((217, None, 100), None),
        ((217, 70, None), None),
    ],
)
def test_range_at(args, expected):
    assert range_at(*args) == expected


def test_miles_per_kwh_needs_range_soc_and_pack_size():
    assert miles_per_kwh(VehicleSnapshot(vin="V", range_mi=217, soc_pct=70, pack_kwh=91.36)) == pytest.approx(3.393, abs=0.001)
    assert miles_per_kwh(VehicleSnapshot(vin="V", range_mi=217, soc_pct=70)) is None


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2026, 10, 7, 11, 42, tzinfo=UTC), "7:42 AM"),
        (datetime(2026, 10, 7, 4, 5, tzinfo=UTC), "12:05 AM"),
        (datetime(2026, 10, 7, 16, 0, tzinfo=UTC), "12:00 PM"),
        (datetime(2026, 10, 7, 23, 5, tzinfo=UTC), "7:05 PM"),
    ],
)
def test_format_clock(utc, expected):
    assert format_clock(utc, NY) == expected


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (timedelta(seconds=-30), "0 min"),
        (timedelta(minutes=59, seconds=59), "59 min"),
        (timedelta(hours=1), "1 h"),
        (timedelta(hours=47, minutes=59), "47 h"),
        (timedelta(hours=48), "2 d"),
    ],
)
def test_format_duration(elapsed, expected):
    assert format_duration(elapsed) == expected


def test_format_miles_rounds_and_groups_thousands():
    assert format_miles(18204.4) == "18,204"
    assert format_miles(381.5) == "382"


def test_a_gap_with_possible_driving_makes_both_days_unknown():
    rolled = roll_mileage(Mileage(D, 1000.0), 1031.0, D + timedelta(days=1), unbroken=False)

    assert rolled == Mileage(D + timedelta(days=1), 1031.0, None, complete=False)


def test_a_partly_seen_day_gives_no_yesterday_total():
    rolled = roll_mileage(Mileage(D, 1000.0, complete=False), 1031.0, D + timedelta(days=1))

    assert rolled == Mileage(D + timedelta(days=1), 1031.0, None, complete=True)


def test_mileage_saved_by_an_older_version_is_not_trusted_as_a_full_day():
    assert Mileage.from_dict({"day": "2026-12-28", "baseline_mi": 1.0}).complete is False


def test_finished_days_are_recorded_and_old_ones_dropped():
    history = {D - timedelta(days=6): 9.0, D - timedelta(days=5): 4.0}

    out = record_days(history, Mileage(D, 1000.0), 1012.0, D + timedelta(days=1), unbroken=True)

    assert out == {D - timedelta(days=5): 4.0, D: 12.0}


def test_days_the_car_sat_through_an_outage_count_as_zero():
    out = record_days({}, Mileage(D, 1000.0), 1005.0, D + timedelta(days=3), unbroken=True)

    assert out == {D: 5.0, D + timedelta(days=1): 0.0, D + timedelta(days=2): 0.0}


def test_days_with_possibly_missed_driving_are_not_recorded():
    assert record_days({}, Mileage(D, 1000.0), 1012.0, D + timedelta(days=1), unbroken=False) == {}
    assert record_days({}, Mileage(D, 1000.0, complete=False), 1012.0, D + timedelta(days=1), unbroken=True) == {}
