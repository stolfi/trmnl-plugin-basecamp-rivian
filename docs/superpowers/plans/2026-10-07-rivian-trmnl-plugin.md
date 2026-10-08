# Rivian TRMNL Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A self-hosted Python service that reads Rivian vehicle status every 30 minutes and pushes a small JSON payload to a TRMNL private plugin, whose Liquid template renders it on TRMNL OG and TRMNL X.

**Architecture:** An async poll loop:
1. Reads Rivian's unofficial GraphQL API (`vehicleState` plus a Parallax websocket snapshot) through `rivian-python-client`.
2. Normalizes the result to a `VehicleSnapshot` in US units, derives the display state, miles today and location, and builds a ≤2 KB `merge_variables` payload.
3. POSTs it to one TRMNL webhook per vehicle.

The layout lives in `trmnl/full.liquid`, which is pasted into TRMNL's Markup Editor. Local state (session tokens, odometer baselines, geocode cache) lives in `data/`. Every network call is outbound.

**Tech Stack:**
- Python ≥ 3.12 (Docker image `python:3.13-slim`)
- `rivian-python-client` 2.1.0, `aiohttp` 3.14.3, `python-liquid` 2.3.4 (local template rendering), `PyYAML` 6.0.3, `tzdata` 2026.5
- `pytest` 9.1.1
- Docker Compose

**Spec:** `docs/superpowers/specs/2026-09-30-rivian-trmnl-plugin-design.md`

**How this plan was checked:** every file below was written and run in a scratch copy before this plan was saved: 167 tests passing on Python 3.14 against the pinned dependencies, plus headless-Chrome renders of the template compared against `mockups/`. The code blocks are those exact files. If a step's result differs from what the plan says, stop and investigate instead of editing the test to match.

### Spec amendments made while planning

These are already applied to the spec in the same commit as this plan:

1. **Staleness uses the time of the last successful Rivian fetch**, not the car's data timestamps. A sleeping car reports hours-old timestamps (the spike's did), which would have shown "Stale" all night. The offline pill is dropped.
2. **The payload key is `charge_limit`, not `limit`.** `limit` is a reserved word in Liquid expressions and breaks `{% if limit %}`.
3. **`odometer` is sent pre-formatted** (`"18,204"`). Liquid has no portable thousands-separator filter.
4. **`charging.added_mi` is estimated** as energy added (kWh) × the car's current mi/kWh (range ÷ (SoC × pack kWh)). Rivian reports kWh, not miles.
5. **TRMNL 4xx responses (other than 429) are not retried.** Retrying can't fix a rejected payload. Network errors and 5xx are retried once after 60 s.
6. **The TRMNL X renders markup at 1040×780 CSS pixels** (`screen--v2`), not its physical 1872×1404.
7. **Badges are text only, no emoji.** Emoji glyphs may not render on the device.
8. **Charging/driving verification is the last task, not the first.** It needs the car to be actively charging or driving, so it waits on real-world timing. Until then the provisional values live in named constants.

## Global Constraints

- Python `>=3.12`. Dependencies pinned exactly as in `requirements.txt`; `rivian-python-client==2.1.0` stays pinned (Rivian schema changes have broken releases before).
- All network traffic is outbound HTTPS. No listening ports.
- **Secrets never reach logs or committed files:**
  - The Rivian password is never stored.
  - `data/tokens.json` is mode `0600`.
  - Logs never contain session tokens, full webhook URLs (redact to the last 4 characters), the Mapbox token, GPS coordinates, or full VINs (mask to `…` + last 4).
- The `rivian` library logger is forced to `CRITICAL`, because it logs raw exceptions that include request headers.
- Units on screen: miles, °F, psi. Times are 12-hour (`7:42 AM`) in the configured `timezone`.
- Defaults: `poll_interval_minutes: 30`, `stale_threshold_minutes: 120`.
- **Payload:** `{"merge_variables": {...}}`, schema `v: 1`, encoded size ≤ **2048 bytes**. Keys with no value are omitted, never `null`.
- **Template:** TRMNL **Full** layout only. OG is 800×480 (`screen--og`, 1-bit); X is 1040×780 CSS px (`screen--v2`/`screen--lg`, 4-bit). Standard Liquid filters only (`default`, `join`). No Liquid reserved words as variable names.
- Fixtures and captures never contain a real VIN, vehicle id, driver name, or real coordinates. Use `TESTVIN0000000001` and `35.5951, -82.5515`.

## Review Focus

The five inputs most likely to hurt a real user that the spec implies but doesn't spell out, and the test that pins each:

