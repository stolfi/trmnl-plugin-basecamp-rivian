import asyncio

import pytest
from fakes import SECRET_HEADERS, FakeRivianClient, parallax_message
from rivian.exceptions import RivianApiException, RivianInvalidOTP, RivianUnauthenticated

from rivian_trmnl.rivian_source import (
    PARALLAX_TOPICS,
    STATE_FIELDS,
    AuthError,
    RivianSource,
    SourceError,
    describe_error,
    login,
)

VEHICLE = {"id": "01-1", "vin": "V1", "name": "Test", "vehicle": {"model": "R2", "modelYear": 2027}}


def make_source(client: FakeRivianClient, **kwargs) -> RivianSource:
    kwargs.setdefault("parallax_timeout", 0.3)
    return RivianSource(
        {"user_session_token": "u", "unrelated_key": "x"},
        client_factory=lambda **tokens: client,
        decode=lambda topic, payload: payload,  # tests send already-decoded dicts
        **kwargs,
    )


def run(coro):
    return asyncio.run(coro)


async def fetch_with(source: RivianSource):
    async with source:
        return await source.fetch(VEHICLE)


def test_only_known_token_keys_are_passed_to_the_client():
    captured = {}

    def factory(**tokens):
        captured.update(tokens)
        return FakeRivianClient(**tokens)

    RivianSource({"user_session_token": "u", "unrelated_key": "x"}, client_factory=factory)

    assert captured == {"user_session_token": "u"}


def test_vehicles_returns_the_account_vehicle_list():
    client = FakeRivianClient()
    client.user_info = {"data": {"currentUser": {"vehicles": [VEHICLE]}}}

    async def go():
        async with make_source(client) as source:
            return await source.vehicles()

    assert run(go()) == [VEHICLE]


def test_fetch_combines_vehicle_state_and_parallax():
    client = FakeRivianClient()
    client.state = {"batteryLevel": {"timeStamp": "t", "value": 69.7}}
    client.parallax_messages = [
        parallax_message("energy.high_voltage.battery_state", {"soc": 69.7}),
        parallax_message("not.a.topic.we.use", {"x": 1}),
    ]

    raw = run(fetch_with(make_source(client)))

    assert raw.vehicle == VEHICLE
    assert raw.state["batteryLevel"]["value"] == 69.7
    assert raw.parallax == {"energy.high_voltage.battery_state": {"soc": 69.7}}
    assert client.queries[0] == set(STATE_FIELDS)
    assert client.unsubscribed is True


def test_parallax_wait_is_bounded_when_topics_never_arrive():
    client = FakeRivianClient()
    client.parallax_messages = [parallax_message("vehicle.power.state", {"powerState": "sleep"})]

    raw = run(fetch_with(make_source(client, parallax_timeout=0.3)))

    assert raw.parallax == {"vehicle.power.state": {"powerState": "sleep"}}
    assert client.unsubscribed is True


def test_parallax_returns_early_once_every_topic_arrived():
    client = FakeRivianClient()
    client.parallax_messages = [parallax_message(t, {"ok": True}) for t in PARALLAX_TOPICS]

    raw = run(fetch_with(make_source(client, parallax_timeout=30)))  # would hang if it waited

    assert set(raw.parallax) == set(PARALLAX_TOPICS)


def test_failed_parallax_subscription_falls_back_to_vehicle_state():
    client = FakeRivianClient()
    client.subscribe_returns_none = True

    assert run(fetch_with(make_source(client))).parallax == {}


def test_undecodable_parallax_topic_is_skipped():
    client = FakeRivianClient()
    client.parallax_messages = [parallax_message("vehicle.power.state", "garbage")]

    def decode(topic, payload):
        raise ValueError("bad protobuf")

    source = RivianSource({}, client_factory=lambda **t: client, decode=decode, parallax_timeout=0.2)

    assert run(fetch_with(source)).parallax == {}


def test_rejected_fields_are_bisected_out_and_remembered():
    client = FakeRivianClient()
    client.rejected_fields = {"gearStatus", "geoLocation"}
    client.state = {"batteryLevel": {"timeStamp": "t", "value": 50}}
    source = make_source(client)

    async def go():
        async with source:
            first = await source.fetch(VEHICLE)
            client.queries.clear()
            second = await source.fetch(VEHICLE)
            return first, second

    first, second = run(go())

    assert first.state["batteryLevel"]["value"] == 50
    assert second.state["batteryLevel"]["value"] == 50
    assert client.queries == [set(STATE_FIELDS) - {"gearStatus", "geoLocation"}]  # one query, no re-bisect


def test_when_every_field_is_rejected_state_is_empty():
    client = FakeRivianClient()
    client.rejected_fields = set(STATE_FIELDS)

    assert run(fetch_with(make_source(client))).state == {}


