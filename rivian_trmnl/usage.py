"""Last drive, measured efficiency and battery loss while parked, worked out from successive polls.

Rivian provides no trip history, so everything here compares one poll with the next. Two drives with no
stationary poll between them count as one.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

from .derive import CHARGING, PLUGGED_IN, display_state
from .snapshot import VehicleSnapshot

HISTORY_DAYS = 30
MIN_MILES = 10  # the odometer moves in 1 km steps, so short totals are too coarse to divide by
MAX_MI_PER_KWH = 8  # better than any Rivian manages: energy was added during the interval
MIN_IDLE = timedelta(hours=1)


@dataclass(frozen=True)
class Usage:
    at: datetime  # when the readings below were taken
    odometer_mi: float
    soc: float | None
    state: str
    still_since: datetime
    idle_since: datetime | None = None  # parked and unplugged since
    idle_soc: float | None = None
    drive_mi: float | None = None  # the latest drive
    drive_end: datetime | None = None
    drive_open: bool = False  # the latest interval included driving
    days: dict[date, tuple[float, float]] = field(default_factory=dict)  # day -> measured (miles, kWh)

    def mi_per_kwh(self) -> float | None:
        miles = sum(m for m, _ in self.days.values())
        kwh = sum(k for _, k in self.days.values())
        return miles / kwh if miles >= MIN_MILES and kwh > 0 else None

    def idle_loss(self) -> tuple[float, timedelta] | None:
        """Battery percent lost while parked and unplugged, and over how long."""
        if self.idle_since is None or self.idle_soc is None or self.soc is None:
            return None
        elapsed, lost = self.at - self.idle_since, round(self.idle_soc - self.soc, 1)
        return (lost, elapsed) if elapsed >= MIN_IDLE and lost > 0 else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "at": self.at.isoformat(),
            "odometer_mi": self.odometer_mi,
            "soc": self.soc,
            "state": self.state,
            "still_since": self.still_since.isoformat(),
            "idle_since": self.idle_since.isoformat() if self.idle_since else None,
            "idle_soc": self.idle_soc,
            "drive_mi": self.drive_mi,
            "drive_end": self.drive_end.isoformat() if self.drive_end else None,
            "drive_open": self.drive_open,
            "days": {day.isoformat(): list(totals) for day, totals in self.days.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Usage:
        def when(key: str) -> datetime | None:
            return datetime.fromisoformat(data[key]) if data.get(key) else None

        return cls(
            at=datetime.fromisoformat(data["at"]),
            odometer_mi=data["odometer_mi"],
            soc=data.get("soc"),
            state=data["state"],
            still_since=datetime.fromisoformat(data["still_since"]),
            idle_since=when("idle_since"),
            idle_soc=data.get("idle_soc"),
            drive_mi=data.get("drive_mi"),
            drive_end=when("drive_end"),
            drive_open=bool(data.get("drive_open")),
            days={date.fromisoformat(d): (t[0], t[1]) for d, t in (data.get("days") or {}).items()},
        )


def track_usage(
    prev: Usage | None, snap: VehicleSnapshot, now: datetime, today: date, max_gap: timedelta
) -> Usage | None:
    """Fold one poll into the running totals. Without an odometer reading, nothing changes."""
    if snap.odometer_mi is None:
        return prev
    state = display_state(snap)
    plugged = state in (PLUGGED_IN, CHARGING)
    idle = {"idle_since": None if plugged else now, "idle_soc": None if plugged else snap.soc}
    reading = {"at": now, "odometer_mi": snap.odometer_mi, "soc": snap.soc, "state": state}
    changed = snap.odometer_at if snap.odometer_at and snap.odometer_at <= now else None

    if prev is None or snap.odometer_mi < prev.odometer_mi:
        return Usage(**reading, still_since=changed or now, **idle)

    days = {day: totals for day, totals in prev.days.items() if day > today - timedelta(days=HISTORY_DAYS)}
    miles = snap.odometer_mi - prev.odometer_mi
    if miles == 0:
        rose = snap.soc is not None and prev.idle_soc is not None and snap.soc > prev.idle_soc
        if not plugged and prev.idle_since is not None and prev.idle_soc is not None and not rose:
            idle = {"idle_since": prev.idle_since, "idle_soc": prev.idle_soc}
        return replace(prev, **reading, **idle, drive_open=False, days=days)

    ended = changed if changed and changed > prev.at else now
    if now - prev.at > max_gap:  # may be several drives with charging in between
        return Usage(**reading, still_since=ended, **idle, days=days)

    kwh = _energy_used(prev, snap, plugged, miles)
    if kwh is not None:
        day_miles, day_kwh = days.get(today, (0.0, 0.0))
        days[today] = (round(day_miles + miles, 1), round(day_kwh + kwh, 2))
    return Usage(
        **reading,
        still_since=ended,
        **idle,
        drive_mi=round(miles + (prev.drive_mi or 0.0 if prev.drive_open else 0.0), 1),
        drive_end=ended,
        drive_open=True,
        days=days,
    )


def _energy_used(prev: Usage, snap: VehicleSnapshot, plugged: bool, miles: float) -> float | None:
    """kWh used over an interval with driving, or None when charging may have hidden part of it."""
    if prev.soc is None or snap.soc is None or not snap.pack_kwh or plugged or prev.state == CHARGING:
        return None
    kwh = (prev.soc - snap.soc) / 100 * snap.pack_kwh
    if prev.soc - snap.soc < -1 or (miles > 5 and kwh < miles / MAX_MI_PER_KWH):
        return None
    return kwh
