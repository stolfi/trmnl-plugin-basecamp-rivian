"""Test doubles for the Rivian client (extended in the poll-cycle task)."""

from __future__ import annotations

from typing import Any

from rivian.exceptions import RivianApiException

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
