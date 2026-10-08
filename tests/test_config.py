from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rivian_trmnl.config import ConfigError, VehicleConfig, load_config

VALID = """\
timezone: America/New_York
image_base_url: https://example.com/images/
mapbox_token: pk.file
vehicles:
  - vin: " testvin0000000001 "
    webhook_url: https://usetrmnl.com/api/custom_plugins/abc
    trim: QUAD-MOTOR
"""


def write(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return path


def test_loads_valid_config_with_defaults(tmp_path):
    cfg = load_config(write(tmp_path, VALID), env={})

    assert cfg.timezone == ZoneInfo("America/New_York")
    assert cfg.image_base_url == "https://example.com/images"
    assert cfg.poll_interval_minutes == 30
    assert cfg.stale_threshold_minutes == 120
    assert cfg.mapbox_token == "pk.file"
    assert cfg.vehicles == (
        VehicleConfig(
            vin="TESTVIN0000000001",
            webhook_url="https://usetrmnl.com/api/custom_plugins/abc",
            trim="QUAD-MOTOR",
        ),
    )


def test_env_mapbox_token_overrides_file(tmp_path):
    cfg = load_config(write(tmp_path, VALID), env={"MAPBOX_TOKEN": "pk.env"})

    assert cfg.mapbox_token == "pk.env"


def test_blank_trim_and_token_become_none(tmp_path):
    text = VALID.replace("mapbox_token: pk.file", "mapbox_token:").replace("trim: QUAD-MOTOR", "trim:")

    cfg = load_config(write(tmp_path, text), env={})

    assert cfg.mapbox_token is None
    assert cfg.vehicles[0].trim is None


def test_missing_file_explains_how_to_create_it(tmp_path):
    with pytest.raises(ConfigError, match="config.example.yaml"):
        load_config(tmp_path / "config.yaml", env={})


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("America/New_York", "Mars/Olympus", "timezone"),
        ("timezone: America/New_York", "timezone:", "timezone is required"),
        ("https://example.com/images/", "http://example.com/images", "image_base_url"),
        ("https://usetrmnl.com/api/custom_plugins/abc", "http://usetrmnl.com/x", "webhook_url"),
        ('vin: " testvin0000000001 "', "vin:", "needs vin"),
    ],
)
def test_rejects_invalid_values(tmp_path, old, new, match):
    with pytest.raises(ConfigError, match=match):
        load_config(write(tmp_path, VALID.replace(old, new)), env={})


@pytest.mark.parametrize("value", ["0", "-5", "true", '"30"'])
def test_rejects_non_positive_or_non_integer_interval(tmp_path, value):
    text = VALID + f"poll_interval_minutes: {value}\n"

    with pytest.raises(ConfigError, match="poll_interval_minutes"):
        load_config(write(tmp_path, text), env={})


def test_requires_at_least_one_vehicle(tmp_path):
    text = VALID.split("vehicles:")[0] + "vehicles: []\n"

    with pytest.raises(ConfigError, match="at least one vehicle"):
        load_config(write(tmp_path, text), env={})


def test_example_config_parses():
    example = Path(__file__).parent.parent / "config.example.yaml"

    cfg = load_config(example, env={})
    assert cfg.vehicles[0].vin == "<VIN>"


def test_webhook_trailing_slash_is_removed(tmp_path):
    text = VALID.replace("custom_plugins/abc", "custom_plugins/abc/")

    cfg = load_config(write(tmp_path, text), env={})

    assert cfg.vehicles[0].webhook_url == "https://usetrmnl.com/api/custom_plugins/abc"
