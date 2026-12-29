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
    """Copy of raw data safe to commit: no VIN, vehicle id, vehicle or driver name, or real coordinates."""
    data = copy.deepcopy(raw.to_dict())
    # Rivian repeats the VIN and ids in nested vehicle details, so keep only what is known to be safe.
    info = raw.vehicle.get("vehicle")
    info = info if isinstance(info, dict) else {}
    data["vehicle"] = {
        "id": REDACTED,
        "vin": REDACTED_VIN,
        "name": REDACTED,
        "vehicle": {key: info.get(key) for key in ("model", "modelYear")},
    }
    gnss = (data["parallax"].get("dynamics.vehicle.gnss") or {}).get("gnssLocation")
    if gnss:
        gnss["latitude"], gnss["longitude"] = REDACTED_COORDS
    data["images"] = {}  # links to pictures of this particular car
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
