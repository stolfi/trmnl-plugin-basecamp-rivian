"""Build the TRMNL merge_variables payload: a small, display-ready view of one vehicle."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .config import VehicleConfig
from .derive import (
    CHARGING,
    DRIVING,
    PLUGGED_IN,
    WEEK,
    Mileage,
    display_state,
    format_clock,
    format_duration,
    format_miles,
    local_date,
    miles_per_kwh,
    range_at,
)
from .location import Geo, Parked
from .snapshot import VehicleSnapshot
from .usage import Usage

SCHEMA_VERSION = 1
MAX_PAYLOAD_BYTES = 2048  # self-imposed; TRMNL's limit is 5 KB
IMAGES = {"R1T": "r1t.png", "R1S": "r1s.png", "R2": "r2.png", "R3": "r3.png"}
# Display state -> Rivian picture, following the Rivian app. "Parked" is the default.
VIEWS = {CHARGING: "side-charging", PLUGGED_IN: "side-charging", DRIVING: "in-use"}
DOORS = ("FL", "FR", "RL", "RR")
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
    daily_miles: dict[date, float] = field(default_factory=dict)
    usage: Usage | None = None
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
    efficiency = miles_per_kwh(snap)
    measured = ctx.usage.mi_per_kwh() if ctx.usage else None
    view = VIEWS.get(state, "three-quarter")
    photo = IMAGES.get((snap.model or "").upper())
    payload.update(
        state=state,
        name=snap.name,
        subtitle=" · ".join(str(part) for part in (snap.model, ctx.vehicle.trim, snap.year) if part),
        image_url=snap.images.get(view) or (f"{ctx.image_base_url}/{photo}" if photo else None),
        image_view=view if view in snap.images else None,  # tells the template how to crop Rivian's picture
        soc=snap.soc_pct,
        range_mi=snap.range_mi,
        charge_limit=snap.charge_limit_pct,
        range_at_limit_mi=range_at(snap.range_mi, snap.soc_pct, snap.charge_limit_pct),
        range_at_100_mi=range_at(snap.range_mi, snap.soc_pct, 100),
        energy_kwh=round(snap.soc_pct / 100 * snap.pack_kwh) if snap.soc_pct is not None and snap.pack_kwh else None,
        mi_per_kwh=round(measured or efficiency, 1) if measured or efficiency else None,
        measured=True if measured else None,  # mi_per_kwh comes from real driving, not Rivian's range estimate
        asleep=snap.power_state.lower() == "sleep" if snap.power_state and state != DRIVING else None,
    )

    if state == CHARGING:
        payload["charging"] = {
            "kw": round(snap.charge_power_kw, 1) if snap.charge_power_kw else None,
            "added_mi": round(snap.energy_added_kwh * efficiency) if snap.energy_added_kwh and efficiency else None,
            "full_by": (
                format_clock(ctx.now + timedelta(minutes=snap.time_to_full_min), ctx.tz)
                if snap.time_to_full_min
                else None
            ),
        }

    # Leave the miles out (shown as a dash) rather than show another day's total or a partial one.
    if ctx.mileage and snap.odometer_mi is not None and ctx.mileage.day == local_date(ctx.now, ctx.tz):
        if ctx.mileage.complete:
            payload["today_mi"] = round(ctx.mileage.today_mi(snap.odometer_mi))
        if ctx.mileage.yesterday_mi is not None:
            payload["yesterday_mi"] = round(ctx.mileage.yesterday_mi)

    payload["week"] = _week(ctx.daily_miles, payload.get("today_mi"), local_date(ctx.now, ctx.tz))
    payload["update"] = snap.update_version

    payload["place"] = snap.place_name or (ctx.geo.place if ctx.geo else None)
    payload["city"] = ctx.geo.city if ctx.geo else None
    since = ctx.usage.still_since if ctx.usage else ctx.parked.since if ctx.parked else None
    if since and state != DRIVING:
        payload["parked"] = format_duration(ctx.now - since)
        if ctx.usage and (idle := ctx.usage.idle_loss()):
            payload["idle_loss"] = f"−{idle[0]:.1f}% in {format_duration(idle[1])}"
    if ctx.usage and ctx.usage.drive_mi and ctx.usage.drive_end and state != DRIVING:
        payload["last_drive"] = {
            "mi": max(1, round(ctx.usage.drive_mi)),
            "at": _when(ctx.usage.drive_end, ctx.now, ctx.tz),
        }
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

    payload["closures"] = _closures(snap.closures)
    payload["odometer"] = format_miles(snap.odometer_mi) if snap.odometer_mi is not None else None
    payload["locked"] = snap.locked
    payload["unlocked"] = _unlocked_text(snap.unlocked)
    if ctx.fetched_at:
        payload["updated"] = format_clock(ctx.fetched_at, ctx.tz)
        payload["stale"] = (ctx.now - ctx.fetched_at > ctx.stale_after) or None
    return _drop_empty(payload)


def _when(moment: datetime, now: datetime, tz: ZoneInfo) -> str:
    """The time, with the weekday or date when it wasn't today."""
    day, clock = local_date(moment, tz), format_clock(moment, tz)
    age = (local_date(now, tz) - day).days
    if age == 0:
        return clock
    return f"{day:%a} {clock}" if age < WEEK else f"{day:%b} {day.day}"


