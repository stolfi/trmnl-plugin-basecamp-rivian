"""Persistence in the data/ directory: Rivian session tokens and per-vehicle state."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .derive import Mileage
from .location import Geo, Parked
from .snapshot import VehicleSnapshot
from .usage import Usage

log = logging.getLogger(__name__)


@dataclass
class VehicleRecord:
    snapshot: VehicleSnapshot | None = None
    fetched_at: datetime | None = None  # last successful Rivian fetch
    mileage: Mileage | None = None
    daily_miles: dict[date, float] = field(default_factory=dict)  # finished days; unknown days are absent
    usage: Usage | None = None
    parked: Parked | None = None
    geo: Geo | None = None
    auth_error_pushed: bool = False  # the "login needed" payload was already sent

    def to_dict(self) -> dict[str, Any]:
        return {
            "snapshot": self.snapshot.to_dict() if self.snapshot else None,
            "fetched_at": self.fetched_at.isoformat() if self.fetched_at else None,
            "mileage": self.mileage.to_dict() if self.mileage else None,
            "daily_miles": {day.isoformat(): miles for day, miles in self.daily_miles.items()},
            "usage": self.usage.to_dict() if self.usage else None,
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
            daily_miles={date.fromisoformat(day): miles for day, miles in (data.get("daily_miles") or {}).items()},
            usage=Usage.from_dict(data["usage"]) if data.get("usage") else None,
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
