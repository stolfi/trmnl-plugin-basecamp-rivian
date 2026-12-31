import json
from pathlib import Path

import pytest

from rivian_trmnl.preview import PAYLOAD_FIXTURES, render_markup, render_page, write_previews

NAMES = ["charging", "plugged_in", "parked_stale", "driving", "auth_error", "waiting", "minimal"]


def fixture(name: str) -> dict:
    return json.loads((PAYLOAD_FIXTURES / f"{name}.json").read_text())


def text_of(markup: str) -> str:
    """Collapse whitespace so assertions don't depend on template indentation."""
    return " ".join(markup.split())


@pytest.mark.parametrize("name", NAMES)
def test_every_fixture_renders_cleanly(name):
    out = render_markup(fixture(name))

    assert "None" not in out
    assert "{{" not in out and "{%" not in out
    assert "Liquid error" not in out


def test_charging():
    out = text_of(render_markup(fixture("charging")))

    assert "CHARGING" in out
    assert "Blue Ridge" in out and "R1T · QUAD-MOTOR · 2025" in out
    assert "+11.5 kW · Full by 6:40 AM" in out  # OG one-liner
    assert "At 100%" in out and "313" in out  # X grid
    assert "width: calc((100% - 6px) * 62 / 100)" in out
    assert "left: calc(3px + (100% - 6px) * 80 / 100)" in out
    assert "Limit 80% · 250 mi" in out
    assert "18,204 mi" in out and "Locked" in out and "Updated 7:42 AM" in out
    assert "Stale" not in out


def test_plugged_in_golden():
    out = text_of(render_markup(fixture("plugged_in")))

    assert "PLUGGED IN" in out
    assert "Home" in out and "Asheville, NC" in out and "Parked 3 h" in out
    assert "Yesterday 12 mi" in out
    assert "97°" in out and "Climate off" in out
    assert "Tires OK" in out
    assert "382 mi" in out


def test_parked_stale_unlocked_low_tire():
    out = text_of(render_markup(fixture("parked_stale")))

    assert "PARKED" in out
    assert "Stale" in out
    assert "Unlocked: Liftgate" in out
    assert "Tire low: RL" in out
    assert "Climate active" in out
    assert "0 <span" in out  # today_mi 0 is shown, not replaced by a dash


def test_driving_has_no_parked_line():
    out = text_of(render_markup(fixture("driving")))

    assert "DRIVING" in out
    assert "Parked" not in out


def test_auth_error_replaces_the_badge_with_a_banner():
    out = text_of(render_markup(fixture("auth_error")))

    assert "Rivian login needed" in out
    assert 'class="rv-badge' not in out


def test_waiting():
    assert "Waiting for first update" in render_markup(fixture("waiting"))


def test_minimal_payload_shows_dashes_and_default_name():
    out = text_of(render_markup(fixture("minimal")))

    assert "Rivian" in out
    assert "—" in out
    assert 'class="rv-bar"' not in out  # no battery bar without a charge level


@pytest.mark.parametrize(("device", "classes"), [("og", "screen--og"), ("x", "screen--v2")])
def test_page_wraps_markup_in_trmnl_screen_classes(device, classes):
    page = render_page(fixture("charging"), device)

    assert f'class="screen {classes}' in page
    assert "https://trmnl.com/css/latest/plugins.css" in page
    assert "CHARGING" in page


def test_write_previews_creates_one_file_per_device(tmp_path):
    paths = write_previews(fixture("charging"), "charging", tmp_path)

    assert [p.name for p in paths] == ["charging-og.html", "charging-x.html"]
    assert all(Path(p).read_text().startswith("<!doctype html>") for p in paths)


def test_footer_text_never_wraps():
    assert ".rv-foot span { white-space: nowrap; }" in render_markup(fixture("parked_stale"))


@pytest.mark.parametrize(
    ("name", "classes"),
    [
        ("Pisgah", "rv-name"),
        ("Electric Mayhem", "rv-name rv-name--m"),
        ("The Great Blue Ridge Wanderer", "rv-name rv-name--l"),
    ],
)
def test_longer_names_get_smaller_text_instead_of_being_clipped(name, classes):
    assert f'<div class="{classes}">{name}</div>' in render_markup({"v": 1, "name": name})


def test_open_closures_stand_out():
    out = render_markup(fixture("parked_stale"))
    assert "Open: FL, Trunk" in out
    assert '<b class="rv-open">FL</b>' in out and '<b class="rv-open">Open</b>' in out
    assert "rv-open\">" not in render_markup(fixture("plugged_in"))


def test_battery_details_fill_the_space_when_not_charging():
    out = text_of(render_markup(fixture("plugged_in")))
    assert "310 mi at 100% · 64 kWh left · 3.4 mi/kWh" in out
    assert "kWh left" not in render_markup(fixture("charging"))


WEEK = {"days": [{"d": "T"}] + [{"d": "F", "mi": 0, "h": 0}] * 5 + [{"d": "W", "mi": 23, "h": 100}]}


def test_week_chart_appears_once_with_or_without_a_map():
    for extra in ({}, {"map_url": "https://example.com/m.png"}):
        out = render_markup({"v": 1, "week": WEEK} | extra)
        assert out.count('class="rv-week"') == 1
        assert "<span>—</span>" in out and "<span>0</span>" in out and 'style="height: 100%"' in out
    assert 'class="rv-week"' not in render_markup({"v": 1})


def test_software_update_note():
    assert "Software update 2026.50.0 available" in render_markup({"v": 1, "update": "2026.50.0"})
    assert "Software update" not in render_markup({"v": 1})


def test_drive_stats_sleep_state_and_rivian_pictures():
    out = render_markup(
        fixture("plugged_in")
        | {"parked": "20 h", "idle_loss": "−1.2% in 14 h", "last_drive": {"mi": 8, "at": "Tue 11:05 PM"}}
        | {"measured": True, "image_view": "side-charging"}
    )
    for text in ("Parked 20 h · −1.2% in 14 h", "Last drive 8 mi · Tue 11:05 PM", ">Asleep<", "30-day avg", "rv-view--side-charging"):
        assert text in out
    assert ">Awake<" in render_markup({"v": 1, "asleep": False})
    assert "Asleep" not in render_markup({"v": 1}) and "Awake" not in render_markup({"v": 1})
