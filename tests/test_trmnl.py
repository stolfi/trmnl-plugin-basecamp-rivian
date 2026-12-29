import asyncio
import json
import logging

import pytest

from rivian_trmnl.trmnl import PushResult, push, redact_url

URL = "https://usetrmnl.com/api/custom_plugins/0f1e2d3c-aaaa-bbbb-cccc-123456789abc"


class Recorder:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)  # ints are statuses, exceptions are raised
        self.calls = []
        self.sleeps = []

    async def post(self, url, body):
        self.calls.append((url, body))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def sleep(self, seconds):
        self.sleeps.append(seconds)


def run_push(recorder):
    return asyncio.run(push(URL, {"v": 1}, post=recorder.post, sleep=recorder.sleep, retry_delay=60))


def test_success_posts_once_with_merge_variables():
    rec = Recorder([200])

    assert run_push(rec) is PushResult.OK
    assert rec.calls == [(URL, b'{"merge_variables":{"v":1}}')]
    assert json.loads(rec.calls[0][1]) == {"merge_variables": {"v": 1}}
    assert rec.sleeps == []


def test_rate_limit_is_not_retried():
    rec = Recorder([429])

    assert run_push(rec) is PushResult.RATE_LIMITED
    assert len(rec.calls) == 1


@pytest.mark.parametrize("status", [400, 404, 422])
def test_client_errors_are_not_retried(status):
    rec = Recorder([status])

    assert run_push(rec) is PushResult.FAILED
    assert len(rec.calls) == 1


def test_server_error_is_retried_once_after_the_delay():
    rec = Recorder([503, 200])

    assert run_push(rec) is PushResult.OK
    assert len(rec.calls) == 2
    assert rec.sleeps == [60]


def test_network_error_twice_gives_up():
    rec = Recorder([OSError("down"), TimeoutError()])

    assert run_push(rec) is PushResult.FAILED
    assert len(rec.calls) == 2
    assert rec.sleeps == [60]


def test_logs_never_contain_the_full_webhook_url(caplog):
    caplog.set_level(logging.WARNING)

    run_push(Recorder([500, OSError("x")]))

    assert caplog.records
    assert "0f1e2d3c" not in caplog.text
    assert "…9abc" in caplog.text


def test_redact_url_keeps_prefix_and_last_four():
    assert redact_url(URL) == "https://usetrmnl.com/api/custom_plugins/…9abc"


@pytest.mark.parametrize("suffix", ["/", "//", "?token=abc", "/?x=y"])
def test_redact_url_hides_the_credential_even_with_a_trailing_slash_or_query(suffix):
    assert redact_url(URL + suffix) == "https://usetrmnl.com/api/custom_plugins/…9abc"


def test_redact_url_with_a_single_path_segment():
    assert redact_url("https://example.com/abcdefgh") == "https://example.com/…efgh"


def test_rejection_reason_prefers_message_and_hides_the_webhook_id():
    from rivian_trmnl.trmnl import _rejection_reason

    secret = URL.rsplit("/", 1)[-1]
    body = '{"status": 422, "message": "bad strategy\\nfor ' + secret + '"}'
    assert _rejection_reason(body, URL + "/") == "bad strategy for …"
    assert _rejection_reason("<h1>nope</h1>", URL) == "<h1>nope</h1>"
    assert _rejection_reason("", URL) == ""
    assert len(_rejection_reason("x" * 5000, URL)) == 300
