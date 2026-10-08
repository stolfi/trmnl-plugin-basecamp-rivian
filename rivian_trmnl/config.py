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
        webhook_url = str(entry["webhook_url"]).strip().rstrip("/")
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
