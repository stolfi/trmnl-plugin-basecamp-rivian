import stat
from datetime import UTC, date, datetime

from rivian_trmnl.derive import Mileage
from rivian_trmnl.location import Geo, Parked
from rivian_trmnl.snapshot import VehicleSnapshot
from rivian_trmnl.store import Store, VehicleRecord

T0 = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


def full_record() -> VehicleRecord:
    return VehicleRecord(
        snapshot=VehicleSnapshot(vin="V", soc_pct=70, unlocked=["Liftgate"], tire_psi={"fl": 35}),
        fetched_at=T0,
        mileage=Mileage(date(2026, 10, 7), 381.5, 12.0),
        parked=Parked(35.5, -82.5, T0),
        geo=Geo(35.5, -82.5, "Home", "Asheville, NC"),
        auth_error_pushed=True,
    )


def test_missing_files_mean_no_tokens_and_no_records(tmp_path):
    store = Store(tmp_path / "data")

    assert store.load_tokens() is None
    assert store.load_records() == {}


def test_tokens_round_trip_and_are_private(tmp_path):
    store = Store(tmp_path / "data")

    store.save_tokens({"user_session_token": "u"})

    assert store.load_tokens() == {"user_session_token": "u"}
    assert stat.S_IMODE(store.tokens_path.stat().st_mode) == 0o600


def test_records_round_trip(tmp_path):
    store = Store(tmp_path)
    records = {"V": full_record(), "W": VehicleRecord()}

    store.save_records(records)

    assert store.load_records() == records


def test_corrupt_state_is_moved_aside(tmp_path):
    store = Store(tmp_path)
    store.state_path.write_text("{not json")

    assert store.load_records() == {}
    assert (tmp_path / "state.json.bad").read_text() == "{not json"
    assert not store.state_path.exists()


def test_wrong_shape_state_is_moved_aside(tmp_path):
    store = Store(tmp_path)
    store.state_path.write_text('{"vehicles": {"V": {"mileage": {"day": "not-a-date"}}}}')

    assert store.load_records() == {}
    assert (tmp_path / "state.json.bad").exists()


def test_corrupt_tokens_read_as_missing(tmp_path):
    store = Store(tmp_path)
    store.tokens_path.write_text("garbage")

    assert store.load_tokens() is None


def test_writes_leave_no_temp_files(tmp_path):
    store = Store(tmp_path)

    store.save_records({"V": full_record()})
    store.save_tokens({"a": "b"})

    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json", "tokens.json"]