def _week(daily: dict[date, float], today_mi: int | None, today: date) -> dict[str, Any] | None:
    """The last 7 days, oldest first, for a bar chart. A day with unknown miles has no "mi"."""
    days = [today - timedelta(days=n) for n in range(WEEK - 1, -1, -1)]
    miles = [round(daily[d]) if d in daily else None for d in days[:-1]] + [today_mi]
    known = [m for m in miles if m is not None]
    if not any(m is not None for m in miles[:-1]):
        return None  # nothing but today: no chart yet
    top = max(known) or 1
    return {
        "days": [
            {"d": d.strftime("%a")[0]} | ({} if m is None else {"mi": m, "h": round(100 * m / top)})
            for d, m in zip(days, miles, strict=True)
        ],
        "total": sum(known) if len(known) == WEEK else None,
    }


def _closures(is_open: dict[str, bool]) -> dict[str, Any] | None:
    """Doors, frunk and trunk as display text. Each is left out when Rivian didn't report it."""
    if not is_open:
        return None
    doors = [k for k in DOORS if k in is_open]
    open_doors = [k for k in doors if is_open[k]]
    trunk = [is_open[k] for k in ("Trunk", "Tailgate") if k in is_open]
    open_names = [k for k, opened in is_open.items() if opened]
    doors_text = None
    if doors:
        doors_text = (" ".join(open_doors) if len(open_doors) <= 2 else f"{len(open_doors)} open") or "Closed"
    return {
        "doors": doors_text,
        "frunk": _open_text(is_open.get("Frunk")),
        "trunk": _open_text(any(trunk) if trunk else None),
        # Only claim everything is closed when Rivian reported all of it.
        "ok": True if doors and "Frunk" in is_open and trunk and not open_names else None,
        "open": ", ".join(open_names) if len(open_names) <= 4 else f"{len(open_names)} closures",
    }


def _open_text(is_open: bool | None) -> str | None:
    return None if is_open is None else "Open" if is_open else "Closed"


def _unlocked_text(names: list[str]) -> str:
    """Name up to two open closures; summarize more, so the footer stays on one line."""
    return ", ".join(names) if len(names) <= 2 else f"{len(names)} closures"


def encode(merge_variables: dict[str, Any]) -> bytes:
    """The exact request body sent to TRMNL."""
    return json.dumps({"merge_variables": merge_variables}, separators=(",", ":"), ensure_ascii=False).encode()


def _drop_empty(value: Any) -> Any:
    """Remove None, empty strings and empty containers, recursively. Keeps False and 0."""
    if isinstance(value, dict):
        cleaned = {k: _drop_empty(v) for k, v in value.items()}
        return {k: v for k, v in cleaned.items() if v is not None and v != "" and v != [] and v != {}}
    return value
