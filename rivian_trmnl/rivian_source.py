"""Rivian cloud access: login, vehicle list, vehicleState with field bisection, Parallax snapshot.

Error messages produced here are safe to log: they never include request headers or bodies,
which carry session tokens (see rivian-python-client issue #209).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Iterable, Sequence
from typing import Any

import aiohttp
from rivian import Rivian
from rivian.exceptions import (
    RivianApiException,
    RivianExpiredTokenError,
    RivianInvalidCredentials,
    RivianInvalidOTP,
    RivianUnauthenticated,
)
from rivian.parallax import decode_parallax_message

from .snapshot import RawVehicleData

log = logging.getLogger(__name__)

STATE_FIELDS = frozenset(
    {
        "batteryLevel",
        "batteryLimit",
        "chargerState",
        "chargerStatus",
        "cloudConnection",
        "distanceToEmpty",
        "gearStatus",
        "geoLocation",
        "timeToEndOfCharge",
        "vehicleMileage",
    }
)
PARALLAX_TOPICS = (
    "body.closures.states",
    "body.locks.states",
    "charging.session.status",
    "charging.session.time_estimation",
    "comfort.cabin.cabin_preconditioning_status",
    "comfort.cabin.cabin_temperatures",
    "dynamics.tires.state",
    "dynamics.vehicle.gnss",
    "dynamics.vehicle.odometer",
    "energy.high_voltage.battery_state",
    "energy_edge_compute.graphs.charge_session_breakdown",
    "vehicle.power.state",
)
IMAGE_VIEWS = ("three-quarter", "side-charging", "in-use")
TOKEN_KEYS = ("access_token", "refresh_token", "csrf_token", "app_session_token", "user_session_token")
AUTH_ERRORS = (RivianUnauthenticated, RivianExpiredTokenError, RivianInvalidCredentials, RivianInvalidOTP)


class SourceError(Exception):
    """A Rivian request failed for a non-auth reason. The message is safe to log."""


class AuthError(SourceError):
    """Rivian rejected the credentials or the saved session. Run `login`."""


class ValidationFailed(SourceError):
    """Rivian rejected the GraphQL query itself (usually a removed or renamed field)."""


def describe_error(ex: BaseException) -> str:
    """Class name, HTTP status and GraphQL error codes/messages only. Never headers or bodies."""
    parts = [type(ex).__name__]
    for arg in getattr(ex, "args", ()):
        if isinstance(arg, int) and not isinstance(arg, bool):
            parts.append(f"HTTP {arg}")
        elif isinstance(arg, dict) and isinstance(arg.get("errors"), list):
            for err in arg["errors"][:3]:
                code = (err.get("extensions") or {}).get("code", "?")
                parts.append(f"{code}: {str(err.get('message', ''))[:120]}")
    return " | ".join(parts)


def graphql_codes(ex: BaseException) -> set[str]:
    codes = set()
    for arg in getattr(ex, "args", ()):
        if isinstance(arg, dict) and isinstance(arg.get("errors"), list):
            codes |= {(e.get("extensions") or {}).get("code") for e in arg["errors"]}
    return codes - {None}


async def login(
    email: str,
    password: str,
    ask_otp: Callable[[], str],
    client_factory: Callable[..., Any] = Rivian,
) -> dict[str, str]:
    """Interactive login. Returns session tokens; the password is not kept."""
    async with client_factory() as client:
        try:
            await client.create_csrf_token()
            await client.authenticate(email, password)
            if client._otp_needed:  # the library has no public accessor for this
                await client.validate_otp(email, ask_otp())
        except AUTH_ERRORS as ex:
            raise AuthError(describe_error(ex)) from None
        except RivianApiException as ex:
            raise SourceError(describe_error(ex)) from None
        return {key: getattr(client, f"_{key}") for key in TOKEN_KEYS}


class RivianSource:
    """Async context manager wrapping one authenticated Rivian client."""

    def __init__(
        self,
        tokens: dict[str, str],
        *,
        client_factory: Callable[..., Any] = Rivian,
        decode: Callable[[str, str], dict | None] = decode_parallax_message,
        fields: Iterable[str] = STATE_FIELDS,
        topics: Sequence[str] = PARALLAX_TOPICS,
        parallax_timeout: float = 15.0,
    ):
        self._client = client_factory(**{k: v for k, v in tokens.items() if k in TOKEN_KEYS})
        self._decode = decode
        self._fields = set(fields)
        self._topics = tuple(topics)
        self._parallax_timeout = parallax_timeout

    async def __aenter__(self) -> RivianSource:
        await self._client.__aenter__()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self._client.__aexit__(*exc_info)

    async def vehicles(self) -> list[dict[str, Any]]:
        data = await self._call(self._client.get_user_information())
        try:
            vehicles = data["data"]["currentUser"]["vehicles"]
            return [v for v in vehicles if isinstance(v, dict) and isinstance(v.get("vin"), str)]
        except (KeyError, TypeError):
            raise SourceError("unexpected user-info response shape") from None

    async def fetch(self, vehicle: dict[str, Any]) -> RawVehicleData:
        vehicle_id = vehicle["id"]
        state = await self._vehicle_state(vehicle_id)
        parallax = await self._parallax_snapshot(vehicle_id)
        ota = await self._software_versions(vehicle_id)
        images = await self._images(vehicle_id)
        return RawVehicleData(vehicle=vehicle, state=state, parallax=parallax, ota=ota, images=images)

    async def _images(self, vehicle_id: str) -> dict[str, str]:
        """Rivian's pictures of this very car: view name -> public URL. Optional, like the software versions."""
        try:
            data = await self._call(
                self._client.get_vehicle_images(extension="png", resolution="@2x", vehicle_version="3")
            )
            return {
                image["placement"]: image["url"]
                for image in data["data"]["getVehicleMobileImages"]
                if (image["vehicleId"], image["design"], image["size"]) == (vehicle_id, "light", "large")
                and image["placement"] in IMAGE_VIEWS
                and image["url"].startswith("https://")
            }
        except (SourceError, KeyError, TypeError, AttributeError) as ex:
            log.info("No vehicle pictures: %s", type(ex).__name__)
            return {}

    async def _software_versions(self, vehicle_id: str) -> dict[str, str]:
        """Installed ("current") and waiting ("available") software versions. Optional: a failure only hides the note."""
        try:
            data = await self._call(self._client.get_vehicle_ota_update_details(vehicle_id))
            details = data["data"]["getVehicle"]
            found = {"current": details["currentOTAUpdateDetails"], "available": details["availableOTAUpdateDetails"]}
        except (SourceError, KeyError, TypeError) as ex:
            log.info("No software update details: %s", type(ex).__name__)
            return {}
        return {
            name: entry["version"]
            for name, entry in found.items()
            if isinstance(entry, dict) and isinstance(entry.get("version"), str)
        }

    async def _call(self, request: Any) -> dict[str, Any]:
        try:
            response = await request
            return await response.json()
        except AUTH_ERRORS as ex:
            raise AuthError(describe_error(ex)) from None
        except RivianApiException as ex:
            if "GRAPHQL_VALIDATION_FAILED" in graphql_codes(ex):
                raise ValidationFailed(describe_error(ex)) from None
            raise SourceError(describe_error(ex)) from None
        except (TimeoutError, aiohttp.ClientError, KeyError, TypeError, ValueError) as ex:
            # network trouble, or the library choking on an unexpected response body
            raise SourceError(type(ex).__name__) from None

    async def _query_state(self, vehicle_id: str, fields: Iterable[str]) -> dict[str, Any]:
        data = await self._call(self._client.get_vehicle_state(vehicle_id, set(fields)))
        return (data.get("data") or {}).get("vehicleState") or {}

    async def _vehicle_state(self, vehicle_id: str) -> dict[str, Any]:
        try:
            return await self._query_state(vehicle_id, self._fields)
        except ValidationFailed:
            good, dropped = await self._bisect(vehicle_id, sorted(self._fields))
            log.warning("Rivian rejected vehicleState fields; skipping them: %s", ", ".join(dropped) or "(none)")
            self._fields = set(good)
            return await self._query_state(vehicle_id, good) if good else {}

    async def _bisect(self, vehicle_id: str, fields: list[str]) -> tuple[list[str], list[str]]:
        """Split the field list until every remaining field passes GraphQL validation."""
        try:
            await self._query_state(vehicle_id, fields)
            return fields, []
        except ValidationFailed:
            if len(fields) == 1:
                return [], fields
        mid = len(fields) // 2
        good_a, bad_a = await self._bisect(vehicle_id, fields[:mid])
        good_b, bad_b = await self._bisect(vehicle_id, fields[mid:])
        return good_a + good_b, bad_a + bad_b

    async def _parallax_snapshot(self, vehicle_id: str) -> dict[str, dict[str, Any]]:
        """Subscribe, collect one message per topic (or until the timeout), unsubscribe."""
        received: dict[str, dict[str, Any]] = {}

        def on_message(message: dict[str, Any]) -> None:
            body = ((message.get("payload") or {}).get("data") or {}).get("parallaxMessages") or {}
            topic, payload = body.get("rvm"), body.get("payload")
            if topic not in self._topics or not payload:
                return
            try:
                decoded = self._decode(topic, payload)
            except Exception:  # malformed protobuf: skip just this topic
                log.warning("Could not decode Parallax topic %s", topic)
                return
            if decoded is not None:
                received[topic] = decoded

        unsubscribe = await self._client.subscribe_for_parallax_messages(vehicle_id, on_message, list(self._topics))
        if unsubscribe is None:
            log.warning("Parallax subscription failed; using vehicleState only")
            return {}
        try:
            deadline = time.monotonic() + self._parallax_timeout
            while len(received) < len(self._topics) and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
        finally:
            await unsubscribe()
        missing = sorted(set(self._topics) - set(received))
        if missing:
            log.info("No Parallax data within %ss for: %s", self._parallax_timeout, ", ".join(missing))
        return received
