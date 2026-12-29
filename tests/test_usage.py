from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from rivian_trmnl.snapshot import VehicleSnapshot
from rivian_trmnl.usage import Usage, track_usage

T = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
TODAY = date(2026, 10, 1)
STEP = timedelta(minutes=30)


def poll(prev, n, odometer, soc, *, plugged=False, state=None, at=None, gap=timedelta(hours=2)):
    """The n-th half-hourly poll."""
    snap = VehicleSnapshot(
        vin="V", odometer_mi=odometer, soc=soc, pack_kwh=100.0, plugged_in=plugged, charger_state=state, odometer_at=at
    )
    return track_usage(prev, snap, T + n * STEP, TODAY, gap)


def test_a_drive_spanning_several_polls_is_one_drive():
    u = poll(None, 0, 1000.0, 80.0)
    u = poll(u, 1, 1015.0, 75.0)
    u = poll(u, 2, 1024.0, 72.0, at=T + timedelta(minutes=40))
    u = poll(u, 3, 1024.0, 72.0)

    assert (u.drive_mi, u.drive_end) == (24.0, T + timedelta(minutes=40))
    assert u.still_since == T + timedelta(minutes=40)
    assert u.mi_per_kwh() == pytest.approx(3.0)


def test_drives_with_a_stop_between_are_separate():
    u = poll(None, 0, 1000.0, 80.0)
    u = poll(u, 1, 1010.0, 77.0)
    u = poll(u, 2, 1010.0, 77.0)
    u = poll(u, 3, 1016.0, 75.0)

    assert u.drive_mi == 6.0


def test_efficiency_needs_enough_miles():
    u = poll(poll(None, 0, 1000.0, 80.0), 1, 1005.0, 78.0)
    assert u.mi_per_kwh() is None


@pytest.mark.parametrize(
    "after", [{"plugged": True, "soc": 78.0}, {"soc": 85.0}, {"soc": 79.9}], ids=["plugged", "rose", "implausible"]
)
def test_driving_mixed_with_charging_is_not_measured(after):
    u = poll(poll(None, 0, 1000.0, 80.0), 1, 1020.0, after["soc"], plugged=after.get("plugged", False))

    assert u.days == {} and u.drive_mi == 20.0


def test_driving_during_an_outage_is_not_reported_as_one_drive():
    u = poll(poll(None, 0, 1000.0, 80.0), 9, 1100.0, 40.0)

    assert u.drive_mi is None and u.days == {}


def test_idle_loss_counts_only_while_unplugged_and_still():
    u = poll(poll(None, 0, 1000.0, 80.0), 1, 1000.0, 79.8)
    assert u.idle_loss() is None  # under an hour
    u = poll(u, 4, 1000.0, 79.5)
    assert u.idle_loss() == (0.5, timedelta(hours=2))
    assert poll(u, 5, 1000.0, 79.5, plugged=True).idle_loss() is None
    assert poll(u, 5, 1004.0, 78.0).idle_loss() is None


def test_missing_readings_change_nothing_and_old_days_are_dropped():
    u = poll(None, 0, 1000.0, 80.0)
    assert track_usage(u, VehicleSnapshot(vin="V"), T + STEP, TODAY, STEP) is u

    u = replace(u, days={TODAY - timedelta(days=30): (50.0, 10.0), TODAY - timedelta(days=29): (30.0, 10.0)})
    assert list(poll(u, 1, 1000.0, 80.0).days) == [TODAY - timedelta(days=29)]


def test_round_trips_through_dict():
    u = poll(poll(None, 0, 1000.0, 80.0), 1, 1015.0, 75.0)
    assert Usage.from_dict(u.to_dict()) == u
    first = poll(None, 0, 1000.0, None, plugged=True)
    assert Usage.from_dict(first.to_dict()) == first