def test_auth_errors_become_auth_error_without_secrets():
    client = FakeRivianClient()
    client.error = RivianUnauthenticated(
        401, {"errors": [{"extensions": {"code": "UNAUTHENTICATED"}, "message": "no"}]}, SECRET_HEADERS, {}
    )

    with pytest.raises(AuthError) as info:
        run(fetch_with(make_source(client)))

    assert "UNAUTHENTICATED" in str(info.value)
    assert "secret" not in str(info.value)
    assert info.value.__cause__ is None and info.value.__suppress_context__


def test_other_api_errors_become_source_error_without_secrets():
    client = FakeRivianClient()
    client.error = RivianApiException(
        "Error occurred while reading the graphql response from Rivian.",
        500,
        {"errors": [{"extensions": {"code": "INTERNAL_SERVER_ERROR"}, "message": "oops"}]},
        SECRET_HEADERS,
        {},
    )

    with pytest.raises(SourceError) as info:
        run(fetch_with(make_source(client)))

    assert not isinstance(info.value, AuthError)
    assert "HTTP 500" in str(info.value)
    assert "secret" not in str(info.value)


def test_network_errors_become_source_error():
    client = FakeRivianClient()
    client.error = TimeoutError()

    with pytest.raises(SourceError, match="TimeoutError"):
        run(fetch_with(make_source(client)))


def test_describe_error_ignores_headers_and_bodies():
    ex = RivianApiException("message", 400, {"errors": [{"message": "m"}]}, SECRET_HEADERS, {"password": "pw"})

    text = describe_error(ex)

    assert text == "RivianApiException | HTTP 400 | ?: m"


def test_login_prompts_for_otp_and_returns_tokens():
    client = FakeRivianClient()

    tokens = run(login("me@example.com", "pw", lambda: "123456", client_factory=lambda: client))

    assert client.otp_codes == ["123456"]
    assert tokens["access_token"] == "access"
    assert tokens["user_session_token"] == "user-session"
    assert set(tokens) == {"access_token", "refresh_token", "csrf_token", "app_session_token", "user_session_token"}


def test_login_with_bad_code_raises_auth_error():
    client = FakeRivianClient()
    client.error = RivianInvalidOTP(400, {"errors": []}, SECRET_HEADERS, {})

    with pytest.raises(AuthError):
        run(login("me@example.com", "pw", lambda: "000000", client_factory=lambda: client))


def test_user_info_with_an_unexpected_shape_is_a_source_error():
    client = FakeRivianClient()
    client.user_info = {"data": {"currentUser": None}}

    async def go():
        async with make_source(client) as source:
            return await source.vehicles()

    with pytest.raises(SourceError, match="shape"):
        run(go())


def test_vehicles_without_a_vin_are_skipped():
    client = FakeRivianClient()
    client.user_info = {"data": {"currentUser": {"vehicles": [{"id": "x"}, VEHICLE, "junk"]}}}

    async def go():
        async with make_source(client) as source:
            return await source.vehicles()

    assert run(go()) == [VEHICLE]


def test_a_library_key_error_while_reading_an_error_response_is_a_source_error():
    client = FakeRivianClient()
    client.error = KeyError("code")

    with pytest.raises(SourceError, match="KeyError"):
        run(fetch_with(make_source(client)))


def test_software_versions_are_read_without_the_urls():
    client = FakeRivianClient()
    client.ota = {"data": {"getVehicle": {
        "currentOTAUpdateDetails": {"url": "https://x", "version": "2026.46.0", "locale": "en"},
        "availableOTAUpdateDetails": {"url": "https://y", "version": "2026.50.0", "locale": "en"},
    }}}  # fmt: skip

    assert run(fetch_with(make_source(client, parallax_timeout=0.1))).ota == {
        "current": "2026.46.0",
        "available": "2026.50.0",
    }


def test_software_version_problems_never_break_the_fetch():
    client = FakeRivianClient()
    client.state = {"batteryLevel": {"timeStamp": "t", "value": 50}}
    client.ota_error = TimeoutError()
    raw = run(fetch_with(make_source(client, parallax_timeout=0.1)))
    assert raw.ota == {} and raw.state["batteryLevel"]["value"] == 50

    client.ota_error, client.ota = None, {"data": {"getVehicle": None}}
    assert run(fetch_with(make_source(client, parallax_timeout=0.1))).ota == {}


def test_pictures_are_limited_to_this_vehicle_and_the_views_we_show():
    def image(**changes):
        base = {"vehicleId": VEHICLE["id"], "design": "light", "size": "large", "placement": "in-use", "url": "https://r/a"}
        return base | changes

    client = FakeRivianClient()
    client.images = [
        image(),
        image(placement="side-charging", url="https://r/b"),
        image(placement="three-quarter", url="http://insecure"),
        image(placement="rear"),
        image(design="dark", url="https://r/dark"),
        image(vehicleId="someone-else", url="https://r/other"),
    ]
    assert run(fetch_with(make_source(client, parallax_timeout=0.1))).images == {
        "in-use": "https://r/a",
        "side-charging": "https://r/b",
    }

    client.images = None
    assert run(fetch_with(make_source(client, parallax_timeout=0.1))).images == {}
