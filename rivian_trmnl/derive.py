"""Display state, miles-today rollover, derived ranges, and display formatting."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .snapshot import VehicleSnapshot

WEEK = 7  # days in the miles chart, today included

DRIVING = "driving"
CHARGING = "charging"
PLUGGED_IN = "plugged_in"
PARKED = "parked"

# Provisional values, confirmed from real captures in the live-verification task.
DRIVING_GEARS = {"drive", "reverse", "d", "r"}
DRIVING_POWER_STATES = {"drive", "go"}
CHARGING_CHARGER_STATES = {"charging_active"}
# Not "charging_ready": owners see it with no cable attached too, so it says nothing about the plug.
PLUGGED_CHARGER_STATES = {
    "charging_active",
    "charging_complete",
    "charging_connecting",
    "charging_user_stopped",
}


def display_state(snap: VehicleSnapshot) -> str:
    if (snap.gear or "").lower() in DRIVING_GEARS or (snap.power_state or "").lower() in DRIVING_POWER_STATES:
        return DRIVING
    if snap.plugged_in is False:  # charger state and power can be left over from the last session
        return PARKED
    # Power alone counts only when there is no charger state to contradict it.
    if snap.charger_state in CHARGING_CHARGER_STATES or (snap.charger_state is None and (snap.charge_power_kw or 0) > 0):
        return CHARGING
    if snap.plugged_in is True or (snap.plugged_in is None and snap.charger_state in PLUGGED_CHARGER_STATES):
        return PLUGGED_IN
    return PARKED


@dataclass(frozen=True)
class Mileage:
    """Odometer reading at the start of `day` (local), plus yesterday's total if known.

    `complete` is False when driving earlier that day may have been missed, so its total is unknown.
    """

    day: date
    baseline_mi: float
    yesterday_mi: float | None = None
    complete: bool = True

    def today_mi(self, odometer_mi: float) -> float:
        return max(0.0, odometer_mi - self.baseline_mi)

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day.isoformat(),
            "baseline_mi": self.baseline_mi,
            "yesterday_mi": self.yesterday_mi,
            "complete": self.complete,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Mileage:
        return cls(date.fromisoformat(data["day"]), data["baseline_mi"], data.get("yesterday_mi"), data.get("complete") is True)


def roll_mileage(prev: Mileage | None, odometer_mi: float, today: date, *, unbroken: bool = True) -> Mileage:
    """Advance the miles-today baseline. The first reading of a new local day becomes its baseline.

    `unbroken` means no driving can have been missed since the previous reading.
    """
    if prev is None or prev.day > today:
        return Mileage(today, odometer_mi, complete=False)
    if prev.day == today:
        if odometer_mi < prev.baseline_mi:  # odometer cannot go backwards; rebase on bad data
            return Mileage(today, odometer_mi, prev.yesterday_mi, prev.complete)
        return prev
    if prev.day == today - timedelta(days=1):
        yesterday = max(0.0, odometer_mi - prev.baseline_mi) if prev.complete and unbroken else None
        return Mileage(today, odometer_mi, yesterday, unbroken)
    return Mileage(today, odometer_mi, complete=unbroken)  # gap of 2+ days: yesterday's total is unknown


def record_days(
    history: dict[date, float], prev: Mileage | None, odometer_mi: float, today: date, *, unbroken: bool
) -> dict[date, float]:
    """Add the totals of days that ended since `prev`. Days that may have missed driving stay out (unknown)."""
    history = dict(history)
    if prev is not None and prev.day < today and unbroken:
        if prev.complete:
            history[prev.day] = prev.today_mi(odometer_mi)
        # `unbroken` over whole skipped days means the odometer never changed.
        for n in range(1, (today - prev.day).days):
            history[prev.day + timedelta(days=n)] = 0.0
    return {day: miles for day, miles in history.items() if today - timedelta(days=WEEK - 1) <= day < today}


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
