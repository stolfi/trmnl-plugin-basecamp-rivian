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
from .derive import local_date, record_days, roll_mileage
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
from .snapshot import RawVehicleData, VehicleSnapshot, build_snapshot
from .store import Store, VehicleRecord
from .trmnl import Post, PushResult, aiohttp_post, push
from .usage import track_usage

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
        raw = raw_by_vin.get(vehicle.vin)
        if raw is not None:
            try:
                await _update_record(record, raw, cfg, deps, now)
            except Exception as ex:  # keep showing the last good data; it turns Stale on its own
                log.warning("Could not use new data for %s: %s", mask_vin(vehicle.vin), type(ex).__name__)
        try:
            payloads[vehicle.vin] = payload = _payload_for(record, vehicle, cfg, now, auth_error)
            if not dry_run:
                await _push(record, vehicle, payload, auth_error, deps)
        except Exception as ex:  # one vehicle's failure must not stop the others (type only: messages may hold secrets)
            log.warning("Updating vehicle %s failed: %s", mask_vin(vehicle.vin), type(ex).__name__)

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
    except Exception as ex:  # unexpected library or response error: treat as an outage, re-push the cache
        log.warning("Rivian unavailable: unexpected %s", type(ex).__name__)
    return raw_by_vin, False


async def _update_record(record: VehicleRecord, raw: RawVehicleData, cfg: Config, deps: Deps, now: datetime) -> None:
    snap = build_snapshot(raw)
    prev, prev_fetched_at = record.snapshot, record.fetched_at
    prev_odometer = prev.odometer_mi if prev else None
    if prev and not snap.images:
        snap.images = prev.images
    comparable = snap.odometer_mi is not None and prev_odometer is not None
    unmoved = comparable and snap.odometer_mi == prev_odometer
    if unmoved:
        _keep_location(snap, prev)
    elif comparable and snap.lat is None:
        record.parked = record.geo = None  # it moved and we don't know where to
    record.snapshot = snap
    record.fetched_at = now
    if snap.odometer_mi is not None:
        recent = prev_fetched_at is not None and now - prev_fetched_at <= timedelta(minutes=cfg.stale_threshold_minutes)
        unbroken = unmoved or recent
        today = local_date(now, cfg.timezone)
        max_gap = timedelta(minutes=cfg.stale_threshold_minutes)
        record.usage = track_usage(record.usage, snap, now, today, max_gap)
        record.daily_miles = record_days(
            record.daily_miles, record.mileage, snap.odometer_mi, today, unbroken=unbroken
        )
        record.mileage = roll_mileage(record.mileage, snap.odometer_mi, today, unbroken=unbroken)
    if snap.lat is not None and snap.lng is not None:
        record.parked = track_parked(record.parked, snap.lat, snap.lng, now)
        if cfg.mapbox_token and needs_geocode(record.geo, snap.lat, snap.lng):
            try:
                record.geo = await reverse_geocode(snap.lat, snap.lng, cfg.mapbox_token, deps.fetch_json)
            except GeocodeError as ex:
                log.warning("Reverse geocoding failed (%s); keeping the last known place", ex)


def _keep_location(snap: VehicleSnapshot, prev: VehicleSnapshot) -> None:
    """Rivian reports no location while the car sleeps. If it hasn't moved, the last known one still holds."""
    if snap.lat is None or snap.lng is None:
        if snap.place_name is None:
            snap.place_name = prev.place_name
        snap.lat, snap.lng = prev.lat, prev.lng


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
        daily_miles=record.daily_miles,
        usage=record.usage,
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
