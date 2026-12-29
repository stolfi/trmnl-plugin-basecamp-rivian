import asyncio
import copy
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fakes import FakeHttp, FakeSource

from rivian_trmnl.app import Deps, run_cycle
from rivian_trmnl.config import Config, VehicleConfig
from rivian_trmnl.derive import Mileage
from rivian_trmnl.rivian_source import AuthError, SourceError
from rivian_trmnl.snapshot import RawVehicleData
from rivian_trmnl.store import Store

RAW = json.loads((Path(__file__).parent / "fixtures" / "raw" / "r2_plugged_in.json").read_text())
VIN = "TESTVIN0000000001"
URL = "https://usetrmnl.com/api/custom_plugins/aaaa"
T0 = datetime(2026, 9, 30, 23, 5, tzinfo=UTC)  # 7:05 PM EDT
GEOCODE = {
    "features": [
        {"properties": {"name": "12 Example Street", "context": {"place": {"name": "Asheville"}, "region": {"region_code": "NC"}}}}
    ]
}


def raw(vin=VIN, **vehicle_overrides) -> RawVehicleData:
    data = copy.deepcopy(RAW)
    data["vehicle"]["vin"] = vin
    data["vehicle"].update(vehicle_overrides)
    return RawVehicleData.from_dict(data)


def config(*vehicles: VehicleConfig, token="pk.test") -> Config:
    return Config(
        timezone=ZoneInfo("America/New_York"),
        image_base_url="https://example.com/images",
        vehicles=vehicles or (VehicleConfig(VIN, URL),),
        mapbox_token=token,
    )


class Harness:
    def __init__(self, tmp_path, source: FakeSource | None = None, tokens=True):
        self.store = Store(tmp_path)
        if tokens:
            self.store.save_tokens({"user_session_token": "u"})
        self.source = source or FakeSource({VIN: raw()})
        self.http = FakeHttp(geocode=GEOCODE)
        self.clock = T0
        self.deps = Deps(
            store=self.store,
            open_source=self.source.opener(),
            post=self.http.post,
            fetch_json=self.http.fetch_json,
            now=lambda: self.clock,
            sleep=self._no_sleep,
        )

    @staticmethod
    async def _no_sleep(seconds):
        return None

    def cycle(self, cfg=None, **kwargs):
        return asyncio.run(run_cycle(cfg or config(), self.deps, **kwargs))

    def pushed(self) -> list[dict]:
        return [json.loads(body)["merge_variables"] for _, body in self.http.posts]


def test_happy_path_pushes_payload_and_saves_state(tmp_path):
    h = Harness(tmp_path)

    payloads = h.cycle()

    assert h.pushed() == [payloads[VIN]]
    p = payloads[VIN]
    assert p["state"] == "plugged_in"
    assert (p["place"], p["city"]) == ("Home", "Asheville, NC")
    assert "today_mi" not in p  # first run: miles driven earlier today are unknown
    assert p["updated"] == "7:05 PM"
    assert p["map_url"].startswith("https://api.mapbox.com/styles/v1/mapbox/light-v11/static/")
    assert "stale" not in p and "auth_error" not in p
    record = h.store.load_records()[VIN]
    assert record.fetched_at == T0
    assert record.mileage == Mileage(date(2026, 9, 30), 381.5, complete=False)
    assert record.geo.city == "Asheville, NC"


def test_geocode_is_cached_until_the_vehicle_moves(tmp_path):
    h = Harness(tmp_path)

    h.cycle()
    h.clock += timedelta(minutes=30)
    h.cycle()

    assert len(h.http.fetched) == 1


def test_no_mapbox_token_means_no_geocode_and_no_map(tmp_path):
    h = Harness(tmp_path)

    p = h.cycle(config(token=None))[VIN]

    assert h.http.fetched == []
    assert "map_url" not in p and "city" not in p
    assert p["place"] == "Home"


def set_odometer(h, metres):
    h.source.raw_by_vin[VIN].parallax["dynamics.vehicle.odometer"]["vehicleMileage"] = metres


def go_to_sleep(h):
    """What Rivian really returns for a sleeping car: no place and no GPS."""
    h.source.raw_by_vin[VIN].state["geoLocation"] = None
    h.source.raw_by_vin[VIN].parallax.pop("dynamics.vehicle.gnss", None)


