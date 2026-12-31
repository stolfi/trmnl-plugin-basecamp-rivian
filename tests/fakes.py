"""Test doubles for the Rivian client, the Rivian source, and HTTP."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any

from rivian.exceptions import RivianApiException

from rivian_trmnl.snapshot import RawVehicleData

SECRET_HEADERS = {"U-Sess": "secret-session-token", "A-Sess": "secret-app-token"}


class FakeResponse:
    def __init__(self, data: dict[str, Any]):
        self._data = data

    async def json(self) -> dict[str, Any]:
        return self._data


def validation_error() -> RivianApiException:
    return RivianApiException(
        "Error occurred while reading the graphql response from Rivian.",
        400,
        {"errors": [{"extensions": {"code": "GRAPHQL_VALIDATION_FAILED"}, "message": "Error in GraphQL validation"}]},
        SECRET_HEADERS,
        {"query": "query GetVehicleState ..."},
    )


class FakeRivianClient:
    """Stands in for rivian.Rivian."""

    def __init__(self, **tokens: str):
        self.tokens = tokens
        self.user_info = {"data": {"currentUser": {"vehicles": []}}}
        self.state: dict[str, Any] = {}
        self.ota: Any = {"data": {"getVehicle": {"currentOTAUpdateDetails": None, "availableOTAUpdateDetails": None}}}
        self.images: list[dict[str, Any]] = []
        self.ota_error: Exception | None = None
        self.rejected_fields: set[str] = set()
        self.queries: list[set[str]] = []
        self.parallax_messages: list[dict[str, Any]] = []
        self.subscribe_returns_none = False
        self.unsubscribed = False
        self.error: Exception | None = None
        self.closed = False
        # login flow
        self._otp_needed = False
        self.otp_codes: list[str] = []
        for key in ("access_token", "refresh_token", "csrf_token", "app_session_token", "user_session_token"):
            setattr(self, f"_{key}", tokens.get(key, ""))

    async def __aenter__(self) -> FakeRivianClient:
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        self.closed = True

    async def get_user_information(self) -> FakeResponse:
        if self.error:
            raise self.error
        return FakeResponse(self.user_info)

    async def get_vehicle_state(self, vehicle_id: str, properties: set[str]) -> FakeResponse:
        self.queries.append(set(properties))
        if self.error:
            raise self.error
        if properties & self.rejected_fields:
            raise validation_error()
        return FakeResponse({"data": {"vehicleState": {k: self.state.get(k) for k in properties}}})

    async def get_vehicle_ota_update_details(self, vehicle_id: str) -> FakeResponse:
        if self.ota_error:
            raise self.ota_error
        return FakeResponse(self.ota)

    async def get_vehicle_images(self, **options: str) -> FakeResponse:
        return FakeResponse({"data": {"getVehicleMobileImages": self.images}})

    async def subscribe_for_parallax_messages(self, vehicle_id, callback, rvms):
        if self.subscribe_returns_none:
            return None
        for message in self.parallax_messages:
            callback(message)

        async def unsubscribe() -> None:
            self.unsubscribed = True

        return unsubscribe

    # login flow
    async def create_csrf_token(self) -> None:
        self._csrf_token = "csrf"

    async def authenticate(self, email: str, password: str) -> None:
        if self.error:
            raise self.error
        self._otp_needed = True

    async def validate_otp(self, email: str, otp: str) -> None:
        self.otp_codes.append(otp)
        self._access_token, self._user_session_token = "access", "user-session"


def parallax_message(topic: str, payload: Any) -> dict[str, Any]:
    return {"payload": {"data": {"parallaxMessages": {"rvm": topic, "payload": payload, "timestamp": 0}}}}


class FakeSource:
    """Stands in for RivianSource in app tests."""

    def __init__(self, raw_by_vin: dict[str, RawVehicleData]):
        self.raw_by_vin = raw_by_vin
        self.vehicles_error: Exception | None = None
        self.fetch_errors: dict[str, Exception] = {}

    async def vehicles(self) -> list[dict[str, Any]]:
        if self.vehicles_error:
            raise self.vehicles_error
        return [raw.vehicle for raw in self.raw_by_vin.values()]

    async def fetch(self, vehicle: dict[str, Any]) -> RawVehicleData:
        if vehicle["vin"] in self.fetch_errors:
            raise self.fetch_errors[vehicle["vin"]]
        return self.raw_by_vin[vehicle["vin"]]

    def opener(self):
        @asynccontextmanager
        async def open_source(tokens: dict[str, str]):
            yield self

        return open_source


class FakeHttp:
    """Records TRMNL posts and serves canned Mapbox responses."""

    def __init__(self, statuses: list[int] | None = None, geocode: dict | None = None):
        self.statuses = list(statuses or [])
        self.posts: list[tuple[str, bytes]] = []
        self.geocode = geocode or {"features": []}
        self.fetched: list[str] = []

    async def post(self, url: str, body: bytes) -> int:
        self.posts.append((url, body))
        return self.statuses.pop(0) if self.statuses else 200

    async def fetch_json(self, url: str) -> dict:
        self.fetched.append(url)
        return self.geocode

