import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from rivian_trmnl.location import (
    Geo,
    GeocodeError,
    Parked,
    distance_m,
    needs_geocode,
    reverse_geocode,
    static_map_url,
    track_parked,
)

T0 = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
HOME = (35.5951, -82.5515)

MAPBOX_RESPONSE = {
    "type": "FeatureCollection",
    "features": [
        {
            "properties": {
                "feature_type": "address",
                "name": "12 Example Street",
                "context": {
                    "place": {"name": "Asheville"},
                    "region": {"name": "North Carolina", "region_code": "NC"},
                    "country": {"name": "United States", "country_code": "US"},
                },
            }
        }
    ],
}


def test_distance_of_one_degree_of_latitude():
    assert distance_m(0, 0, 1, 0) == pytest.approx(111_195, rel=1e-3)


def test_parked_since_is_kept_for_small_gps_jitter():
    prev = Parked(*HOME, T0)

    assert track_parked(prev, HOME[0] + 0.0005, HOME[1], T0 + timedelta(hours=2)) is prev  # ~55 m


def test_parked_since_resets_after_moving():
    moved = track_parked(Parked(*HOME, T0), HOME[0] + 0.01, HOME[1], T0 + timedelta(hours=2))  # ~1.1 km

    assert moved == Parked(HOME[0] + 0.01, HOME[1], T0 + timedelta(hours=2))


def test_first_position_starts_parked_now():
    assert track_parked(None, *HOME, T0) == Parked(*HOME, T0)


def test_needs_geocode_only_when_missing_or_moved():
    cached = Geo(*HOME, "12 Example Street", "Asheville, NC")

    assert needs_geocode(None, *HOME)
    assert not needs_geocode(cached, HOME[0] + 0.0005, HOME[1])
    assert needs_geocode(cached, HOME[0] + 0.01, HOME[1])


def test_reverse_geocode_extracts_place_and_city():
    urls = []

    async def fetch(url):
        urls.append(url)
        return MAPBOX_RESPONSE

    geo = asyncio.run(reverse_geocode(*HOME, "pk.test", fetch))

    assert geo == Geo(*HOME, "12 Example Street", "Asheville, NC")
    assert urls[0].startswith("https://api.mapbox.com/search/geocode/v6/reverse?")
    assert "latitude=35.595100" in urls[0] and "longitude=-82.551500" in urls[0]


def test_reverse_geocode_with_no_results():
    async def fetch(url):
        return {"features": []}

    assert asyncio.run(reverse_geocode(*HOME, "pk.test", fetch)) == Geo(*HOME, None, None)


def test_reverse_geocode_error_hides_the_url_and_token():
    async def fetch(url):
        raise RuntimeError(f"boom {url}")

    with pytest.raises(GeocodeError) as info:
        asyncio.run(reverse_geocode(*HOME, "pk.secret", fetch))

    assert "pk.secret" not in str(info.value)
    assert str(info.value) == "RuntimeError"


def test_static_map_url_pins_the_vehicle():
    url = static_map_url(*HOME, "pk.test")

    assert url.startswith("https://api.mapbox.com/styles/v1/mapbox/light-v11/static/")
    assert "pin-s+000000(-82.55150,35.59510)/-82.55150,35.59510,14,0/512x256@2x" in url
    assert url.endswith("access_token=pk.test&attribution=false&logo=false")


def test_parked_and_geo_round_trip_through_dict():
    parked = Parked(*HOME, T0)
    geo = Geo(*HOME, None, "Asheville, NC")

    assert Parked.from_dict(parked.to_dict()) == parked
    assert Geo.from_dict(geo.to_dict()) == geo