def test_miles_today_rolls_over_at_local_midnight(tmp_path):
    h = Harness(tmp_path)
    h.cycle()  # Sep 30, first run: a partial day
    h.clock = datetime(2026, 10, 1, 4, 5, tzinfo=UTC)  # 12:05 AM Oct 1, car not moved
    first_full_day = h.cycle()[VIN]
    assert first_full_day["today_mi"] == 0 and "yesterday_mi" not in first_full_day

    set_odometer(h, 640_000)  # 397.7 mi
    h.clock = datetime(2026, 10, 2, 3, 50, tzinfo=UTC)  # 11:50 PM Oct 1
    assert h.cycle()[VIN]["today_mi"] == 16

    h.clock = datetime(2026, 10, 2, 4, 20, tzinfo=UTC)  # 12:20 AM Oct 2
    p = h.cycle()[VIN]
    assert (p["today_mi"], p["yesterday_mi"]) == (0, 16)


def test_miles_today_is_unknown_after_an_outage_with_driving(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    set_odometer(h, 640_000)
    h.clock = datetime(2026, 10, 1, 19, 0, tzinfo=UTC)

    p = h.cycle()[VIN]

    assert "today_mi" not in p and "yesterday_mi" not in p


def test_an_outage_past_midnight_does_not_show_the_old_day_as_today(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    h.clock += timedelta(days=1)
    h.cycle()  # Oct 1, a full day
    h.source.vehicles_error = SourceError("down")
    h.clock += timedelta(days=1)

    assert "today_mi" not in h.cycle()[VIN]


def test_a_sleeping_car_keeps_its_last_location(tmp_path):
    h = Harness(tmp_path)
    awake = h.cycle()[VIN]
    go_to_sleep(h)

    for _ in range(3):
        h.clock += timedelta(minutes=30)
        asleep = h.cycle()[VIN]

    assert awake["place"] == asleep["place"] == "Home"
    assert asleep["city"] == awake["city"] and asleep["map_url"] == awake["map_url"]


def test_a_car_that_moved_without_reporting_where_shows_no_location(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    go_to_sleep(h)
    set_odometer(h, 640_000)
    h.clock += timedelta(minutes=30)

    p = h.cycle()[VIN]

    assert not {"place", "city", "map_url"} & p.keys()
    assert p["last_drive"]["mi"] == 16


def test_rivian_outage_repushes_cached_data_and_marks_it_stale_later(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    h.source.vehicles_error = SourceError("RivianApiException | HTTP 503")

    h.clock = T0 + timedelta(minutes=60)
    soon = h.cycle()[VIN]
    h.clock = T0 + timedelta(minutes=121)
    later = h.cycle()[VIN]

    assert soon["soc"] == 70 and "stale" not in soon
    assert later["stale"] is True and later["updated"] == "7:05 PM"
    assert len(h.http.posts) == 3


def test_sleeping_car_with_old_data_timestamps_is_not_stale(tmp_path):
    # The fixture's Rivian timestamps are hours older than T0 (the car was asleep); we fetched fine.
    h = Harness(tmp_path)

    h.cycle()
    h.clock = T0 + timedelta(minutes=30)
    p = h.cycle()[VIN]

    assert "stale" not in p


def test_auth_error_is_pushed_once_then_recovers(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    h.source.vehicles_error = AuthError("RivianUnauthenticated | HTTP 401")

    first = h.cycle()[VIN]
    h.cycle()
    assert first["auth_error"] is True and first["soc"] == 70
    assert len(h.http.posts) == 2  # initial + one auth-error push, not two

    h.source.vehicles_error = None
    recovered = h.cycle()[VIN]
    assert "auth_error" not in recovered
    assert len(h.http.posts) == 3
    assert h.store.load_records()[VIN].auth_error_pushed is False


def test_auth_error_while_fetching_one_vehicle_is_treated_as_auth_error(tmp_path):
    h = Harness(tmp_path)
    h.source.fetch_errors[VIN] = AuthError("RivianUnauthenticated")

    assert h.cycle()[VIN] == {"v": 1, "auth_error": True, "waiting": True}


def test_no_saved_tokens_is_an_auth_error(tmp_path):
    h = Harness(tmp_path, tokens=False)

    assert h.cycle()[VIN] == {"v": 1, "auth_error": True, "waiting": True}


def test_vin_not_on_account_gets_a_waiting_payload_and_others_still_update(tmp_path):
    h = Harness(tmp_path)
    cfg = config(VehicleConfig("NOTONACCOUNT00001", "https://usetrmnl.com/api/custom_plugins/bbbb"), VehicleConfig(VIN, URL))

    payloads = h.cycle(cfg)

    assert payloads["NOTONACCOUNT00001"] == {"v": 1, "waiting": True}
    assert payloads[VIN]["state"] == "plugged_in"
    assert len(h.http.posts) == 2


def test_one_vehicle_failing_does_not_block_the_other(tmp_path):
    other = "TESTVIN0000000002"
    source = FakeSource({VIN: raw(), other: raw(vin=other)})
    source.fetch_errors[other] = RuntimeError("library bug with secret-token in message")
    h = Harness(tmp_path, source=source)
    cfg = config(VehicleConfig(other, "https://usetrmnl.com/api/custom_plugins/bbbb"), VehicleConfig(VIN, URL))

    payloads = h.cycle(cfg)

    assert payloads[other] == {"v": 1, "waiting": True}
    assert payloads[VIN]["state"] == "plugged_in"


def test_a_bad_value_for_one_vehicle_blanks_only_that_value(tmp_path):
    other = "TESTVIN0000000002"
    broken = raw(vin=other)
    broken.state["distanceToEmpty"] = {"value": "not-a-number"}
    h = Harness(tmp_path, source=FakeSource({other: broken, VIN: raw()}))
    cfg = config(VehicleConfig(other, "https://usetrmnl.com/api/custom_plugins/bbbb"), VehicleConfig(VIN, URL))

    payloads = h.cycle(cfg)

    assert "range_mi" not in payloads[other] and payloads[other]["soc"] == 70
    assert payloads[VIN]["range_mi"] == 217
    assert len(h.http.posts) == 2


def test_dry_run_neither_pushes_nor_saves(tmp_path):
    h = Harness(tmp_path)

    payloads = h.cycle(dry_run=True)

    assert payloads[VIN]["state"] == "plugged_in"
    assert h.http.posts == []
    assert not h.store.state_path.exists()


def test_failed_auth_push_is_retried_next_cycle(tmp_path):
    h = Harness(tmp_path, tokens=False)
    h.http.statuses = [500, 500]  # initial attempt and its retry both fail

    h.cycle()
    assert h.store.load_records()[VIN].auth_error_pushed is False
    assert len(h.http.posts) == 2

    h.cycle()  # next cycle tries again and succeeds
    assert h.store.load_records()[VIN].auth_error_pushed is True
    assert len(h.http.posts) == 3


def test_failure_while_updating_a_vehicle_still_pushes_the_cached_screen_and_goes_stale(tmp_path, monkeypatch, caplog):
    h = Harness(tmp_path)
    h.cycle()

    def explode(raw):
        raise RuntimeError("secret-token-in-message")

    monkeypatch.setattr("rivian_trmnl.app.build_snapshot", explode)
    h.clock = T0 + timedelta(minutes=121)
    p = h.cycle()[VIN]

    assert p["soc"] == 70 and p["stale"] is True
    assert len(h.http.posts) == 2
    assert "secret-token" not in caplog.text


def test_unexpected_error_listing_vehicles_is_an_outage_not_an_abort(tmp_path):
    h = Harness(tmp_path)
    h.cycle()
    h.source.vehicles_error = TypeError("boom")

    h.clock = T0 + timedelta(minutes=121)
    p = h.cycle()[VIN]

    assert p["stale"] is True and p["soc"] == 70
    assert len(h.http.posts) == 2


def test_daily_miles_build_up_over_days_and_survive_restarts(tmp_path):
    h = Harness(tmp_path)
    h.cycle()  # Sep 30 is only partly seen
    metres = 614_000
    for day in (1, 2, 3):
        h.clock = datetime(2026, 10, day, 4, 5, tzinfo=UTC)  # 12:05 AM
        h.cycle()
        metres += 16_093  # 10 mi
        set_odometer(h, metres)
        h.clock = datetime(2026, 10, day + 1, 3, 50, tzinfo=UTC)  # 11:50 PM
        p = h.cycle()[VIN]

    assert h.store.load_records()[VIN].daily_miles.keys() == {date(2026, 10, 1), date(2026, 10, 2)}
    assert [d.get("mi") for d in p["week"]["days"]] == [None, None, None, None, 10, 10, 10]
