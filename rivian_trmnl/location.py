"""Parked tracking, Mapbox reverse geocoding, and the static map URL."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import aiohttp

EARTH_RADIUS_M = 6_371_000
MOVE_THRESHOLD_M = 100

FetchJson = Callable[[str], Awaitable[dict[str, Any]]]


class GeocodeError(Exception):
    """Reverse geocoding failed. The message never contains the request URL (it holds the token)."""


@dataclass(frozen=True)
class Parked:
    lat: float
    lng: float
    since: datetime

    def to_dict(self) -> dict[str, Any]:
        return {"lat": self.lat, "lng": self.lng, "since": self.since.isoformat()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Parked:
        return cls(data["lat"], data["lng"], datetime.fromisoformat(data["since"]))


@dataclass(frozen=True)
class Geo:
    lat: float
    lng: float
    place: str | None
    city: str | None

    def to_dict(self) -> dict[str, Any]:
        return {"lat": self.lat, "lng": self.lng, "place": self.place, "city": self.city}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Geo:
        return cls(data["lat"], data["lng"], data.get("place"), data.get("city"))


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def track_parked(prev: Parked | None, lat: float, lng: float, now: datetime) -> Parked:
    """Keep the parked-since time until the vehicle moves more than MOVE_THRESHOLD_M."""
    if prev is None or distance_m(prev.lat, prev.lng, lat, lng) > MOVE_THRESHOLD_M:
        return Parked(lat, lng, now)
    return prev


def needs_geocode(cached: Geo | None, lat: float, lng: float) -> bool:
    return cached is None or distance_m(cached.lat, cached.lng, lat, lng) > MOVE_THRESHOLD_M


async def reverse_geocode(lat: float, lng: float, token: str, fetch_json: FetchJson) -> Geo:
    url = "https://api.mapbox.com/search/geocode/v6/reverse?" + urlencode(
        {"longitude": f"{lng:.6f}", "latitude": f"{lat:.6f}", "access_token": token}
    )
    try:
        data = await fetch_json(url)
    except Exception as ex:  # any transport or HTTP error; never echo the URL
        raise GeocodeError(type(ex).__name__) from None

    features = data.get("features") or []
    if not features:
        return Geo(lat, lng, None, None)
    props = features[0].get("properties") or {}
    context = props.get("context") or {}
    city = (context.get("place") or context.get("locality") or {}).get("name")
    region = (context.get("region") or {}).get("region_code")
    city_line = ", ".join(part for part in (city, region) if part) or None
    return Geo(lat, lng, props.get("name"), city_line)


def static_map_url(lat: float, lng: float, token: str) -> str:
    pos = f"{lng:.5f},{lat:.5f}"
    return (
        "https://api.mapbox.com/styles/v1/mapbox/light-v11/static/"
        f"pin-s+000000({pos})/{pos},14,0/512x256@2x"
        f"?access_token={token}&attribution=false&logo=false"
    )


def aiohttp_fetch_json(session: aiohttp.ClientSession) -> FetchJson:
    async def fetch(url: str) -> dict[str, Any]:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15)) as response:
            response.raise_for_status()
            return await response.json()

    return fetch