1. **The Rivian library logs an exception containing session tokens.** Expected: the token never reaches the log. Pinned by `test_rivian_library_logger_is_silenced` (Task 11) and `test_describe_error_ignores_headers_and_bodies` (Task 7).
2. **The car sleeps all night, so Rivian's timestamps are hours old, but polling works.** Expected: no "Stale" pill. Pinned by `test_sleeping_car_with_old_data_timestamps_is_not_stale` (Task 9).
3. **A Parallax topic never arrives** (a field the car doesn't have, or a quiet websocket). Expected: the poll waits at most 15 s and uses what it got. Pinned by `test_parallax_wait_is_bounded_when_topics_never_arrive` (Task 7).
4. **A VIN typed in lowercase or with spaces, or one not on the account.** Expected: the VIN is normalized; an unknown VIN gets a "Waiting" screen while other vehicles keep updating. Pinned by `test_loads_valid_config_with_defaults` (Task 1) and `test_vin_not_on_account_gets_a_waiting_payload_and_others_still_update` (Task 9).
5. **Webhook URL or Mapbox token leaking through error messages.** Expected: never logged. Pinned by `test_logs_never_contain_the_full_webhook_url` (Task 8) and `test_reverse_geocode_error_hides_the_url_and_token` (Task 4).

## File Map

| File | Responsibility | Task |
|---|---|---|
| `pyproject.toml`, `requirements*.txt`, `.gitignore`, `config.example.yaml` | project setup | 1 |
| `rivian_trmnl/config.py` | load and validate `config.yaml` | 1 |
| `rivian_trmnl/snapshot.py` | `RawVehicleData`, `VehicleSnapshot`, raw → US units | 2 |
| `rivian_trmnl/derive.py` | display state, miles-today rollover, ranges, formatting | 3 |
| `rivian_trmnl/location.py` | parked tracking, Mapbox geocode, static map URL | 4 |
| `rivian_trmnl/payload.py` | snapshot + context → `merge_variables` | 5 |
| `rivian_trmnl/store.py` | `data/tokens.json`, `data/state.json` | 6 |
| `rivian_trmnl/rivian_source.py` | Rivian login, `vehicleState` with field bisection, Parallax snapshot, safe errors | 7 |
| `rivian_trmnl/trmnl.py` | webhook push with retry policy | 8 |
| `rivian_trmnl/app.py` | the poll cycle and loop | 9 |
| `trmnl/full.liquid`, `rivian_trmnl/preview.py` | the TRMNL template, local HTML preview | 10 |
| `rivian_trmnl/capture.py`, `rivian_trmnl/__main__.py` | redacted captures, CLI | 11 |
| `Dockerfile`, `docker-compose.yaml`, `.dockerignore`, `README.md` | deployment and docs | 12 |
| constants in `snapshot.py`/`derive.py`, new fixtures | confirmed against real captures | 13 |

Tests live in `tests/` (one `test_<module>.py` per module). Shared test doubles are in `tests/fakes.py`; example payloads in `tests/fixtures/payloads/`; raw Rivian data in `tests/fixtures/raw/`.

---

### Task 1: Project scaffold and configuration

**Files:**
- Create: `pyproject.toml`, `requirements.txt`, `requirements-dev.txt`, `config.example.yaml`, `rivian_trmnl/__init__.py`, `rivian_trmnl/config.py`
- Modify: `.gitignore`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `ConfigError(Exception)`
  - `VehicleConfig(vin: str, webhook_url: str, trim: str | None = None)` (frozen)
  - `Config(timezone: ZoneInfo, image_base_url: str, vehicles: tuple[VehicleConfig, ...], poll_interval_minutes: int = 30, stale_threshold_minutes: int = 120, mapbox_token: str | None = None)` (frozen)
  - `load_config(path: Path, env: Mapping[str, str] = os.environ) -> Config`

- [ ] **Step 1: Create the project files**

`pyproject.toml`:

```toml
[project]
name = "rivian-trmnl"
version = "0.1.0"
requires-python = ">=3.12"

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
```

`requirements.txt`:

```text
rivian-python-client==2.1.0
aiohttp==3.14.3
python-liquid==2.3.4
PyYAML==6.0.3
tzdata==2026.5
```

`requirements-dev.txt`:

```text
-r requirements.txt
pytest==9.1.1
```

`rivian_trmnl/__init__.py`:

```python
"""Rivian vehicle status for TRMNL e-ink displays."""
```

`config.example.yaml`:

```yaml
# Copy to config.yaml and fill in. config.yaml is gitignored.

# IANA time zone for "Updated" times, "Full by", and the miles-today rollover.
timezone: America/New_York

poll_interval_minutes: 30
stale_threshold_minutes: 120

# Mapbox public token with Geocoding + Static Images scopes (or set MAPBOX_TOKEN).
# Leave empty to show Rivian's saved-place name only, with no city line and no map.
mapbox_token:

# Public https URL of the folder holding r1t.png, r1s.png, r2.png, r3.png.
# TRMNL's servers fetch the images from here.
image_base_url: https://raw.githubusercontent.com/<user>/<repo>/main/images

# One entry per TRMNL private plugin (webhook strategy). Run `login` to list your VINs.
vehicles:
  - vin: <VIN>
    webhook_url: https://usetrmnl.com/api/custom_plugins/<plugin-uuid>
    trim:            # optional subtitle text, e.g. QUAD-MOTOR
```

Append to `.gitignore` (it already lists `spike/`, `.superpowers/`, `.DS_Store`, `smartcar.yaml`):

```text
config.yaml
data/
preview/
.venv/
__pycache__/
.pytest_cache/
```

Create the virtual environment:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
```

- [ ] **Step 2: Write the failing tests**

`tests/test_config.py`:

```python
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
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_config.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.config'`

- [ ] **Step 4: Implement**

`rivian_trmnl/config.py`:

```python
"""Load and validate config.yaml."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml


class ConfigError(Exception):
    """config.yaml is missing or invalid. The message is shown to the user."""


@dataclass(frozen=True)
class VehicleConfig:
    vin: str
    webhook_url: str
    trim: str | None = None


@dataclass(frozen=True)
class Config:
    timezone: ZoneInfo
    image_base_url: str
    vehicles: tuple[VehicleConfig, ...]
    poll_interval_minutes: int = 30
    stale_threshold_minutes: int = 120
    mapbox_token: str | None = None


def load_config(path: Path, env: Mapping[str, str] = os.environ) -> Config:
    try:
        raw = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise ConfigError(f"{path} not found; copy config.example.yaml to {path.name}") from None
    except yaml.YAMLError as ex:
        raise ConfigError(f"{path} is not valid YAML: {ex}") from None
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a YAML mapping")

    tz_name = raw.get("timezone")
    if not tz_name:
        raise ConfigError("timezone is required, e.g. America/New_York")
    try:
        timezone = ZoneInfo(str(tz_name))
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"timezone {tz_name!r} is not a valid IANA time zone") from None

    image_base_url = str(raw.get("image_base_url") or "").rstrip("/")
    if not image_base_url.startswith("https://"):
        raise ConfigError("image_base_url must be an https:// URL that TRMNL can reach")

    vehicles = []
    for i, entry in enumerate(raw.get("vehicles") or []):
        if not isinstance(entry, dict) or not entry.get("vin") or not entry.get("webhook_url"):
            raise ConfigError(f"vehicles[{i}] needs vin and webhook_url")
        webhook_url = str(entry["webhook_url"]).strip()
        if not webhook_url.startswith("https://"):
            raise ConfigError(f"vehicles[{i}].webhook_url must start with https://")
        vehicles.append(
            VehicleConfig(
                vin=str(entry["vin"]).strip().upper(),
                webhook_url=webhook_url,
                trim=str(entry["trim"]).strip() if entry.get("trim") else None,
            )
        )
    if not vehicles:
        raise ConfigError("vehicles must list at least one vehicle")

    return Config(
        timezone=timezone,
        image_base_url=image_base_url,
        vehicles=tuple(vehicles),
        poll_interval_minutes=_positive_int(raw, "poll_interval_minutes", 30),
        stale_threshold_minutes=_positive_int(raw, "stale_threshold_minutes", 120),
        mapbox_token=env.get("MAPBOX_TOKEN") or raw.get("mapbox_token") or None,
    )


def _positive_int(raw: dict, key: str, default: int) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigError(f"{key} must be a positive whole number of minutes")
    return value
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_config.py -v`
Expected: 15 passed

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml requirements.txt requirements-dev.txt config.example.yaml .gitignore rivian_trmnl/__init__.py rivian_trmnl/config.py tests/test_config.py
git commit -m "Add project scaffold and config loading"
```

---

### Task 2: Vehicle snapshot and unit conversion

**Files:**
- Create: `rivian_trmnl/snapshot.py`, `tests/fixtures/raw/r2_plugged_in.json`
- Test: `tests/test_snapshot.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `RawVehicleData(vehicle: dict, state: dict = {}, parallax: dict[str, dict] = {})` with `from_dict`/`to_dict`.
    - `vehicle` is a user-info `vehicles[]` entry: `id`, `vin`, `name`, `vehicle.model`, `vehicle.modelYear`.
    - `state` maps a `vehicleState` field to `{timeStamp, value}` or `None`.
    - `parallax` maps a topic to its decoded dict.
  - `VehicleSnapshot` dataclass, all fields optional except `vin`:
    - identity: `name`, `model`, `year`
    - battery and range: `soc_pct`, `range_mi`, `charge_limit_pct`, `pack_kwh`, `odometer_mi`
    - charging: `charger_state`, `plugged_in`, `charging_display_status`, `charge_power_kw`, `energy_added_kwh`, `time_to_full_min`
    - locks: `locked`, `unlocked: list[str]`
    - cabin and tires: `cabin_f`, `preconditioning`, `tire_psi: dict[str, int]`, `tire_status: dict[str, str]` (keys `fl` `fr` `rl` `rr`)
    - location and power: `lat`, `lng`, `place_name`, `power_state`, `gear`, `online`
    - `to_dict()`, and `from_dict()`, which ignores unknown keys.
  - `build_snapshot(raw: RawVehicleData) -> VehicleSnapshot`
  - Constants: `LOCK_NAMES`, `PLUG_CONNECTED`, `NO_PLACE_VALUES`.

The fixture is real data from the spike R2 (plugged in, asleep, at its 70% limit), with VIN, vehicle id, name and coordinates replaced.

- [ ] **Step 1: Add the fixture**

`tests/fixtures/raw/r2_plugged_in.json`:

```json
{
  "vehicle": {
    "id": "01-0000000001",
    "vin": "TESTVIN0000000001",
    "name": "Test R2",
    "vehicle": {
      "model": "R2",
      "modelYear": 2027
    }
  },
  "state": {
    "batteryLevel": {
      "timeStamp": "2026-09-30T19:39:22.422Z",
      "value": 69.70000457763672
    },
    "distanceToEmpty": {
      "timeStamp": "2026-09-30T19:28:38.830Z",
      "value": 350
    },
    "batteryLimit": {
      "timeStamp": "2026-09-26T14:40:50.910Z",
      "value": 70
    },
    "chargerState": {
      "timeStamp": "2026-09-30T19:28:37.178Z",
      "value": "charging_ready"
    },
    "timeToEndOfCharge": {
      "timeStamp": "2026-09-30T19:28:42.031Z",
      "value": 0
    },
    "vehicleMileage": {
      "timeStamp": "2026-09-30T01:16:27.075Z",
      "value": 614000
    },
    "geoLocation": {
      "timeStamp": "2026-09-30T23:00:38.551Z",
      "value": "HOME"
    },
    "gearStatus": null,
    "cloudConnection": {
      "isOnline": false,
      "lastSync": "2026-09-30T19:45:40.940Z"
    }
  },
  "parallax": {
    "body.closures.states": {
      "closureFrunkClosed": "closed",
      "closureLiftgateClosed": "closed",
      "doorFrontLeftClosed": "closed",
      "doorFrontRightClosed": "closed",
      "doorRearLeftClosed": "closed",
      "doorRearRightClosed": "closed"
    },
    "body.locks.states": {
      "closureFrunkLocked": "locked",
      "closureLiftgateLocked": "locked",
      "doorFrontLeftLocked": "locked",
      "doorFrontRightLocked": "locked",
      "doorRearLeftLocked": "locked",
      "doorRearRightLocked": "locked"
    },
    "charging.session.status": {
      "displayStatus": 1,
      "plugConnectionStatus": 1
    },
    "charging.session.time_estimation": {},
    "comfort.cabin.cabin_preconditioning_status": {
      "cabinPreconditioningStatus": "off"
    },
    "comfort.cabin.cabin_temperatures": {
      "cabinClimateInteriorTemperature": 35.9
    },
    "comfort.cabin.defrost_defog_status": {
      "defrostDefogStatus": "Off"
    },
    "dynamics.tires.state": {
      "tirePressureFrontLeft": 2.42,
      "tirePressureFrontRight": 2.5,
      "tirePressureRearLeft": 2.5,
      "tirePressureRearRight": 2.55,
      "tirePressureStatusFrontLeft": "OK",
      "tirePressureStatusFrontRight": "OK",
      "tirePressureStatusRearLeft": "OK",
      "tirePressureStatusRearRight": "OK"
    },
    "dynamics.vehicle.gnss": {
      "gnssAltitude": 600.0,
      "gnssLocation": {
        "latitude": 35.5951,
        "longitude": -82.5515,
        "timeStamp": "2026-09-30T23:01:39.063790+0000"
      }
    },
    "dynamics.vehicle.odometer": {
      "vehicleMileage": 614000
    },
    "energy.high_voltage.battery_state": {
      "packEnergyKwh": 91.36,
      "soc": 69.7
    },
    "energy_edge_compute.graphs.charge_session_breakdown": {},
    "energy_edge_compute.graphs.charging_graph_global": {},
    "vehicle.power.state": {
      "powerState": "sleep"
    }
  }
}
```

- [ ] **Step 2: Write the failing tests**

`tests/test_snapshot.py`:

```python
import copy
import json
from pathlib import Path

import pytest

from rivian_trmnl.snapshot import RawVehicleData, VehicleSnapshot, build_snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "raw"


def load_raw(name: str) -> RawVehicleData:
    return RawVehicleData.from_dict(json.loads((FIXTURES / f"{name}.json").read_text()))


def test_r2_plugged_in_fixture_maps_to_us_units():
    snap = build_snapshot(load_raw("r2_plugged_in"))

    assert snap.vin == "TESTVIN0000000001"
    assert snap.name == "Test R2"
    assert (snap.model, snap.year) == ("R2", 2027)
    assert snap.soc_pct == 70  # Parallax soc 69.7
    assert snap.range_mi == 217  # 350 km
    assert snap.charge_limit_pct == 70
    assert snap.pack_kwh == 91.36
    assert snap.odometer_mi == 381.5  # 614000 m
    assert snap.charger_state == "charging_ready"
    assert snap.plugged_in is True
    assert snap.charge_power_kw is None
    assert snap.time_to_full_min is None  # timeToEndOfCharge 0 means not charging
    assert snap.locked is True
    assert snap.unlocked == []
    assert snap.cabin_f == 97  # 35.9 C
    assert snap.preconditioning == "off"
    assert snap.tire_psi == {"fl": 35, "fr": 36, "rl": 36, "rr": 37}
    assert snap.tire_status == {"fl": "OK", "fr": "OK", "rl": "OK", "rr": "OK"}
    assert (snap.lat, snap.lng) == (35.5951, -82.5515)
    assert snap.place_name == "Home"
    assert snap.power_state == "sleep"
    assert snap.gear is None
    assert snap.online is False


def test_parallax_values_win_over_vehicle_state():
    raw = load_raw("r2_plugged_in")
    raw.state["batteryLevel"]["value"] = 10.0
    raw.state["vehicleMileage"]["value"] = 1.0

    snap = build_snapshot(raw)

    assert snap.soc_pct == 70
    assert snap.odometer_mi == 381.5


def test_vehicle_state_is_the_fallback_when_parallax_is_missing():
    raw = load_raw("r2_plugged_in")
    raw.parallax = {}

    snap = build_snapshot(raw)

    assert snap.soc_pct == 70  # batteryLevel 69.7
    assert snap.odometer_mi == 381.5
    assert snap.locked is None
    assert snap.tire_psi == {}
    assert snap.lat is None


def test_empty_raw_data_yields_an_all_unknown_snapshot():
    snap = build_snapshot(RawVehicleData(vehicle={"vin": "V"}))

    assert snap == VehicleSnapshot(vin="V")


def test_unlocked_closures_are_listed_in_display_order():
    raw = load_raw("r2_plugged_in")
    raw.parallax["body.locks.states"].update(
        {"closureLiftgateLocked": "unlocked", "doorFrontLeftLocked": "unlocked", "mysteryLocked": "unlocked"}
    )

    snap = build_snapshot(raw)

    assert snap.locked is False
    assert snap.unlocked == ["Front left door", "Liftgate", "mysteryLocked"]


@pytest.mark.parametrize("value", ["UNKNOWN", "", None])
def test_no_saved_place_means_no_place_name(value):
    raw = load_raw("r2_plugged_in")
    raw.state["geoLocation"]["value"] = value

    assert build_snapshot(raw).place_name is None


def test_charging_values_come_from_parallax_breakdown_and_estimate():
    raw = load_raw("r2_plugged_in")
    raw.parallax["energy_edge_compute.graphs.charge_session_breakdown"] = {"power": 11.5, "totalChargedEnergy": 12.0}
    raw.parallax["charging.session.time_estimation"] = {"timeToEndOfCharge": 95}

    snap = build_snapshot(raw)

    assert snap.charge_power_kw == 11.5
    assert snap.energy_added_kwh == 12.0
    assert snap.time_to_full_min == 95


def test_snapshot_round_trips_through_dict_and_ignores_unknown_keys():
    snap = build_snapshot(load_raw("r2_plugged_in"))
    data = copy.deepcopy(snap.to_dict())
    data["field_from_a_newer_version"] = 1

    assert VehicleSnapshot.from_dict(data) == snap
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_snapshot.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.snapshot'`

- [ ] **Step 4: Implement**

`rivian_trmnl/snapshot.py`:

```python
"""Normalize raw Rivian data into a VehicleSnapshot in US units."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

KM_TO_MI = 0.621371
METRES_PER_MILE = 1609.344
BAR_TO_PSI = 14.5038

# Provisional: plugConnectionStatus was 1 while plugged in during the spike.
# Confirmed or corrected from a real capture in the live-verification task.
PLUG_CONNECTED = 1

# geoLocation values that mean "not at a saved place". Provisional.
NO_PLACE_VALUES = {"", "UNKNOWN", "NONE", "NULL"}

TIRES = {"fl": "FrontLeft", "fr": "FrontRight", "rl": "RearLeft", "rr": "RearRight"}

# Parallax lock keys -> short display names, in display order.
LOCK_NAMES = {
    "doorFrontLeftLocked": "Front left door",
    "doorFrontRightLocked": "Front right door",
    "doorRearLeftLocked": "Rear left door",
    "doorRearRightLocked": "Rear right door",
    "closureFrunkLocked": "Frunk",
    "closureLiftgateLocked": "Liftgate",
    "closureTailgateLocked": "Tailgate",
    "closureTonneauLocked": "Tonneau",
    "closureSideBinLeftLocked": "Left gear tunnel",
    "closureSideBinRightLocked": "Right gear tunnel",
}


@dataclass
class RawVehicleData:
    """What the Rivian source returns for one vehicle, before normalization."""

    vehicle: dict[str, Any]  # user-info vehicles[] entry: id, vin, name, vehicle{model, modelYear}
    state: dict[str, Any] = field(default_factory=dict)  # vehicleState: field -> {timeStamp, value} | None
    parallax: dict[str, dict[str, Any]] = field(default_factory=dict)  # topic -> decoded fields

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RawVehicleData:
        return cls(
            vehicle=data["vehicle"],
            state=data.get("state") or {},
            parallax=data.get("parallax") or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VehicleSnapshot:
    vin: str
    name: str | None = None
    model: str | None = None
    year: int | None = None
    soc_pct: int | None = None
    range_mi: int | None = None
    charge_limit_pct: int | None = None
    pack_kwh: float | None = None
    odometer_mi: float | None = None
    charger_state: str | None = None
    plugged_in: bool | None = None
    charging_display_status: int | None = None
    charge_power_kw: float | None = None
    energy_added_kwh: float | None = None
    time_to_full_min: int | None = None
    locked: bool | None = None
    unlocked: list[str] = field(default_factory=list)
    cabin_f: int | None = None
    preconditioning: str | None = None
    tire_psi: dict[str, int] = field(default_factory=dict)
    tire_status: dict[str, str] = field(default_factory=dict)
    lat: float | None = None
    lng: float | None = None
    place_name: str | None = None
    power_state: str | None = None
    gear: str | None = None
    online: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VehicleSnapshot:
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})


def build_snapshot(raw: RawVehicleData) -> VehicleSnapshot:
    """Merge vehicleState and Parallax into one snapshot. Parallax wins when both have a value."""
    st, px = raw.state, raw.parallax
    info = raw.vehicle.get("vehicle") or {}

    battery = px.get("energy.high_voltage.battery_state") or {}
    charging = px.get("charging.session.status") or {}
    breakdown = px.get("energy_edge_compute.graphs.charge_session_breakdown") or {}
    estimate = px.get("charging.session.time_estimation") or {}
    locks = px.get("body.locks.states") or {}
    tires = px.get("dynamics.tires.state") or {}
    gnss = (px.get("dynamics.vehicle.gnss") or {}).get("gnssLocation") or {}
    cloud = st.get("cloudConnection") or {}

    soc = _first(battery.get("soc"), _value(st, "batteryLevel"))
    range_km = _value(st, "distanceToEmpty")
    odometer_m = _first(
        (px.get("dynamics.vehicle.odometer") or {}).get("vehicleMileage"),
        _value(st, "vehicleMileage"),
    )
    cabin_c = (px.get("comfort.cabin.cabin_temperatures") or {}).get("cabinClimateInteriorTemperature")
    plug = charging.get("plugConnectionStatus")
    time_to_full = _first(estimate.get("timeToEndOfCharge"), _value(st, "timeToEndOfCharge"))
    place = _value(st, "geoLocation")

    return VehicleSnapshot(
        vin=raw.vehicle.get("vin", ""),
        name=raw.vehicle.get("name") or None,
        model=info.get("model"),
        year=info.get("modelYear"),
        soc_pct=_round(soc),
        range_mi=_round(range_km * KM_TO_MI) if range_km is not None else None,
        charge_limit_pct=_round(_value(st, "batteryLimit")),
        pack_kwh=battery.get("packEnergyKwh"),
        odometer_mi=round(odometer_m / METRES_PER_MILE, 1) if odometer_m is not None else None,
        charger_state=_value(st, "chargerState"),
        plugged_in=(plug == PLUG_CONNECTED) if plug is not None else None,
        charging_display_status=charging.get("displayStatus"),
        charge_power_kw=breakdown.get("power"),
        energy_added_kwh=breakdown.get("totalChargedEnergy"),
        time_to_full_min=_round(time_to_full) if time_to_full else None,
        locked=all(v == "locked" for v in locks.values()) if locks else None,
        unlocked=[LOCK_NAMES.get(k, k) for k in _lock_order(locks) if locks[k] != "locked"],
        cabin_f=_round(cabin_c * 9 / 5 + 32) if cabin_c is not None else None,
        preconditioning=(px.get("comfort.cabin.cabin_preconditioning_status") or {}).get(
            "cabinPreconditioningStatus"
        ),
        tire_psi={
            short: _round(tires[f"tirePressure{long}"] * BAR_TO_PSI)
            for short, long in TIRES.items()
            if tires.get(f"tirePressure{long}") is not None
        },
        tire_status={
            short: tires[f"tirePressureStatus{long}"]
            for short, long in TIRES.items()
            if tires.get(f"tirePressureStatus{long}") is not None
        },
        lat=gnss.get("latitude"),
        lng=gnss.get("longitude"),
        place_name=str(place).title() if place and str(place).upper() not in NO_PLACE_VALUES else None,
        power_state=(px.get("vehicle.power.state") or {}).get("powerState"),
        gear=_value(st, "gearStatus"),
        online=cloud.get("isOnline"),
    )


def _value(state: dict[str, Any], key: str) -> Any:
    entry = state.get(key)
    return entry.get("value") if isinstance(entry, dict) else None


def _first(*values: Any) -> Any:
    return next((v for v in values if v is not None), None)


def _round(value: Any) -> int | None:
    return None if value is None else int(round(float(value)))


def _lock_order(locks: dict[str, str]) -> list[str]:
    known = [k for k in LOCK_NAMES if k in locks]
    return known + sorted(k for k in locks if k not in LOCK_NAMES)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_snapshot.py -v`
Expected: 10 passed

- [ ] **Step 6: Commit**

```bash
git add rivian_trmnl/snapshot.py tests/test_snapshot.py tests/fixtures/raw/r2_plugged_in.json
git commit -m "Normalize raw Rivian data into a US-unit vehicle snapshot"
```

---

### Task 3: Display state, miles today, and formatting

**Files:**
- Create: `rivian_trmnl/derive.py`
- Test: `tests/test_derive.py`

**Interfaces:**
- Consumes: `VehicleSnapshot` (Task 2).
- Produces:
  - Constants `DRIVING`, `CHARGING`, `PLUGGED_IN`, `PARKED` (strings), and `display_state(snap) -> str`.
  - `Mileage(day: date, baseline_mi: float, yesterday_mi: float | None = None)` with `today_mi(odometer_mi) -> float`, `to_dict()`, `from_dict()`.
  - `roll_mileage(prev: Mileage | None, odometer_mi: float, today: date) -> Mileage`
  - `local_date(moment: datetime, tz) -> date`
  - `range_at(range_mi, soc_pct, target_pct) -> int | None`
  - `miles_per_kwh(snap) -> float | None`
  - `format_clock(moment, tz) -> str` (`"7:42 AM"`), `format_duration(timedelta) -> str` (`"35 min"`, `"5 h"`, `"3 d"`), `format_miles(float) -> str` (`"18,204"`)
  - Provisional constants confirmed in Task 13: `DRIVING_GEARS`, `DRIVING_POWER_STATES`, `CHARGING_CHARGER_STATES`, `PLUGGED_CHARGER_STATES`.

- [ ] **Step 1: Write the failing tests**

`tests/test_derive.py`:

```python
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from rivian_trmnl.derive import (
    CHARGING,
    DRIVING,
    PARKED,
    PLUGGED_IN,
    Mileage,
    display_state,
    format_clock,
    format_duration,
    format_miles,
    local_date,
    miles_per_kwh,
    range_at,
    roll_mileage,
)
from rivian_trmnl.snapshot import VehicleSnapshot

NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"gear": "drive", "charger_state": "charging_active"}, DRIVING),
        ({"power_state": "go"}, DRIVING),
        ({"charger_state": "charging_active"}, CHARGING),
        ({"charge_power_kw": 7.2, "plugged_in": True}, CHARGING),
        ({"plugged_in": True, "charger_state": "charging_ready"}, PLUGGED_IN),
        ({"plugged_in": None, "charger_state": "charging_complete"}, PLUGGED_IN),
        ({"plugged_in": False, "charger_state": "charging_ready"}, PARKED),
        ({"power_state": "sleep"}, PARKED),
        ({}, PARKED),
    ],
)
def test_display_state(fields, expected):
    assert display_state(VehicleSnapshot(vin="V", **fields)) == expected


D = date(2026, 10, 7)


def test_first_reading_sets_the_baseline():
    assert roll_mileage(None, 1000.0, D) == Mileage(D, 1000.0)


def test_same_day_keeps_the_baseline():
    prev = Mileage(D, 1000.0, 12.0)

    rolled = roll_mileage(prev, 1023.4, D)

    assert rolled is prev
    assert rolled.today_mi(1023.4) == pytest.approx(23.4)


def test_next_day_records_yesterday_and_rebases():
    rolled = roll_mileage(Mileage(D, 1000.0), 1031.0, D + timedelta(days=1))

    assert rolled == Mileage(D + timedelta(days=1), 1031.0, 31.0)


def test_gap_of_two_days_forgets_yesterday():
    rolled = roll_mileage(Mileage(D, 1000.0, 5.0), 1100.0, D + timedelta(days=2))

    assert rolled == Mileage(D + timedelta(days=2), 1100.0, None)


def test_odometer_going_backwards_rebases_without_negative_miles():
    rolled = roll_mileage(Mileage(D, 1000.0, 5.0), 990.0, D)

    assert rolled == Mileage(D, 990.0, 5.0)
    assert rolled.today_mi(990.0) == 0.0


def test_clock_going_backwards_starts_over():
    assert roll_mileage(Mileage(D, 1000.0, 5.0), 1001.0, D - timedelta(days=1)) == Mileage(
        D - timedelta(days=1), 1001.0
    )


def test_mileage_round_trips_through_dict():
    m = Mileage(D, 1000.5, None)

    assert Mileage.from_dict(m.to_dict()) == m


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2026, 3, 8, 4, 59, tzinfo=UTC), date(2026, 3, 7)),  # 23:59 EST
        (datetime(2026, 3, 8, 5, 0, tzinfo=UTC), date(2026, 3, 8)),  # 00:00 EST, DST starts later that night
        (datetime(2026, 11, 1, 3, 59, tzinfo=UTC), date(2026, 10, 31)),  # 23:59 EDT
        (datetime(2026, 11, 1, 4, 0, tzinfo=UTC), date(2026, 11, 1)),  # 00:00 EDT, DST ends later that night
    ],
)
def test_local_date_follows_the_configured_time_zone(utc, expected):
    assert local_date(utc, NY) == expected


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ((217, 70, 70), 217),
        ((217, 70, 100), 310),
        ((194, 62, 80), 250),
        ((None, 70, 100), None),
        ((217, 0, 100), None),
        ((217, None, 100), None),
        ((217, 70, None), None),
    ],
)
def test_range_at(args, expected):
    assert range_at(*args) == expected


def test_miles_per_kwh_needs_range_soc_and_pack_size():
    assert miles_per_kwh(VehicleSnapshot(vin="V", range_mi=217, soc_pct=70, pack_kwh=91.36)) == pytest.approx(3.393, abs=0.001)
    assert miles_per_kwh(VehicleSnapshot(vin="V", range_mi=217, soc_pct=70)) is None


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        (datetime(2026, 10, 7, 11, 42, tzinfo=UTC), "7:42 AM"),
        (datetime(2026, 10, 7, 4, 5, tzinfo=UTC), "12:05 AM"),
        (datetime(2026, 10, 7, 16, 0, tzinfo=UTC), "12:00 PM"),
        (datetime(2026, 10, 7, 23, 5, tzinfo=UTC), "7:05 PM"),
    ],
)
def test_format_clock(utc, expected):
    assert format_clock(utc, NY) == expected


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [
        (timedelta(seconds=-30), "0 min"),
        (timedelta(minutes=59, seconds=59), "59 min"),
        (timedelta(hours=1), "1 h"),
        (timedelta(hours=47, minutes=59), "47 h"),
        (timedelta(hours=48), "2 d"),
    ],
)
def test_format_duration(elapsed, expected):
    assert format_duration(elapsed) == expected


def test_format_miles_rounds_and_groups_thousands():
    assert format_miles(18204.4) == "18,204"
    assert format_miles(381.5) == "382"
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_derive.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.derive'`

- [ ] **Step 3: Implement**

`rivian_trmnl/derive.py`:

```python
"""Display state, miles-today rollover, derived ranges, and display formatting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .snapshot import VehicleSnapshot

DRIVING = "driving"
CHARGING = "charging"
PLUGGED_IN = "plugged_in"
PARKED = "parked"

# Provisional values, confirmed from real captures in the live-verification task.
DRIVING_GEARS = {"drive", "reverse", "d", "r"}
DRIVING_POWER_STATES = {"drive", "go"}
CHARGING_CHARGER_STATES = {"charging_active"}
PLUGGED_CHARGER_STATES = {
    "charging_active",
    "charging_complete",
    "charging_connecting",
    "charging_ready",
    "charging_user_stopped",
}


def display_state(snap: VehicleSnapshot) -> str:
    if (snap.gear or "").lower() in DRIVING_GEARS or (snap.power_state or "").lower() in DRIVING_POWER_STATES:
        return DRIVING
    if snap.charger_state in CHARGING_CHARGER_STATES or (snap.charge_power_kw or 0) > 0:
        return CHARGING
    if snap.plugged_in is True or (snap.plugged_in is None and snap.charger_state in PLUGGED_CHARGER_STATES):
        return PLUGGED_IN
    return PARKED


@dataclass(frozen=True)
class Mileage:
    """Odometer reading at the start of `day` (local), plus yesterday's total if known."""

    day: date
    baseline_mi: float
    yesterday_mi: float | None = None

    def today_mi(self, odometer_mi: float) -> float:
        return max(0.0, odometer_mi - self.baseline_mi)

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day.isoformat(), "baseline_mi": self.baseline_mi, "yesterday_mi": self.yesterday_mi}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Mileage:
        return cls(date.fromisoformat(data["day"]), data["baseline_mi"], data.get("yesterday_mi"))


def roll_mileage(prev: Mileage | None, odometer_mi: float, today: date) -> Mileage:
    """Advance the miles-today baseline. The first reading of a new local day becomes its baseline."""
    if prev is None or prev.day > today:
        return Mileage(today, odometer_mi)
    if prev.day == today:
        if odometer_mi < prev.baseline_mi:  # odometer cannot go backwards; rebase on bad data
            return Mileage(today, odometer_mi, prev.yesterday_mi)
        return prev
    if prev.day == today - timedelta(days=1):
        return Mileage(today, odometer_mi, max(0.0, odometer_mi - prev.baseline_mi))
    return Mileage(today, odometer_mi)  # gap of 2+ days: yesterday's total is unknown


def local_date(moment: datetime, tz: tzinfo) -> date:
    return moment.astimezone(tz).date()


def range_at(range_mi: int | None, soc_pct: int | None, target_pct: int | None) -> int | None:
    """Estimated range at another state of charge, scaled linearly from the current estimate."""
    if range_mi is None or not soc_pct or soc_pct <= 0 or target_pct is None:
        return None
    return round(range_mi / soc_pct * target_pct)


def miles_per_kwh(snap: VehicleSnapshot) -> float | None:
    if snap.range_mi is None or not snap.soc_pct or not snap.pack_kwh:
        return None
    return snap.range_mi / (snap.soc_pct / 100 * snap.pack_kwh)


def format_clock(moment: datetime, tz: tzinfo) -> str:
    local = moment.astimezone(tz)
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def format_duration(elapsed: timedelta) -> str:
    minutes = max(0, int(elapsed.total_seconds() // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h"
    return f"{hours // 24} d"


def format_miles(miles: float) -> str:
    return f"{round(miles):,}"
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_derive.py -v`
Expected: 38 passed

- [ ] **Step 5: Commit**

```bash
git add rivian_trmnl/derive.py tests/test_derive.py
git commit -m "Derive display state, miles today, ranges and display formats"
```

---

### Task 4: Location: parked time, Mapbox geocoding, static map

**Files:**
- Create: `rivian_trmnl/location.py`
- Test: `tests/test_location.py`

**Interfaces:**
- Consumes: nothing from earlier tasks.
- Produces:
  - `Parked(lat, lng, since: datetime)` and `Geo(lat, lng, place: str | None, city: str | None)`, both frozen with `to_dict`/`from_dict`.
  - `distance_m(lat1, lng1, lat2, lng2) -> float`, `MOVE_THRESHOLD_M = 100`
  - `track_parked(prev: Parked | None, lat, lng, now) -> Parked`
  - `needs_geocode(cached: Geo | None, lat, lng) -> bool`
  - `FetchJson = Callable[[str], Awaitable[dict]]`
  - `async reverse_geocode(lat, lng, token, fetch_json) -> Geo`, which raises `GeocodeError` (the message is only the exception class name)
  - `static_map_url(lat, lng, token) -> str`
  - `aiohttp_fetch_json(session) -> FetchJson`

Mapbox v6 reverse geocoding returns `features[0].properties.name` (street address), `.context.place.name` (city) and `.context.region.region_code` (state). Verified against Mapbox's API docs during planning.

- [ ] **Step 1: Write the failing tests**

`tests/test_location.py`:

```python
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_location.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.location'`

- [ ] **Step 3: Implement**

`rivian_trmnl/location.py`:

```python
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
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_location.py -v`
Expected: 10 passed

- [ ] **Step 5: Commit**

```bash
git add rivian_trmnl/location.py tests/test_location.py
git commit -m "Track parked time, reverse geocode with Mapbox, build static map URL"
```

---

### Task 5: TRMNL payload builder and example payloads

**Files:**
- Create: `rivian_trmnl/payload.py`, `tests/fixtures/payloads/{plugged_in,charging,parked_stale,driving,auth_error,waiting,minimal}.json`
- Test: `tests/test_payload.py`

**Interfaces:**
- Consumes: `VehicleConfig` (Task 1); `VehicleSnapshot`, `build_snapshot`, `RawVehicleData`, `LOCK_NAMES` (Task 2); `Mileage`, `display_state`, `range_at`, `miles_per_kwh`, `format_*` (Task 3); `Geo`, `Parked` (Task 4).
- Produces:
  - `Context(vehicle, image_base_url, tz, now, fetched_at, stale_after: timedelta, mileage=None, parked=None, geo=None, map_url=None, auth_error=False)` (frozen)
  - `build_payload(snap: VehicleSnapshot | None, ctx: Context) -> dict`
  - `encode(merge_variables) -> bytes`
  - `MAX_PAYLOAD_BYTES = 2048`, `SCHEMA_VERSION = 1`, `IMAGES`
- **Payload keys** (the contract with the template in Task 10):
  - always or status: `v`, `auth_error`, `waiting`, `stale`, `updated`
  - header: `state`, `name`, `subtitle`, `image_url`
  - battery: `soc`, `range_mi`, `charge_limit`, `range_at_limit_mi`, `range_at_100_mi`, `charging{kw, added_mi, full_by}`
  - panels: `today_mi`, `yesterday_mi`, `place`, `city`, `parked`, `map_url`, `cabin_f`, `precond`, `tires{psi[4], low[], ok}`
  - footer: `odometer`, `locked`, `unlocked`

`plugged_in.json` is the golden output of `build_payload` for the Task 2 fixture. The others are hand-written examples covering every state and banner; Task 10's template tests and the `preview` command use them.

- [ ] **Step 1: Add the payload fixtures**

`tests/fixtures/payloads/plugged_in.json`:

```json
{
  "v": 1,
  "state": "plugged_in",
  "name": "Test R2",
  "subtitle": "R2 · 2027",
  "image_url": "https://example.com/images/r2.png",
  "soc": 70,
  "range_mi": 217,
  "charge_limit": 70,
  "range_at_limit_mi": 217,
  "range_at_100_mi": 310,
  "today_mi": 12,
  "yesterday_mi": 12,
  "place": "Home",
  "city": "Asheville, NC",
  "parked": "3 h",
  "map_url": "https://example.com/map.png",
  "cabin_f": 97,
  "precond": "off",
  "tires": {
    "psi": [
      "35",
      "36",
      "36",
      "37"
    ],
    "ok": true
  },
  "odometer": "382",
  "locked": true,
  "updated": "7:05 PM"
}
```

`tests/fixtures/payloads/charging.json`:

```json
{
  "v": 1,
  "state": "charging",
  "name": "Blue Ridge",
  "subtitle": "R1T · QUAD-MOTOR · 2025",
  "image_url": "https://example.com/images/r1t.png",
  "soc": 62,
  "range_mi": 194,
  "charge_limit": 80,
  "range_at_limit_mi": 250,
  "range_at_100_mi": 313,
  "charging": {"kw": 11.5, "added_mi": 38, "full_by": "6:40 AM"},
  "today_mi": 23,
  "yesterday_mi": 31,
  "place": "Home",
  "city": "Asheville, NC",
  "parked": "2 h",
  "map_url": "https://example.com/map.png",
  "cabin_f": 68,
  "precond": "off",
  "tires": {"psi": ["48", "48", "47", "48"], "ok": true},
  "odometer": "18,204",
  "locked": true,
  "updated": "7:42 AM"
}
```

`tests/fixtures/payloads/parked_stale.json`:

```json
{
  "v": 1,
  "state": "parked",
  "name": "Pisgah",
  "subtitle": "R1S · 2024",
  "image_url": "https://example.com/images/r1s.png",
  "soc": 47,
  "range_mi": 152,
  "charge_limit": 85,
  "range_at_limit_mi": 275,
  "range_at_100_mi": 323,
  "today_mi": 0,
  "yesterday_mi": 22,
  "place": "1200 Main Street",
  "city": "Durham, NC",
  "parked": "5 h",
  "cabin_f": 74,
  "precond": "active",
  "tires": {"psi": ["42", "42", "33", "42"], "low": ["RL"], "ok": false},
  "odometer": "42,017",
  "locked": false,
  "unlocked": "Liftgate",
  "updated": "9:05 AM",
  "stale": true
}
```

`tests/fixtures/payloads/driving.json`:

```json
{
  "v": 1,
  "state": "driving",
  "name": "Electric Mayhem",
  "subtitle": "R2 · 2027",
  "image_url": "https://example.com/images/r2.png",
  "soc": 55,
  "range_mi": 171,
  "charge_limit": 80,
  "range_at_limit_mi": 249,
  "range_at_100_mi": 311,
  "today_mi": 14,
  "place": "Patton Avenue",
  "city": "Asheville, NC",
  "cabin_f": 70,
  "precond": "off",
  "tires": {"psi": ["36", "36", "37", "37"], "ok": true},
  "odometer": "396",
  "locked": true,
  "updated": "8:15 AM"
}
```

`tests/fixtures/payloads/auth_error.json`:

```json
{
  "v": 1,
  "auth_error": true,
  "state": "parked",
  "name": "Electric Mayhem",
  "subtitle": "R2 · 2027",
  "image_url": "https://example.com/images/r2.png",
  "soc": 70,
  "range_mi": 217,
  "charge_limit": 70,
  "odometer": "382",
  "locked": true,
  "updated": "7:05 PM",
  "stale": true
}
```

`tests/fixtures/payloads/waiting.json`:

```json
{"v": 1, "waiting": true}
```

`tests/fixtures/payloads/minimal.json`:

```json
{"v": 1, "state": "parked", "updated": "7:42 AM"}
```

- [ ] **Step 2: Write the failing tests**

`tests/test_payload.py`:

```python
import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from rivian_trmnl.config import VehicleConfig
from rivian_trmnl.derive import Mileage
from rivian_trmnl.location import Geo, Parked
from rivian_trmnl.payload import MAX_PAYLOAD_BYTES, Context, build_payload, encode
from rivian_trmnl.snapshot import LOCK_NAMES, RawVehicleData, VehicleSnapshot, build_snapshot

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 9, 30, 23, 5, tzinfo=UTC)


def snapshot_from_fixture() -> VehicleSnapshot:
    raw = json.loads((FIXTURES / "raw" / "r2_plugged_in.json").read_text())
    return build_snapshot(RawVehicleData.from_dict(raw))


def context(**overrides) -> Context:
    base = Context(
        vehicle=VehicleConfig("TESTVIN0000000001", "https://usetrmnl.com/api/custom_plugins/abc"),
        image_base_url="https://example.com/images",
        tz=ZoneInfo("America/New_York"),
        now=NOW,
        fetched_at=NOW,
        stale_after=timedelta(minutes=120),
        mileage=Mileage(date(2026, 9, 30), 370.0, 12.4),
        parked=Parked(35.5951, -82.5515, datetime(2026, 9, 30, 19, 30, tzinfo=UTC)),
        geo=Geo(35.5951, -82.5515, "12 Example Street", "Asheville, NC"),
        map_url="https://example.com/map.png",
    )
    return replace(base, **overrides)


def test_r2_plugged_in_matches_the_golden_payload():
    expected = json.loads((FIXTURES / "payloads" / "plugged_in.json").read_text())

    assert build_payload(snapshot_from_fixture(), context()) == expected


def test_no_snapshot_yet_is_a_waiting_payload():
    assert build_payload(None, context()) == {"v": 1, "waiting": True}


def test_auth_error_is_flagged_with_or_without_data():
    assert build_payload(None, context(auth_error=True)) == {"v": 1, "auth_error": True, "waiting": True}
    assert build_payload(snapshot_from_fixture(), context(auth_error=True))["auth_error"] is True


def test_stale_only_after_the_threshold():
    snap = snapshot_from_fixture()

    assert "stale" not in build_payload(snap, context(fetched_at=NOW - timedelta(minutes=120)))
    assert build_payload(snap, context(fetched_at=NOW - timedelta(minutes=121)))["stale"] is True


def test_charging_block_only_while_charging():
    snap = replace(snapshot_from_fixture(), charge_power_kw=11.46, energy_added_kwh=12.0, time_to_full_min=95)

    payload = build_payload(snap, context())

    assert payload["state"] == "charging"
    # 12 kWh x (217 mi / (70% of 91.36 kWh)) = 40.7 mi; full by 23:05Z + 95 min = 8:40 PM EDT
    assert payload["charging"] == {"kw": 11.5, "added_mi": 41, "full_by": "8:40 PM"}
    assert "charging" not in build_payload(snapshot_from_fixture(), context())


def test_driving_hides_parked_duration():
    snap = replace(snapshot_from_fixture(), gear="drive")

    payload = build_payload(snap, context())

    assert payload["state"] == "driving"
    assert "parked" not in payload


def test_unlocked_and_low_tire_are_reported():
    snap = replace(
        snapshot_from_fixture(),
        locked=False,
        unlocked=["Liftgate"],
        tire_status={"fl": "OK", "fr": "OK", "rl": "Warning", "rr": "OK"},
    )

    payload = build_payload(snap, context())

    assert payload["locked"] is False
    assert payload["unlocked"] == "Liftgate"
    assert payload["tires"] == {"psi": ["35", "36", "36", "37"], "low": ["RL"], "ok": False}


def test_trim_goes_between_model_and_year_and_unknown_model_has_no_image():
    snap = replace(snapshot_from_fixture(), model="R9")

    payload = build_payload(snap, context(vehicle=VehicleConfig("V", "https://x", trim="QUAD-MOTOR")))

    assert payload["subtitle"] == "R9 · QUAD-MOTOR · 2027"
    assert "image_url" not in payload


def test_mapbox_place_is_used_when_rivian_has_no_saved_place():
    snap = replace(snapshot_from_fixture(), place_name=None)

    assert build_payload(snap, context())["place"] == "12 Example Street"


def test_all_unknown_snapshot_sends_only_what_is_known():
    payload = build_payload(VehicleSnapshot(vin="V"), context(mileage=None, parked=None, geo=None, map_url=None))

    assert payload == {"v": 1, "state": "parked", "updated": "7:05 PM"}


def test_worst_case_payload_fits_the_size_budget():
    snap = replace(
        snapshot_from_fixture(),
        name="A Very Long Vehicle Name That Someone Typed",
        charge_power_kw=250.0,
        energy_added_kwh=99.9,
        time_to_full_min=600,
        locked=False,
        unlocked=list(LOCK_NAMES.values()),
        tire_status={"fl": "Warning", "fr": "Warning", "rl": "Warning", "rr": "Warning"},
        odometer_mi=999_999.0,
    )
    ctx = context(
        vehicle=VehicleConfig("V", "https://x", trim="QUAD-MOTOR PERFORMANCE"),
        image_base_url="https://raw.githubusercontent.com/some-long-user-name/some-long-repository-name/main/images",
        geo=Geo(35.5951, -82.5515, "12345 Extremely Long Street Name Boulevard Northwest", "Winston-Salem, NC"),
        map_url="https://api.mapbox.com/styles/v1/mapbox/light-v11/static/pin-s+000000(-82.55150,35.59510)/"
        "-82.55150,35.59510,14,0/512x256@2x?access_token=pk." + "x" * 120 + "&attribution=false&logo=false",
        auth_error=True,
        fetched_at=NOW - timedelta(days=3),
    )

    body = encode(build_payload(snap, ctx))

    assert len(body) <= MAX_PAYLOAD_BYTES, len(body)


def test_encode_wraps_in_merge_variables():
    assert json.loads(encode({"v": 1, "name": "Café"})) == {"merge_variables": {"v": 1, "name": "Café"}}


@pytest.mark.parametrize("name", ["charging", "plugged_in", "parked_stale", "driving", "auth_error", "waiting", "minimal"])
def test_payload_fixtures_are_valid_and_small(name):
    payload = json.loads((FIXTURES / "payloads" / f"{name}.json").read_text())

    assert payload["v"] == 1
    assert len(encode(payload)) <= MAX_PAYLOAD_BYTES
    assert None not in payload.values()
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_payload.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.payload'`

- [ ] **Step 4: Implement**

`rivian_trmnl/payload.py`:

```python
"""Build the TRMNL merge_variables payload: a small, display-ready view of one vehicle."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import VehicleConfig
from .derive import (
    CHARGING,
    DRIVING,
    Mileage,
    display_state,
    format_clock,
    format_duration,
    format_miles,
    miles_per_kwh,
    range_at,
)
from .location import Geo, Parked
from .snapshot import VehicleSnapshot

SCHEMA_VERSION = 1
MAX_PAYLOAD_BYTES = 2048  # self-imposed; TRMNL's limit is 5 KB
IMAGES = {"R1T": "r1t.png", "R1S": "r1s.png", "R2": "r2.png", "R3": "r3.png"}
TIRE_ORDER = ("fl", "fr", "rl", "rr")


@dataclass(frozen=True)
class Context:
    """Everything besides the snapshot that the payload depends on."""

    vehicle: VehicleConfig
    image_base_url: str
    tz: ZoneInfo
    now: datetime
    fetched_at: datetime | None
    stale_after: timedelta
    mileage: Mileage | None = None
    parked: Parked | None = None
    geo: Geo | None = None
    map_url: str | None = None
    auth_error: bool = False


def build_payload(snap: VehicleSnapshot | None, ctx: Context) -> dict[str, Any]:
    payload: dict[str, Any] = {"v": SCHEMA_VERSION, "auth_error": ctx.auth_error or None}
    if snap is None:
        payload["waiting"] = True
        return _drop_empty(payload)

    state = display_state(snap)
    image = IMAGES.get((snap.model or "").upper())
    payload.update(
        state=state,
        name=snap.name,
        subtitle=" · ".join(str(part) for part in (snap.model, ctx.vehicle.trim, snap.year) if part),
        image_url=f"{ctx.image_base_url}/{image}" if image else None,
        soc=snap.soc_pct,
        range_mi=snap.range_mi,
        charge_limit=snap.charge_limit_pct,
        range_at_limit_mi=range_at(snap.range_mi, snap.soc_pct, snap.charge_limit_pct),
        range_at_100_mi=range_at(snap.range_mi, snap.soc_pct, 100),
    )

    if state == CHARGING:
        efficiency = miles_per_kwh(snap)
        payload["charging"] = {
            "kw": round(snap.charge_power_kw, 1) if snap.charge_power_kw else None,
            "added_mi": round(snap.energy_added_kwh * efficiency) if snap.energy_added_kwh and efficiency else None,
            "full_by": (
                format_clock(ctx.now + timedelta(minutes=snap.time_to_full_min), ctx.tz)
                if snap.time_to_full_min
                else None
            ),
        }

    if ctx.mileage and snap.odometer_mi is not None:
        payload["today_mi"] = round(ctx.mileage.today_mi(snap.odometer_mi))
        if ctx.mileage.yesterday_mi is not None:
            payload["yesterday_mi"] = round(ctx.mileage.yesterday_mi)

    payload["place"] = snap.place_name or (ctx.geo.place if ctx.geo else None)
    payload["city"] = ctx.geo.city if ctx.geo else None
    if ctx.parked and state != DRIVING:
        payload["parked"] = format_duration(ctx.now - ctx.parked.since)
    payload["map_url"] = ctx.map_url

    payload["cabin_f"] = snap.cabin_f
    payload["precond"] = snap.preconditioning
    if snap.tire_psi or snap.tire_status:
        low = [k.upper() for k in TIRE_ORDER if snap.tire_status.get(k) not in (None, "OK")]
        payload["tires"] = {
            "psi": [str(snap.tire_psi[k]) if k in snap.tire_psi else "—" for k in TIRE_ORDER],
            "low": low,
            "ok": not low,
        }

    payload["odometer"] = format_miles(snap.odometer_mi) if snap.odometer_mi is not None else None
    payload["locked"] = snap.locked
    payload["unlocked"] = ", ".join(snap.unlocked)
    if ctx.fetched_at:
        payload["updated"] = format_clock(ctx.fetched_at, ctx.tz)
        payload["stale"] = (ctx.now - ctx.fetched_at > ctx.stale_after) or None
    return _drop_empty(payload)


def encode(merge_variables: dict[str, Any]) -> bytes:
    """The exact request body sent to TRMNL."""
    return json.dumps({"merge_variables": merge_variables}, separators=(",", ":"), ensure_ascii=False).encode()


def _drop_empty(value: Any) -> Any:
    """Remove None, empty strings and empty containers, recursively. Keeps False and 0."""
    if isinstance(value, dict):
        cleaned = {k: _drop_empty(v) for k, v in value.items()}
        return {k: v for k, v in cleaned.items() if v is not None and v != "" and v != [] and v != {}}
    return value
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_payload.py -v`
Expected: 19 passed

- [ ] **Step 6: Commit**

```bash
git add rivian_trmnl/payload.py tests/test_payload.py tests/fixtures/payloads/
git commit -m "Build the TRMNL merge_variables payload with a 2 KB budget"
```

---

### Task 6: Local persistence

**Files:**
- Create: `rivian_trmnl/store.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: `VehicleSnapshot` (Task 2), `Mileage` (Task 3), `Parked`, `Geo` (Task 4).
- Produces:
  - `VehicleRecord(snapshot=None, fetched_at=None, mileage=None, parked=None, geo=None, auth_error_pushed=False)` with `to_dict`/`from_dict`.
  - `Store(data_dir: Path)`:
    - attributes `.tokens_path`, `.state_path`
    - `load_tokens() -> dict | None`, `save_tokens(dict)` (mode 0600)
    - `load_records() -> dict[str, VehicleRecord]` (corrupt file → moved to `state.json.bad`, returns `{}`), `save_records(dict)`
    - all writes are atomic

- [ ] **Step 1: Write the failing tests**

`tests/test_store.py`:

```python
import stat
from datetime import UTC, date, datetime

from rivian_trmnl.derive import Mileage
from rivian_trmnl.location import Geo, Parked
from rivian_trmnl.snapshot import VehicleSnapshot
from rivian_trmnl.store import Store, VehicleRecord

T0 = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


def full_record() -> VehicleRecord:
    return VehicleRecord(
        snapshot=VehicleSnapshot(vin="V", soc_pct=70, unlocked=["Liftgate"], tire_psi={"fl": 35}),
        fetched_at=T0,
        mileage=Mileage(date(2026, 10, 7), 381.5, 12.0),
        parked=Parked(35.5, -82.5, T0),
        geo=Geo(35.5, -82.5, "Home", "Asheville, NC"),
        auth_error_pushed=True,
    )


def test_missing_files_mean_no_tokens_and_no_records(tmp_path):
    store = Store(tmp_path / "data")

    assert store.load_tokens() is None
    assert store.load_records() == {}


def test_tokens_round_trip_and_are_private(tmp_path):
    store = Store(tmp_path / "data")

    store.save_tokens({"user_session_token": "u"})

    assert store.load_tokens() == {"user_session_token": "u"}
    assert stat.S_IMODE(store.tokens_path.stat().st_mode) == 0o600


def test_records_round_trip(tmp_path):
    store = Store(tmp_path)
    records = {"V": full_record(), "W": VehicleRecord()}

    store.save_records(records)

    assert store.load_records() == records


def test_corrupt_state_is_moved_aside(tmp_path):
    store = Store(tmp_path)
    store.state_path.write_text("{not json")

    assert store.load_records() == {}
    assert (tmp_path / "state.json.bad").read_text() == "{not json"
    assert not store.state_path.exists()


def test_wrong_shape_state_is_moved_aside(tmp_path):
    store = Store(tmp_path)
    store.state_path.write_text('{"vehicles": {"V": {"mileage": {"day": "not-a-date"}}}}')

    assert store.load_records() == {}
    assert (tmp_path / "state.json.bad").exists()


def test_corrupt_tokens_read_as_missing(tmp_path):
    store = Store(tmp_path)
    store.tokens_path.write_text("garbage")

    assert store.load_tokens() is None


def test_writes_leave_no_temp_files(tmp_path):
    store = Store(tmp_path)

    store.save_records({"V": full_record()})
    store.save_tokens({"a": "b"})

    assert sorted(p.name for p in tmp_path.iterdir()) == ["state.json", "tokens.json"]
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_store.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.store'`

- [ ] **Step 3: Implement**

`rivian_trmnl/store.py`:

```python
"""Persistence in the data/ directory: Rivian session tokens and per-vehicle state."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .derive import Mileage
from .location import Geo, Parked
from .snapshot import VehicleSnapshot

log = logging.getLogger(__name__)


@dataclass
class VehicleRecord:
    snapshot: VehicleSnapshot | None = None
    fetched_at: datetime | None = None  # last successful Rivian fetch
    mileage: Mileage | None = None
    parked: Parked | None = None
    geo: Geo | None = None
    auth_error_pushed: bool = False  # the "login needed" payload was already sent

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot": self.snapshot.to_dict() if self.snapshot else None,
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "mileage": self.mileage.to_dict() if self.mileage else None,
            "parked": self.parked.to_dict() if self.parked else None,
            "geo": self.geo.to_dict() if self.geo else None,
            "auth_error_pushed": self.auth_error_pushed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VehicleRecord:
        return cls(
            snapshot=VehicleSnapshot.from_dict(data["snapshot"]) if data.get("snapshot") else None,
            fetched_at=datetime.fromisoformat(data["fetched_at"]) if data.get("fetched_at") else None,
            mileage=Mileage.from_dict(data["mileage"]) if data.get("mileage") else None,
            parked=Parked.from_dict(data["parked"]) if data.get("parked") else None,
            geo=Geo.from_dict(data["geo"]) if data.get("geo") else None,
            auth_error_pushed=bool(data.get("auth_error_pushed")),
        )


class Store:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.tokens_path = data_dir / "tokens.json"
        self.state_path = data_dir / "state.json"

    def load_tokens(self) -> dict[str, str] | None:
        try:
            return json.loads(self.tokens_path.read_text())
        except FileNotFoundError:
            return None
        except ValueError:
            log.error("%s is corrupt; run login again", self.tokens_path)
            return None

    def save_tokens(self, tokens: dict[str, str]) -> None:
        self._write(self.tokens_path, tokens, mode=0o600)

    def load_records(self) -> dict[str, VehicleRecord]:
        try:
            data = json.loads(self.state_path.read_text())
            return {vin: VehicleRecord.from_dict(rec) for vin, rec in data["vehicles"].items()}
        except FileNotFoundError:
            return {}
        except (ValueError, KeyError, TypeError, AttributeError):
            bad = self.state_path.with_name("state.json.bad")
            self.state_path.replace(bad)
            log.warning("%s was unreadable; moved it to %s and starting fresh", self.state_path, bad.name)
            return {}

    def save_records(self, records: dict[str, VehicleRecord]) -> None:
        data = {"vehicles": {vin: rec.to_dict() for vin, rec in records.items()}}
        self._write(self.state_path, data, mode=0o644)

    def _write(self, path: Path, data: Any, mode: int) -> None:
        """Write atomically so a crash never leaves a half-written file."""
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.data_dir, prefix=f".{path.name}.")
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f, indent=2)
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_store.py -v`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add rivian_trmnl/store.py tests/test_store.py
git commit -m "Persist session tokens and per-vehicle state atomically"
```

---

### Task 7: Rivian source

**Files:**
- Create: `rivian_trmnl/rivian_source.py`, `tests/fakes.py`
- Test: `tests/test_rivian_source.py`

**Interfaces:**
- Consumes: `RawVehicleData` (Task 2).
- Produces:
  - Exceptions: `SourceError(Exception)`, plus its subclasses `AuthError(SourceError)` and `ValidationFailed(SourceError)`. Their messages are safe to log.
  - `describe_error(ex) -> str`, `graphql_codes(ex) -> set[str]`
  - `async login(email, password, ask_otp: Callable[[], str], client_factory=Rivian) -> dict[str, str]`, which returns the five `TOKEN_KEYS`
  - `RivianSource(tokens, *, client_factory=Rivian, decode=decode_parallax_message, fields=STATE_FIELDS, topics=PARALLAX_TOPICS, parallax_timeout=15.0)`:
    - an async context manager
    - `async vehicles() -> list[dict]`
    - `async fetch(vehicle: dict) -> RawVehicleData`
  - Constants `STATE_FIELDS`, `PARALLAX_TOPICS`, `TOKEN_KEYS`.
- **Order matters for callers:** `AuthError` subclasses `SourceError`, so `except AuthError` must come before `except SourceError`.

Library facts this relies on (verified against the installed `rivian-python-client` 2.1.0 source):
- `get_vehicle_state(vehicle_id, properties: set)`
- `subscribe_for_parallax_messages(vehicle_id, callback, rvms)`, which returns an async unsubscribe function or `None`
- `rivian.parallax.decode_parallax_message(rvm, payload)`
- API errors raise `RivianApiException(message, status, response_json, headers, body)`, and its auth subclasses are raised with `(status, response_json, headers, body)`. **The headers include session tokens**, so never log `str(ex)`.
- Use the vehicle's `id` (e.g. `01-…`), not its VIN, for `vehicleState` and Parallax.

- [ ] **Step 1: Write the test doubles**

`tests/fakes.py` (the Rivian-client part; Task 9 replaces this file with an extended version):

```python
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
```

- [ ] **Step 2: Write the failing tests**

`tests/test_rivian_source.py`:

```python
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
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_rivian_source.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.rivian_source'`

- [ ] **Step 4: Implement**

`rivian_trmnl/rivian_source.py`:

```python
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
        "cloudConnection",
        "distanceToEmpty",
        "gearStatus",
        "geoLocation",
        "timeToEndOfCharge",
        "vehicleMileage",
    }
)
PARALLAX_TOPICS = (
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
        return data["data"]["currentUser"]["vehicles"]

    async def fetch(self, vehicle: dict[str, Any]) -> RawVehicleData:
        vehicle_id = vehicle["id"]
        state = await self._vehicle_state(vehicle_id)
        parallax = await self._parallax_snapshot(vehicle_id)
        return RawVehicleData(vehicle=vehicle, state=state, parallax=parallax)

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
        except (TimeoutError, aiohttp.ClientError) as ex:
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
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_rivian_source.py -v`
Expected: 15 passed (takes about 2 s; two tests wait out a 0.2–0.3 s Parallax timeout)

- [ ] **Step 6: Commit**

```bash
git add rivian_trmnl/rivian_source.py tests/fakes.py tests/test_rivian_source.py
git commit -m "Read Rivian vehicleState and Parallax with field bisection and safe errors"
```

---

### Task 8: TRMNL webhook push

**Files:**
- Create: `rivian_trmnl/trmnl.py`
- Test: `tests/test_trmnl.py`

**Interfaces:**
- Consumes: `encode` (Task 5).
- Produces:
  - `Post = Callable[[str, bytes], Awaitable[int]]`
  - `PushResult` enum: `OK`, `RATE_LIMITED`, `FAILED`
  - `redact_url(url) -> str`
  - `async push(url, merge_variables, *, post, sleep=asyncio.sleep, retry_delay=60.0) -> PushResult`
  - `aiohttp_post(session) -> Post`

- [ ] **Step 1: Write the failing tests**

`tests/test_trmnl.py`:

```python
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_trmnl.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.trmnl'`

- [ ] **Step 3: Implement**

`rivian_trmnl/trmnl.py`:

```python
"""Push merge_variables to a TRMNL private-plugin webhook."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import Any

import aiohttp

from .payload import encode

log = logging.getLogger(__name__)

Post = Callable[[str, bytes], Awaitable[int]]  # (url, body) -> HTTP status


class PushResult(Enum):
    OK = "ok"
    RATE_LIMITED = "rate_limited"
    FAILED = "failed"


def redact_url(url: str) -> str:
    """Webhook URLs work like passwords: keep only the host/path prefix and the last 4 characters."""
    head, _, tail = url.rpartition("/")
    return f"{head}/…{tail[-4:]}"


async def push(
    url: str,
    merge_variables: dict[str, Any],
    *,
    post: Post,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    retry_delay: float = 60.0,
) -> PushResult:
    """POST once; retry once after `retry_delay` on a network error or 5xx. 429 and other 4xx are not retried."""
    body = encode(merge_variables)
    for attempt in (1, 2):
        try:
            status = await post(url, body)
        except Exception as ex:  # network-level failure
            log.warning("TRMNL push to %s failed: %s", redact_url(url), type(ex).__name__)
        else:
            if 200 <= status < 300:
                return PushResult.OK
            if status == 429:
                log.warning("TRMNL rate limit hit for %s; skipping until next cycle", redact_url(url))
                return PushResult.RATE_LIMITED
            log.warning("TRMNL push to %s returned HTTP %s", redact_url(url), status)
            if status < 500:
                return PushResult.FAILED
        if attempt == 1:
            await sleep(retry_delay)
    return PushResult.FAILED


def aiohttp_post(session: aiohttp.ClientSession) -> Post:
    async def post(url: str, body: bytes) -> int:
        async with session.post(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            timeout=aiohttp.ClientTimeout(total=20),
        ) as response:
            return response.status

    return post
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_trmnl.py -v`
Expected: 9 passed

- [ ] **Step 5: Commit**

```bash
git add rivian_trmnl/trmnl.py tests/test_trmnl.py
git commit -m "Push payloads to TRMNL with retry policy and redacted logging"
```

---

### Task 9: The poll cycle

**Files:**
- Create: `rivian_trmnl/app.py`
- Modify: `tests/fakes.py` (replace with the extended version below, which adds `FakeSource` and `FakeHttp`)
- Test: `tests/test_app.py`

**Interfaces:**
- Consumes: everything from Tasks 1–8.
- Produces:
  - `Deps(store, open_source: Callable[[dict], AsyncContextManager[Source]], post: Post, fetch_json: FetchJson, now=lambda: datetime.now(UTC), sleep=asyncio.sleep)`
  - `async run_cycle(cfg, deps, *, dry_run=False) -> dict[str, dict]`, mapping VIN to `merge_variables`
  - `async run_forever(cfg, deps)`
  - `default_deps(data_dir)`, an async context manager that yields real `Deps` on one `aiohttp.ClientSession`
  - `mask_vin(vin) -> str`, `LOGIN_HINT`

Behavior pinned by the tests:
- A successful fetch sets `fetched_at`, rolls mileage in the configured time zone, tracks parked time, and geocodes only when the vehicle has moved more than 100 m.
- A Rivian outage re-pushes cached data, which turns `stale` once `fetched_at` is older than the threshold.
- An auth error is pushed once per failure streak and clears when login works again.
- A VIN missing from the account gets a waiting payload.
- One vehicle's failure never blocks another.
- `dry_run` neither pushes nor saves.

- [ ] **Step 1: Extend the test doubles**

Replace `tests/fakes.py` with:

```python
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

```

- [ ] **Step 2: Write the failing tests**

`tests/test_app.py`:

```python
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
    assert p["today_mi"] == 0
    assert p["updated"] == "7:05 PM"
    assert p["map_url"].startswith("https://api.mapbox.com/styles/v1/mapbox/light-v11/static/")
    assert "stale" not in p and "auth_error" not in p
    record = h.store.load_records()[VIN]
    assert record.fetched_at == T0
    assert record.mileage == Mileage(date(2026, 9, 30), 381.5)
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


def test_miles_today_rolls_over_at_local_midnight(tmp_path):
    h = Harness(tmp_path)
    h.cycle()  # 7:05 PM Sep 30, odometer 381.5

    h.source.raw_by_vin[VIN].parallax["dynamics.vehicle.odometer"]["vehicleMileage"] = 640_000  # 397.7 mi
    h.clock = datetime(2026, 10, 1, 4, 30, tzinfo=UTC)  # 12:30 AM Oct 1
    p = h.cycle()[VIN]

    assert p["today_mi"] == 0
    assert p["yesterday_mi"] == 16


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


def test_bad_data_for_one_vehicle_is_isolated(tmp_path):
    other = "TESTVIN0000000002"
    broken = raw(vin=other)
    broken.state["distanceToEmpty"] = {"value": "not-a-number"}
    h = Harness(tmp_path, source=FakeSource({other: broken, VIN: raw()}))
    cfg = config(VehicleConfig(other, "https://usetrmnl.com/api/custom_plugins/bbbb"), VehicleConfig(VIN, URL))

    payloads = h.cycle(cfg)

    assert other not in payloads
    assert payloads[VIN]["state"] == "plugged_in"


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
```

- [ ] **Step 3: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_app.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.app'`

- [ ] **Step 4: Implement**

`rivian_trmnl/app.py`:

```python
"""The poll cycle: fetch from Rivian, update local state, build payloads, push to TRMNL."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from .config import Config, VehicleConfig
from .derive import local_date, roll_mileage
from .location import (
    FetchJson,
    GeocodeError,
    aiohttp_fetch_json,
    needs_geocode,
    reverse_geocode,
    static_map_url,
    track_parked,
)
from .payload import Context, build_payload
from .rivian_source import AuthError, RivianSource, SourceError
from .snapshot import RawVehicleData, build_snapshot
from .store import Store, VehicleRecord
from .trmnl import Post, PushResult, aiohttp_post, push

log = logging.getLogger(__name__)

LOGIN_HINT = 'Rivian login needed: run "docker compose run --rm rivian-trmnl login"'


class Source(Protocol):
    async def vehicles(self) -> list[dict[str, Any]]: ...
    async def fetch(self, vehicle: dict[str, Any]) -> RawVehicleData: ...


@dataclass
class Deps:
    store: Store
    open_source: Callable[[dict[str, str]], AbstractAsyncContextManager[Source]]
    post: Post
    fetch_json: FetchJson
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep


def mask_vin(vin: str) -> str:
    return f"…{vin[-4:]}"


async def run_cycle(cfg: Config, deps: Deps, *, dry_run: bool = False) -> dict[str, dict[str, Any]]:
    """One poll of every configured vehicle. Returns {vin: merge_variables}; pushes unless dry_run."""
    now = deps.now()
    records = deps.store.load_records()
    raw_by_vin, auth_error = await _fetch_all(cfg, deps)

    payloads: dict[str, dict[str, Any]] = {}
    for vehicle in cfg.vehicles:
        record = records.setdefault(vehicle.vin, VehicleRecord())
        try:
            raw = raw_by_vin.get(vehicle.vin)
            if raw is not None:
                await _update_record(record, raw, cfg, deps, now)
            payloads[vehicle.vin] = payload = _payload_for(record, vehicle, cfg, now, auth_error)
            if not dry_run:
                await _push(record, vehicle, payload, auth_error, deps)
        except Exception:  # one vehicle's bad data must not stop the others
            log.exception("Updating vehicle %s failed", mask_vin(vehicle.vin))

    if not dry_run:
        deps.store.save_records(records)
    return payloads


async def _fetch_all(cfg: Config, deps: Deps) -> tuple[dict[str, RawVehicleData], bool]:
    tokens = deps.store.load_tokens()
    if tokens is None:
        log.error("No Rivian session saved. %s", LOGIN_HINT)
        return {}, True

    raw_by_vin: dict[str, RawVehicleData] = {}
    try:
        async with deps.open_source(tokens) as source:
            account = {v["vin"]: v for v in await source.vehicles()}
            for vehicle in cfg.vehicles:
                if vehicle.vin not in account:
                    log.warning("VIN %s is not on this Rivian account", mask_vin(vehicle.vin))
                    continue
                try:
                    raw_by_vin[vehicle.vin] = await source.fetch(account[vehicle.vin])
                except AuthError:
                    raise
                except SourceError as ex:
                    log.warning("Rivian fetch failed for %s: %s", mask_vin(vehicle.vin), ex)
                except Exception as ex:  # unexpected library error; log the type only (messages may hold tokens)
                    log.warning("Rivian fetch failed for %s: %s", mask_vin(vehicle.vin), type(ex).__name__)
    except AuthError as ex:
        log.error("%s (%s)", LOGIN_HINT, ex)
        return {}, True
    except SourceError as ex:
        log.warning("Rivian unavailable: %s", ex)
    return raw_by_vin, False


async def _update_record(record: VehicleRecord, raw: RawVehicleData, cfg: Config, deps: Deps, now: datetime) -> None:
    snap = build_snapshot(raw)
    record.snapshot = snap
    record.fetched_at = now
    if snap.odometer_mi is not None:
        record.mileage = roll_mileage(record.mileage, snap.odometer_mi, local_date(now, cfg.timezone))
    if snap.lat is not None and snap.lng is not None:
        record.parked = track_parked(record.parked, snap.lat, snap.lng, now)
        if cfg.mapbox_token and needs_geocode(record.geo, snap.lat, snap.lng):
            try:
                record.geo = await reverse_geocode(snap.lat, snap.lng, cfg.mapbox_token, deps.fetch_json)
            except GeocodeError as ex:
                log.warning("Reverse geocoding failed (%s); keeping the last known place", ex)


def _payload_for(
    record: VehicleRecord, vehicle: VehicleConfig, cfg: Config, now: datetime, auth_error: bool
) -> dict[str, Any]:
    snap = record.snapshot
    map_url = None
    if snap and snap.lat is not None and snap.lng is not None and cfg.mapbox_token:
        map_url = static_map_url(snap.lat, snap.lng, cfg.mapbox_token)
    ctx = Context(
        vehicle=vehicle,
        image_base_url=cfg.image_base_url,
        tz=cfg.timezone,
        now=now,
        fetched_at=record.fetched_at,
        stale_after=timedelta(minutes=cfg.stale_threshold_minutes),
        mileage=record.mileage,
        parked=record.parked,
        geo=record.geo,
        map_url=map_url,
        auth_error=auth_error,
    )
    return build_payload(snap, ctx)


async def _push(
    record: VehicleRecord, vehicle: VehicleConfig, payload: dict[str, Any], auth_error: bool, deps: Deps
) -> None:
    if auth_error and record.auth_error_pushed:
        return  # the display already shows "Rivian login needed"; don't spend pushes repeating it
    result = await push(vehicle.webhook_url, payload, post=deps.post, sleep=deps.sleep)
    if result is PushResult.OK:
        record.auth_error_pushed = auth_error


async def run_forever(cfg: Config, deps: Deps) -> None:
    interval = cfg.poll_interval_minutes * 60
    while True:
        started = time.monotonic()
        try:
            await run_cycle(cfg, deps)
        except Exception:
            log.exception("Poll cycle failed")
        await deps.sleep(max(0.0, interval - (time.monotonic() - started)))


@asynccontextmanager
async def default_deps(data_dir: Path) -> AsyncIterator[Deps]:
    async with aiohttp.ClientSession() as session:
        yield Deps(
            store=Store(data_dir),
            open_source=lambda tokens: RivianSource(tokens),
            post=aiohttp_post(session),
            fetch_json=aiohttp_fetch_json(session),
        )
```

- [ ] **Step 5: Run the whole suite**

Run: `.venv/bin/python -m pytest -v`
Expected: all tests pass (137 so far: 123 from Tasks 1–8 plus 14 from `test_app.py`)

- [ ] **Step 6: Commit**

```bash
git add rivian_trmnl/app.py tests/fakes.py tests/test_app.py
git commit -m "Add the poll cycle: fetch, derive, push, persist"
```

---

### Task 10: TRMNL template and local preview

**Files:**
- Create: `trmnl/full.liquid`, `rivian_trmnl/preview.py`
- Test: `tests/test_template.py`

**Interfaces:**
- Consumes: the payload keys and `tests/fixtures/payloads/*.json` (Task 5).
- Produces:
  - `render_markup(merge_variables, template_text=None) -> str`
  - `render_page(merge_variables, device: "og" | "x", title) -> str`
  - `write_previews(merge_variables, name, out_dir, devices=("og","x")) -> list[Path]`
  - Constants `TEMPLATE_PATH`, `PAYLOAD_FIXTURES`, `SCREENS`

Template notes:
- TRMNL wraps the markup in `<div class="screen screen--og|screen--v2 …"><div class="view view--full">`. The template's `<style>` targets those classes: elements marked `rv-x` show only on the X, and `rv-og` only on the OG.
- 1-bit screens turn all gray text to black (`.screen--1bit .rv { --mid: #000 }`).
- Test assertions match on `class="…"`, not bare class names, because the stylesheet itself contains every class name.
- `preview` pulls `plugins.css`/`plugins.js` from `https://trmnl.com/css/latest/` and `/js/latest/`. Both returned HTTP 200 during planning.

- [ ] **Step 1: Write the failing tests**

`tests/test_template.py`:

```python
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
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_template.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.preview'`

- [ ] **Step 3: Implement the template**

`trmnl/full.liquid`:

```liquid
<style>
  .rv { --mid: #555; --rule: 2px solid #000; height: 100%; display: flex; flex-direction: column;
        font-family: Inter, "Helvetica Neue", Arial, sans-serif; color: #000; }
  .rv * { box-sizing: border-box; }
  .screen--1bit .rv { --mid: #000; }

  .rv-top { flex: 1 1 auto; min-height: 0; display: flex; gap: 18px; padding: 12px 16px 10px; }
  .rv-car { width: 44%; min-width: 0; display: flex; flex-direction: column; justify-content: flex-end; }
  .rv-car img { width: 100%; min-height: 0; flex: 1 1 auto; object-fit: contain; object-position: left bottom; }
  .rv-name { font-size: 40px; font-weight: 800; line-height: 1.05; letter-spacing: -0.5px;
             white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rv-sub { margin-top: 4px; font-size: 13px; font-weight: 600; letter-spacing: 2px; text-transform: uppercase; color: var(--mid); }

  .rv-charge { flex: 1; min-width: 0; display: flex; flex-direction: column; justify-content: center; }
  .rv-badge { align-self: flex-start; padding: 2px 12px; border: 2px solid #000; border-radius: 999px;
              font-size: 14px; font-weight: 700; letter-spacing: 2px; }
  .rv-badge--fill { background: #000; color: #fff; }
  .rv-banner { align-self: flex-start; padding: 4px 10px; border: 3px solid #000; font-size: 18px; font-weight: 800; }
  .rv-hero { display: flex; align-items: flex-end; justify-content: space-between; margin-top: 6px; }
  .rv-soc { font-size: 96px; font-weight: 800; line-height: 0.95; letter-spacing: -3px; }
  .rv-soc small { font-size: 44px; letter-spacing: 0; }
  .rv-range { text-align: right; }
  .rv-range b { font-size: 40px; font-weight: 800; }
  .rv-label { font-size: 12px; font-weight: 700; letter-spacing: 2px; text-transform: uppercase; color: var(--mid); }
  .rv-unit { font-size: 18px; font-weight: 700; }

  .rv-bar { position: relative; height: 30px; margin: 14px 10px 0 0; border: 3px solid #000; border-radius: 4px; }
  .rv-bar::after { content: ""; position: absolute; right: -10px; top: 7px; width: 6px; height: 10px; background: #000; }
  .rv-bar i { position: absolute; left: 3px; top: 3px; bottom: 3px; background: #000; }
  .rv-bar u { position: absolute; top: -8px; bottom: -8px; width: 3px; margin-left: -1px; background: #000; }
  .rv-bar-note { margin-top: 6px; text-align: right; font-size: 13px; font-weight: 600; color: var(--mid); }
  .rv-chg { margin-top: 8px; font-size: 15px; font-weight: 600; }

  .rv-panels { display: flex; border-top: var(--rule); }
  .rv-panel { flex: 1; min-width: 0; padding: 10px 16px; border-left: var(--rule); }
  .rv-panel:first-child { border-left: 0; }
  .rv-big { font-size: 30px; font-weight: 800; line-height: 1.1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .rv-small { font-size: 13px; font-weight: 600; }

  .rv-foot { display: flex; align-items: center; gap: 22px; padding: 6px 16px; background: #000; color: #fff;
             font-size: 14px; font-weight: 700; }
  .rv-brand { letter-spacing: 2px; }
  .rv-right { margin-left: auto; }
  .rv-pill { margin-left: 8px; padding: 0 6px; background: #fff; color: #000; }
  .rv-empty { flex: 1; display: flex; align-items: center; justify-content: center; font-size: 28px; font-weight: 700; }

  /* TRMNL X: 1040x780, 4-bit. OG-only and X-only elements. */
  .rv-x { display: none; }
  :is(.screen--v2, .screen--lg) .rv-x { display: block; }
  :is(.screen--v2, .screen--lg) .rv-og { display: none; }
  :is(.screen--v2, .screen--lg) .rv-name { font-size: 56px; }
  :is(.screen--v2, .screen--lg) .rv-sub { font-size: 16px; }
  :is(.screen--v2, .screen--lg) .rv-badge { font-size: 18px; }
  :is(.screen--v2, .screen--lg) .rv-soc { font-size: 150px; }
  :is(.screen--v2, .screen--lg) .rv-soc small { font-size: 64px; }
  :is(.screen--v2, .screen--lg) .rv-range b { font-size: 56px; }
  :is(.screen--v2, .screen--lg) .rv-label { font-size: 15px; }
  :is(.screen--v2, .screen--lg) .rv-unit { font-size: 22px; }
  :is(.screen--v2, .screen--lg) .rv-bar { height: 42px; }
  :is(.screen--v2, .screen--lg) .rv-bar-note { font-size: 16px; }
  :is(.screen--v2, .screen--lg) .rv-big { font-size: 40px; }
  :is(.screen--v2, .screen--lg) .rv-small { font-size: 16px; }
  :is(.screen--v2, .screen--lg) .rv-panel { padding: 14px 20px; }
  :is(.screen--v2, .screen--lg) .rv-foot { font-size: 17px; padding: 10px 20px; }
  :is(.screen--v2, .screen--lg) .rv-chg-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px;
                                               margin-top: 14px; padding: 10px 14px; border: 2px solid #000; }
  .rv-chg-grid b { font-size: 26px; font-weight: 800; }
  .rv-map { width: 100%; height: 110px; margin-top: 8px; object-fit: cover; border: 2px solid #000; }
  .rv-tires4 { margin-top: 12px; padding-top: 8px; border-top: var(--rule); }
  .rv-psi { display: flex; justify-content: space-between; font-size: 36px; font-weight: 800; }
</style>

<div class="rv">
{% if waiting %}
  <div class="rv-empty">{% if auth_error %}Rivian login needed{% else %}Waiting for first update{% endif %}</div>
{% else %}
  <div class="rv-top">
    <div class="rv-car">
      {% if image_url %}<img src="{{ image_url }}" alt="">{% endif %}
      <div class="rv-name">{{ name | default: "Rivian" }}</div>
      {% if subtitle %}<div class="rv-sub">{{ subtitle }}</div>{% endif %}
    </div>

    <div class="rv-charge">
      {% if auth_error %}
        <div class="rv-banner">Rivian login needed</div>
      {% else %}
        {% case state %}
          {% when "charging" %}<div class="rv-badge rv-badge--fill">CHARGING</div>
          {% when "plugged_in" %}<div class="rv-badge">PLUGGED IN</div>
          {% when "driving" %}<div class="rv-badge rv-badge--fill">DRIVING</div>
          {% else %}<div class="rv-badge">PARKED</div>
        {% endcase %}
      {% endif %}

      <div class="rv-hero">
        <div class="rv-soc">{{ soc | default: "—" }}<small>%</small></div>
        <div class="rv-range">
          <div class="rv-label">Est. range</div>
          <b>{{ range_mi | default: "—" }}</b> <span class="rv-unit">mi</span>
        </div>
      </div>

      {% if soc %}
        <div class="rv-bar">
          <i style="width: calc((100% - 6px) * {{ soc }} / 100)"></i>
          {% if charge_limit %}<u style="left: calc(3px + (100% - 6px) * {{ charge_limit }} / 100)"></u>{% endif %}
        </div>
      {% endif %}
      {% if charge_limit %}
        <div class="rv-bar-note">Limit {{ charge_limit }}%{% if range_at_limit_mi %} · {{ range_at_limit_mi }} mi{% endif %}</div>
      {% endif %}

      {% if charging %}
        <div class="rv-chg rv-og">
          {% if charging.kw %}+{{ charging.kw }} kW{% endif %}{% if charging.kw and charging.full_by %} · {% endif %}{% if charging.full_by %}Full by {{ charging.full_by }}{% endif %}
        </div>
        <div class="rv-chg-grid rv-x">
          <div><div class="rv-label">Rate</div><b>{{ charging.kw | default: "—" }}</b> <span class="rv-unit">kW</span></div>
          <div><div class="rv-label">Added</div><b>{% if charging.added_mi %}+{{ charging.added_mi }}{% else %}—{% endif %}</b> <span class="rv-unit">mi</span></div>
          <div><div class="rv-label">Full by</div><b>{{ charging.full_by | default: "—" }}</b></div>
          <div><div class="rv-label">At 100%</div><b>{{ range_at_100_mi | default: "—" }}</b> <span class="rv-unit">mi</span></div>
        </div>
      {% endif %}
    </div>
  </div>

  <div class="rv-panels">
    <div class="rv-panel">
      <div class="rv-label">Today</div>
      <div class="rv-big">{{ today_mi | default: "—" }} <span class="rv-unit">mi</span></div>
      {% if yesterday_mi %}<div class="rv-small">Yesterday {{ yesterday_mi }} mi</div>{% endif %}
    </div>

    <div class="rv-panel">
      <div class="rv-label">Location</div>
      <div class="rv-big">{{ place | default: "—" }}</div>
      {% if city %}<div class="rv-small">{{ city }}</div>{% endif %}
      {% if parked %}<div class="rv-small">Parked {{ parked }}</div>{% endif %}
      {% if map_url %}<img class="rv-map rv-x" src="{{ map_url }}" alt="">{% endif %}
    </div>

    <div class="rv-panel">
      <div class="rv-label">Cabin</div>
      <div class="rv-big">{% if cabin_f %}{{ cabin_f }}°{% else %}—{% endif %}</div>
      <div class="rv-small">{% if precond and precond != "off" %}Climate {{ precond }}{% else %}Climate off{% endif %}</div>
      {% if tires %}
        <div class="rv-small rv-og">{% if tires.ok %}Tires OK{% else %}Tire low: {{ tires.low | join: ", " }}{% endif %}</div>
        <div class="rv-tires4 rv-x">
          <div class="rv-label">Tires · psi{% unless tires.ok %} · low {{ tires.low | join: ", " }}{% endunless %}</div>
          <div class="rv-psi">{% for psi in tires.psi %}<span>{{ psi }}</span>{% endfor %}</div>
        </div>
      {% endif %}
    </div>
  </div>

  <div class="rv-foot">
    <span class="rv-brand">RIVIAN</span>
    {% if odometer %}<span>{{ odometer }} mi</span>{% endif %}
    {% if locked == true %}<span>Locked</span>{% elsif locked == false %}<span>Unlocked{% if unlocked %}: {{ unlocked }}{% endif %}</span>{% endif %}
    <span class="rv-right">{% if updated %}Updated {{ updated }}{% endif %}{% if stale %}<span class="rv-pill">Stale</span>{% endif %}</span>
  </div>
{% endif %}
</div>
```

- [ ] **Step 4: Implement the preview renderer**

`rivian_trmnl/preview.py`:

```python
"""Render trmnl/full.liquid locally, wrapped the way TRMNL wraps it, for side-by-side checks with mockups/."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from liquid import Template

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "trmnl" / "full.liquid"
PAYLOAD_FIXTURES = ROOT / "tests" / "fixtures" / "payloads"

# TRMNL supplies these wrapper classes; sizes are CSS pixels.
SCREENS = {
    "og": ("screen screen--og screen--md screen--1bit", 800, 480),
    "x": ("screen screen--v2 screen--lg screen--4bit", 1040, 780),
}


def render_markup(merge_variables: dict[str, Any], template_text: str | None = None) -> str:
    text = template_text if template_text is not None else TEMPLATE_PATH.read_text()
    return Template(text).render(**merge_variables)


def render_page(merge_variables: dict[str, Any], device: str, title: str = "preview") -> str:
    classes, width, height = SCREENS[device]
    markup = render_markup(merge_variables)
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>{html.escape(title)} ({device})</title>
<link rel="stylesheet" href="https://trmnl.com/css/latest/plugins.css">
<script src="https://trmnl.com/js/latest/plugins.js"></script>
<style>
  body {{ margin: 0; padding: 24px; background: #9a9a9a; }}
  .screen {{ width: {width}px; height: {height}px; margin: 0 auto; background: #fff; overflow: hidden; }}
  .view {{ width: 100%; height: 100%; }}
</style>
</head>
<body>
<div class="{classes}"><div class="view view--full">
{markup}
</div></div>
</body>
</html>
"""


def write_previews(
    merge_variables: dict[str, Any], name: str, out_dir: Path, devices: tuple[str, ...] = ("og", "x")
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for device in devices:
        path = out_dir / f"{name}-{device}.html"
        path.write_text(render_page(merge_variables, device, title=name))
        paths.append(path)
    return paths
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest tests/test_template.py -v`
Expected: 17 passed

- [ ] **Step 6: Look at it**

```bash
.venv/bin/python -c "
import json, pathlib
from rivian_trmnl.preview import write_previews, PAYLOAD_FIXTURES
for name in ('charging', 'parked_stale'):
    p = json.loads((PAYLOAD_FIXTURES / f'{name}.json').read_text())
    p['image_url'] = 'file://' + str(pathlib.Path('images/r1t.png').resolve())
    p.pop('map_url', None)
    print(*write_previews(p, name, pathlib.Path('preview')), sep='\n')
"
open preview/charging-og.html preview/charging-x.html preview/parked_stale-og.html
```

Expected: layouts matching `mockups/` in structure:
- car photo and name on the left; badge, big charge %, range and battery bar with a limit marker on the right
- three panels (Today, Location, Cabin)
- a black footer with odometer, lock state, Updated time, and `Stale` on `parked_stale`
- the X adds the 4-cell charging grid and four tire pressures

Fine-tuning against the real device happens in Task 13.

- [ ] **Step 7: Commit**

```bash
git add trmnl/full.liquid rivian_trmnl/preview.py tests/test_template.py
git commit -m "Add the TRMNL Liquid template and local HTML preview"
```

---

### Task 11: Command line and redacted captures

**Files:**
- Create: `rivian_trmnl/capture.py`, `rivian_trmnl/__main__.py`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `app.run_cycle`/`run_forever`/`default_deps`/`mask_vin` (Task 9), `RivianSource`/`login`/`SourceError` (Task 7), `Store` (Task 6), `write_previews`/`PAYLOAD_FIXTURES` (Task 10), `load_config`/`ConfigError` (Task 1), `encode` (Task 5).
- Produces:
  - CLI: `python -m rivian_trmnl [--config PATH] [--data DIR] [-v] {login,run,once [--dry-run],preview [--fixture NAME|live] [--device og|x] [--out DIR],capture}`
  - `main(argv) -> int` exit codes: 0 ok, 1 Rivian failure, 2 config or usage error, 130 interrupted
  - `configure_logging(verbose)`, `build_parser()`, `COMMANDS`
  - `capture.redact(raw) -> dict`, `capture.write_capture(raws, data_dir, now) -> list[Path]`

`capture` asks for every field and topic the library knows (`rivian.const.VEHICLE_STATE_PROPERTIES`, `rivian.parallax.PARALLAX_RVMS`), so captures reveal fields that are new or changed. Field bisection drops the ones Rivian rejects.

- [ ] **Step 1: Write the failing tests**

`tests/test_cli.py`:

```python
import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FakeHttp, FakeSource

from rivian_trmnl import __main__ as cli
from rivian_trmnl.app import Deps
from rivian_trmnl.capture import REDACTED_VIN, redact, write_capture
from rivian_trmnl.snapshot import RawVehicleData
from rivian_trmnl.store import Store

RAW = json.loads((Path(__file__).parent / "fixtures" / "raw" / "r2_plugged_in.json").read_text())

CONFIG = """\
timezone: America/New_York
image_base_url: https://example.com/images
vehicles:
  - vin: TESTVIN0000000001
    webhook_url: https://usetrmnl.com/api/custom_plugins/aaaa
"""


def test_rivian_library_logger_is_silenced():
    cli.configure_logging(verbose=True)

    assert logging.getLogger("rivian").getEffectiveLevel() == logging.CRITICAL
    assert logging.getLogger("rivian.rivian").getEffectiveLevel() == logging.CRITICAL


def test_preview_fixture_writes_html(tmp_path, capsys):
    code = cli.main(["preview", "--fixture", "charging", "--device", "og", "--out", str(tmp_path)])

    assert code == 0
    page = (tmp_path / "charging-og.html").read_text()
    assert "CHARGING" in page
    assert capsys.readouterr().out.strip().endswith("charging-og.html")


def test_preview_unknown_fixture_lists_choices(tmp_path, capsys):
    assert cli.main(["preview", "--fixture", "nope", "--out", str(tmp_path)]) == 2
    assert "charging" in capsys.readouterr().err


def test_missing_config_is_a_friendly_error(tmp_path, capsys):
    assert cli.main(["--config", str(tmp_path / "config.yaml"), "once", "--dry-run"]) == 2
    assert "config.example.yaml" in capsys.readouterr().err


def test_once_dry_run_prints_payloads_without_pushing(tmp_path, monkeypatch, capsys):
    (tmp_path / "config.yaml").write_text(CONFIG)
    store = Store(tmp_path / "data")
    store.save_tokens({"user_session_token": "u"})
    http = FakeHttp()
    source = FakeSource({"TESTVIN0000000001": RawVehicleData.from_dict(RAW)})

    @asynccontextmanager
    async def fake_deps(data_dir):
        yield Deps(store=store, open_source=source.opener(), post=http.post, fetch_json=http.fetch_json)

    monkeypatch.setattr(cli.app, "default_deps", fake_deps)

    code = cli.main(["--config", str(tmp_path / "config.yaml"), "--data", str(tmp_path / "data"), "once", "--dry-run"])

    out = capsys.readouterr().out
    assert code == 0
    assert "# …0001:" in out and "bytes" in out
    assert '"state": "plugged_in"' in out
    assert http.posts == []


def test_capture_requires_a_session(tmp_path, capsys):
    assert cli.main(["--data", str(tmp_path), "capture"]) == 1
    assert "login" in capsys.readouterr().err


def test_redact_removes_identifying_data():
    data = json.loads(json.dumps(RAW))
    data["vehicle"]["vin"] = "7PDREALVIN0123456"
    data["vehicle"]["id"] = "01-9876543210"
    data["state"]["activeDriverName"] = {"timeStamp": "t", "value": "Real Name"}
    data["parallax"]["dynamics.vehicle.gnss"]["gnssLocation"].update(latitude=40.0, longitude=-83.0)

    out = redact(RawVehicleData.from_dict(data))

    text = json.dumps(out)
    assert "7PDREALVIN0123456" not in text and "9876543210" not in text and "Real Name" not in text
    assert "40.0" not in text and "-83.0" not in text
    assert out["vehicle"]["vin"] == REDACTED_VIN
    assert out["parallax"]["energy.high_voltage.battery_state"] == RAW["parallax"]["energy.high_voltage.battery_state"]


def test_write_capture_names_files_by_model_and_vin_suffix(tmp_path):
    raw = RawVehicleData.from_dict(RAW)

    paths = write_capture([raw], tmp_path, datetime(2026, 10, 7, 12, 0, tzinfo=UTC))

    assert [p.relative_to(tmp_path).as_posix() for p in paths] == ["captures/20261007T120000Z/r2-0001.json"]
    assert json.loads(paths[0].read_text())["vehicle"]["vin"] == REDACTED_VIN


@pytest.mark.parametrize("command", ["login", "run", "once", "preview", "capture"])
def test_every_command_is_wired(command):
    assert command in cli.COMMANDS
    assert cli.build_parser().parse_args(([command])).command == command
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest tests/test_cli.py -v`
Expected: collection error, `ModuleNotFoundError: No module named 'rivian_trmnl.capture'`

- [ ] **Step 3: Implement redacted captures**

`rivian_trmnl/capture.py`:

```python
"""Record raw Rivian data for diagnosis and new test fixtures, with identifying data removed."""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .snapshot import RawVehicleData

REDACTED = "REDACTED"
REDACTED_VIN = "TESTVIN0000000001"
REDACTED_COORDS = (35.5951, -82.5515)  # downtown Asheville, matches the test fixtures


def redact(raw: RawVehicleData) -> dict[str, Any]:
    """Copy of raw data safe to commit: no VIN, vehicle id, driver name, or real coordinates."""
    data = copy.deepcopy(raw.to_dict())
    data["vehicle"]["vin"] = REDACTED_VIN
    data["vehicle"]["id"] = REDACTED
    gnss = (data["parallax"].get("dynamics.vehicle.gnss") or {}).get("gnssLocation")
    if gnss:
        gnss["latitude"], gnss["longitude"] = REDACTED_COORDS
    for key in ("activeDriverName", "gnssLocation"):
        if data["state"].get(key):
            data["state"][key] = None
    return data


def write_capture(raws: list[RawVehicleData], data_dir: Path, now: datetime) -> list[Path]:
    out_dir = data_dir / "captures" / now.strftime("%Y%m%dT%H%M%SZ")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for raw in raws:
        model = ((raw.vehicle.get("vehicle") or {}).get("model") or "unknown").lower()
        path = out_dir / f"{model}-{raw.vehicle.get('vin', '????')[-4:]}.json"
        path.write_text(json.dumps(redact(raw), indent=2, sort_keys=True) + "\n")
        paths.append(path)
    return paths
```

- [ ] **Step 4: Implement the CLI**

`rivian_trmnl/__main__.py`:

```python
"""Command line: login, run, once, preview, capture."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from rivian.const import VEHICLE_STATE_PROPERTIES
from rivian.parallax import PARALLAX_RVMS

from . import app
from .capture import write_capture
from .config import ConfigError, load_config
from .payload import encode
from .preview import PAYLOAD_FIXTURES, write_previews
from .rivian_source import RivianSource, SourceError, login
from .store import Store

log = logging.getLogger("rivian_trmnl")


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # rivian-python-client logs raw exceptions, which include session tokens. Never let them through.
    logging.getLogger("rivian").setLevel(logging.CRITICAL)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rivian_trmnl", description="Rivian status for TRMNL displays")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="log in to Rivian (email, password, one-time code) and list vehicles")
    sub.add_parser("run", help="poll forever (container default)")
    once = sub.add_parser("once", help="run one poll cycle")
    once.add_argument("--dry-run", action="store_true", help="print payloads instead of pushing")
    preview = sub.add_parser("preview", help="render the TRMNL template to HTML files")
    preview.add_argument("--fixture", default="charging", help='payload fixture name, or "live" for a dry run')
    preview.add_argument("--device", choices=["og", "x"], help="default: both")
    preview.add_argument("--out", type=Path, default=Path("preview"))
    sub.add_parser("capture", help="save redacted raw Rivian data to data/captures/")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.verbose)
    try:
        return COMMANDS[args.command](args)
    except ConfigError as ex:
        print(f"Config error: {ex}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def cmd_login(args: argparse.Namespace) -> int:
    email = input("Rivian email: ").strip()
    password = getpass.getpass("Rivian password: ")

    async def go() -> list[dict]:
        tokens = await login(email, password, lambda: input("One-time code: ").strip())
        Store(args.data).save_tokens(tokens)
        async with RivianSource(tokens) as source:
            return await source.vehicles()

    try:
        vehicles = asyncio.run(go())
    except SourceError as ex:
        print(f"Login failed: {ex}", file=sys.stderr)
        return 1
    print(f"Logged in. Session saved to {args.data / 'tokens.json'}.\nVehicles on this account:")
    for v in vehicles:
        info = v.get("vehicle") or {}
        print(f"  {v.get('name') or '(unnamed)'}  {info.get('model')} {info.get('modelYear')}  VIN {v['vin']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)

    async def go() -> None:
        async with app.default_deps(args.data) as deps:
            await app.run_forever(cfg, deps)

    asyncio.run(go())
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)

    async def go() -> dict:
        async with app.default_deps(args.data) as deps:
            return await app.run_cycle(cfg, deps, dry_run=args.dry_run)

    payloads = asyncio.run(go())
    if args.dry_run:
        for vin, payload in payloads.items():
            print(f"# {app.mask_vin(vin)}: {len(encode(payload))} bytes")
            print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    if args.fixture == "live":
        cfg = load_config(args.config)

        async def go() -> dict:
            async with app.default_deps(args.data) as deps:
                return await app.run_cycle(cfg, deps, dry_run=True)

        payloads = list(asyncio.run(go()).values())
    else:
        path = PAYLOAD_FIXTURES / f"{args.fixture}.json"
        if not path.exists():
            names = ", ".join(sorted(p.stem for p in PAYLOAD_FIXTURES.glob("*.json")))
            print(f"Unknown fixture {args.fixture!r}. Available: {names}, live", file=sys.stderr)
            return 2
        payloads = [json.loads(path.read_text())]

    devices = (args.device,) if args.device else ("og", "x")
    for i, payload in enumerate(payloads):
        name = args.fixture if len(payloads) == 1 else f"{args.fixture}-{i + 1}"
        for path in write_previews(payload, name, args.out, devices):
            print(path)
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    tokens = Store(args.data).load_tokens()
    if tokens is None:
        print("No Rivian session saved; run login first.", file=sys.stderr)
        return 1

    async def go() -> list:
        # Ask for everything the library knows about, so captures reveal new or changed fields.
        async with RivianSource(tokens, fields=VEHICLE_STATE_PROPERTIES, topics=PARALLAX_RVMS) as source:
            return [await source.fetch(v) for v in await source.vehicles()]

    try:
        raws = asyncio.run(go())
    except SourceError as ex:
        print(f"Capture failed: {ex}", file=sys.stderr)
        return 1
    for path in write_capture(raws, args.data, datetime.now(UTC)):
        print(path)
    return 0


COMMANDS = {
    "login": cmd_login,
    "run": cmd_run,
    "once": cmd_once,
    "preview": cmd_preview,
    "capture": cmd_capture,
}

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: Run the whole suite**

Run: `.venv/bin/python -m pytest -v`
Expected: 167 passed

- [ ] **Step 6: Smoke-test the CLI**

Run: `.venv/bin/python -m rivian_trmnl --help && .venv/bin/python -m rivian_trmnl preview --fixture driving`
Expected: usage text listing the five commands, then the paths `preview/driving-og.html` and `preview/driving-x.html`.

- [ ] **Step 7: Commit**

```bash
git add rivian_trmnl/capture.py rivian_trmnl/__main__.py tests/test_cli.py
git commit -m "Add CLI: login, run, once, preview, capture"
```

---

### Task 12: Docker packaging and README

**Files:**
- Create: `Dockerfile`, `docker-compose.yaml`, `.dockerignore`, `README.md`

**Interfaces:**
- Consumes: the CLI (Task 11). The image's entry point is `python -m rivian_trmnl` and its default command is `run`.
- Produces:
  - Compose service `rivian-trmnl`, mounting `./config.yaml` (read-only), `./data` and `./preview`, and passing `MAPBOX_TOKEN` through.
  - A README covering setup, commands and troubleshooting.

Docker was not available on the planning machine, so this task's verification runs wherever Docker is (the home server).

- [ ] **Step 1: Write the deployment files**

`Dockerfile`:

```dockerfile
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY rivian_trmnl/ rivian_trmnl/
COPY trmnl/ trmnl/
COPY tests/fixtures/payloads/ tests/fixtures/payloads/

ENTRYPOINT ["python", "-m", "rivian_trmnl"]
CMD ["run"]
```

`docker-compose.yaml`:

```yaml
services:
  rivian-trmnl:
    build: .
    restart: unless-stopped
    command: run
    environment:
      - MAPBOX_TOKEN=${MAPBOX_TOKEN:-}
    volumes:
      - ./config.yaml:/app/config.yaml:ro
      - ./data:/app/data
      - ./preview:/app/preview
```

`.dockerignore`:

```text
.git
.venv
spike
data
preview
mockups
images
docs
.superpowers
config.yaml
smartcar.yaml
**/__pycache__
.pytest_cache
```

- [ ] **Step 2: Write the README**

`README.md`:

````markdown
# Rivian for TRMNL

Shows your Rivian's charge, range, charging status, location, cabin temperature, tires, lock state and miles driven today on a [TRMNL](https://usetrmnl.com) e-ink display. Works with R1T, R1S, R2 and R3, on TRMNL OG and TRMNL X.

A small service on your own machine reads Rivian's (unofficial) cloud API every 30 minutes and pushes about 1 KB of JSON to a TRMNL private plugin. TRMNL renders it with the Liquid template in `trmnl/full.liquid`. Nothing needs to reach your machine from the internet.

> Rivian has no public API. This uses the same API as the Rivian app via [rivian-python-client](https://github.com/bretterer/rivian-python-client). Rivian can change or block it at any time.

## Setup

You need Docker, a TRMNL account, and (optionally) a free [Mapbox](https://account.mapbox.com) token for the address, city and map.

1. **Host the car photos.** TRMNL's servers load the photo by URL, so `images/` must be reachable on the public internet. The simplest way is a public GitHub repository: use `https://raw.githubusercontent.com/<user>/<repo>/main/images` as `image_base_url`.

2. **Configure.**
   ```bash
   cp config.example.yaml config.yaml
   ```
   Set `timezone` and `image_base_url`. For Mapbox, create a **public** token limited to the Geocoding and Static Images scopes and put it in `mapbox_token` (or the `MAPBOX_TOKEN` environment variable).

3. **Log in to Rivian.** Consider creating a guest driver account in the Rivian app for this, instead of using your own login.
   ```bash
   docker compose run --rm rivian-trmnl login
   ```
   Enter your email, password and the one-time code. Your password is not saved; a session is stored in `data/tokens.json`. The command lists your vehicles and VINs.

4. **Create one TRMNL plugin per vehicle.** In TRMNL: *Plugins → Private Plugin → New*, strategy **Webhook**. Open the **Markup Editor**, paste all of `trmnl/full.liquid` into the **Full** layout, and save. Copy the plugin's **webhook URL**.

5. **Add vehicles to `config.yaml`:** each VIN with its webhook URL.

6. **Check, then start.**
   ```bash
   docker compose run --rm rivian-trmnl once --dry-run   # prints each payload and its size
   docker compose up -d
   ```
   Add the plugin to your device's playlist. The first screen appears after the next device refresh.

## Commands

| Command | What it does |
|---|---|
| `login` | Log in to Rivian and list vehicles. |
| `run` | Poll forever (the container's default). |
| `once [--dry-run]` | One poll. `--dry-run` prints payloads instead of pushing. |
| `preview [--fixture NAME\|live] [--device og\|x]` | Writes HTML previews of the template to `preview/`. |
| `capture` | Saves redacted raw Rivian data to `data/captures/` for troubleshooting. |

Run any of them with `docker compose run --rm rivian-trmnl <command>`.

## When something goes wrong

- **The display says "Rivian login needed."** Your Rivian session expired. Run `docker compose run --rm rivian-trmnl login`. The display recovers on the next poll.
- **"Stale" in the footer.** The service hasn't reached Rivian for over two hours (`stale_threshold_minutes`). Check `docker compose logs rivian-trmnl`.
- **A value shows "—".** Rivian didn't report it. If it never appears, run `capture` and open an issue with the file (it has no VIN or location).

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m rivian_trmnl preview --fixture charging   # open preview/charging-og.html
```
````

- [ ] **Step 3: Build and smoke-test the image (on a machine with Docker)**

```bash
docker compose build
docker compose run --rm rivian-trmnl --help
docker compose run --rm rivian-trmnl preview --fixture charging
ls preview/
```

Expected:
- The build succeeds.
- Usage text lists `login,run,once,preview,capture`.
- `preview/charging-og.html` and `preview/charging-x.html` exist on the host.

If Docker isn't available where you're working, skip this step and note it in the commit message. Task 13 runs it on the server.

- [ ] **Step 4: Commit**

```bash
git add Dockerfile docker-compose.yaml .dockerignore README.md
git commit -m "Add Docker packaging and README"
```

---

### Task 13: Live verification and confirming provisional values

This task needs the owner (Rivian login and one-time code, the TRMNL dashboard, the physical devices), and the car in specific states: charging, then driving. It can be spread over several days. Each step ends with a commit when it changed something.

**Files:**
- Modify (only as the captures dictate): `rivian_trmnl/snapshot.py` (`PLUG_CONNECTED`, `NO_PLACE_VALUES`, charging field sources and units), `rivian_trmnl/derive.py` (`DRIVING_GEARS`, `DRIVING_POWER_STATES`, `CHARGING_CHARGER_STATES`, `PLUGGED_CHARGER_STATES`), `trmnl/full.liquid` (visual fixes)
- Create: `tests/fixtures/raw/r2_charging.json`, `tests/fixtures/raw/r2_driving.json`
- Test: `tests/test_snapshot.py` (append)

**Interfaces:**
- Consumes: the whole application.
- Produces: confirmed constants and two new raw fixtures. No interface changes.

- [ ] **Step 1: Publish the images and configure**

1. Make the car photos publicly reachable, for example by pushing `images/` to a public GitHub repository. Then check that `curl -sI <image_base_url>/r2.png` returns `HTTP/2 200`.
2. Run `cp config.example.yaml config.yaml` and set `timezone`, `image_base_url` and `mapbox_token`.

- [ ] **Step 2: Log in and check a dry run**

```bash
docker compose run --rm rivian-trmnl login      # owner types email, password, one-time code
docker compose run --rm rivian-trmnl once --dry-run
```

Put the printed VIN in `config.yaml` first; the webhook URL can be any `https://` placeholder for the dry run. Expected:
- one payload per vehicle, under 2048 bytes
- `state` matches reality (`plugged_in` or `parked`)
- `soc` and `range_mi` agree with the Rivian app within 1%/2 mi
- `place` reads "Home" when at home
- `odometer` matches the app

- [ ] **Step 3: Create the TRMNL plugin and push for real**

1. In TRMNL, create a Private Plugin with the Webhook strategy. Paste all of `trmnl/full.liquid` into the **Full** layout's Markup Editor and save.
2. Put the webhook URL in `config.yaml`.
3. Run `docker compose run --rm rivian-trmnl once`, then refresh the plugin preview in TRMNL and force a device refresh.
4. Compare the OG and X screens with `mockups/`.

If something needs adjusting (sizes, spacing, image cropping), edit `trmnl/full.liquid`, re-run `.venv/bin/python -m pytest tests/test_template.py`, paste the template again, and push again. Then commit:

```bash
git add trmnl/full.liquid
git commit -m "Tune TRMNL template against OG and X devices"
```

- [ ] **Step 4: Start the service**

Run: `docker compose up -d && docker compose logs -f rivian-trmnl`
Expected: one log line per cycle and a push every 30 minutes. No tokens, full webhook URLs or coordinates in the log.

- [ ] **Step 5: Capture while charging and confirm the charging values**

While the car is **actively charging** (not merely plugged in at its limit), note what the Rivian app shows (kW, miles added, time to full), then run:

```bash
docker compose run --rm rivian-trmnl capture
```

Open the printed `data/captures/<time>/r2-xxxx.json` and confirm or correct each provisional value:

| Constant / mapping | Where | What to check in the capture |
|---|---|---|
| `CHARGING_CHARGER_STATES` | `derive.py` | `state.chargerState.value` while charging (expected `charging_active`). Put the observed value in the set. |
| `PLUG_CONNECTED` | `snapshot.py` | `parallax["charging.session.status"].plugConnectionStatus`. Set the constant to the observed value. |
| `charge_power_kw` source and unit | `snapshot.py` `build_snapshot` | `parallax["energy_edge_compute.graphs.charge_session_breakdown"].power` against the app's kW. If it's in W (about 1000× the app), divide by 1000. If it's missing, find the topic and key that match the app's kW and read from there. |
| `energy_added_kwh` | same | `…charge_session_breakdown.totalChargedEnergy` against the app's energy added. |
| `time_to_full_min` unit | same | `parallax["charging.session.time_estimation"].timeToEndOfCharge` or `state.timeToEndOfCharge.value` against the app's time to full. If it's in seconds, divide by 60. |

Copy the capture to `tests/fixtures/raw/r2_charging.json`, keeping only the `vehicle`, `state` and `parallax` keys (it's already redacted). Then append to `tests/test_snapshot.py`:

```python
def test_r2_charging_capture_reads_as_charging():
    from rivian_trmnl.derive import CHARGING, display_state

    snap = build_snapshot(load_raw("r2_charging"))

    assert display_state(snap) == CHARGING
    assert snap.plugged_in is True
    assert snap.charge_power_kw is not None and 0 < snap.charge_power_kw < 400
    assert snap.time_to_full_min is not None and 0 < snap.time_to_full_min < 48 * 60
```

Run: `.venv/bin/python -m pytest -v`
Expected: all pass. If the new test fails, the constants or units in the table above still need correcting. Fix the code, not the test.

```bash
git add rivian_trmnl/snapshot.py rivian_trmnl/derive.py tests/test_snapshot.py tests/fixtures/raw/r2_charging.json
git commit -m "Confirm charging values from a real R2 capture"
```

- [ ] **Step 6: Capture while driving and confirm the driving values**

With a passenger running the command (or from a laptop on a phone hotspot) while the car is **in Drive**:

```bash
docker compose run --rm rivian-trmnl capture
```

In the capture, read `state.gearStatus.value` and `parallax["vehicle.power.state"].powerState`. Add the observed values to `DRIVING_GEARS` or `DRIVING_POWER_STATES` in `derive.py` (lower-case). Also note `state.geoLocation.value` away from a saved place: if it's a non-empty "no place" marker, add it to `NO_PLACE_VALUES` in `snapshot.py`.

Copy the capture to `tests/fixtures/raw/r2_driving.json` (keys `vehicle`, `state`, `parallax`) and append to `tests/test_snapshot.py`:

```python
def test_r2_driving_capture_reads_as_driving():
    from rivian_trmnl.derive import DRIVING, display_state

    snap = build_snapshot(load_raw("r2_driving"))

    assert display_state(snap) == DRIVING
    assert snap.place_name is None or snap.place_name != ""
```

Run: `.venv/bin/python -m pytest -v`
Expected: all pass.

```bash
git add rivian_trmnl/snapshot.py rivian_trmnl/derive.py tests/test_snapshot.py tests/fixtures/raw/r2_driving.json
git commit -m "Confirm driving values from a real R2 capture"
```

- [ ] **Step 7: Overnight check**

The morning after the service has run overnight with the car asleep, check that the display does **not** show `Stale`, that "Today" reset to 0 after midnight, and that "Yesterday" equals the previous day's driving.
