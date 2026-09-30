# Rivian TRMNL Plugin — Design Spec

**Date:** 2026-09-30
**Author:** stolfi

---

## Overview

A self-hosted Python service that polls Rivian's reverse-engineered GraphQL API every 30 minutes, renders vehicle status screens as self-contained HTML, and pushes them to TRMNL's webhook API for display on an e-ink device.

Supports all current Rivian models (R1T, R1S, R2, R3). Designed around one vehicle per TRMNL plugin slot, with multiple plugin slots used to display multiple vehicles independently.

---

## Goals

- Display live Rivian vehicle status on a TRMNL e-ink display (OG and X variants).
- Support all four current Rivian models with model-matched vehicle photos.
- Handle two display states — Charging and Parked — with state-appropriate layouts.
- Require no public IP or port forwarding; all network calls are outbound.
- Be straightforward to self-host via Docker Compose on a home server or cloud VPS.

---

## Architecture

Three logical layers:

```
[Rivian GraphQL API]
        ↑ poll every 30 min (outbound HTTPS)
[Python poller service]
        ↓ POST rendered HTML (outbound HTTPS)
[TRMNL cloud]
        ↑ device polls for next screen (outbound HTTPS from device)
[TRMNL e-ink device]
```

The poller and the TRMNL device never communicate directly. TRMNL's cloud is the intermediary. No inbound ports are needed on the host running the poller.

---

## Data Layer

### Rivian Authentication

Rivian uses a proprietary GraphQL API with email + password + OTP (MFA) authentication. The community library `rivian-python-api` handles the auth flow.

- **First run:** interactive setup script prompts for email/password, Rivian sends an OTP to the user's phone, the script exchanges credentials + OTP for an access token and refresh token, which are saved to `.rivian_tokens.json`.
- **Subsequent runs:** the service uses the stored refresh token to silently obtain a fresh access token. No human interaction required until the refresh token expires (typically months).
- The Rivian account password is read from the `RIVIAN_PASSWORD` environment variable — never stored in the config file.

### Data Fetched Per Vehicle

One GraphQL query per vehicle per 30-minute poll:

| API Field | Used For |
|---|---|
| `vehicleName`, `model`, `year`, `drivetrainConfig` | Display name, model image selection, subtitle |
| `batteryLevel`, `distanceToEmpty` | Charge %, estimated range |
| `chargerStatus`, `chargeRate`, `chargingAmperage` | State badge, charge rate (kW) |
| `timeToEndOfCharge`, `chargeLimit` | Full-by time, limit % and full-capacity range |
| `rangeAddedSinceLastChargeSession` | Range added (mi) |
| `vehicleOdometer` | Footer odometer |
| `closureStatuses` | Locked/unlocked status |
| `gnssLocation` (lat/lng) | Mapbox map tile + reverse geocoding |
| `cabinClimateInteriorTemperature`, `exteriorTemperature`, `climateStatus` | Cabin panel |
| `tirePressures` (×4) | Tires panel (TRMNL X only) |
| `lastTripDistanceDriven`, `lastTripDuration`, `lastTripEnergyConsumption`, `lastTripStartTime` | Last trip panel |

### Local Cache

After each poll, fetched data for all vehicles is written to `vehicle_cache.json`. The template renderer reads from this file, decoupling rendering from polling. The cache timestamp drives the stale badge: if the cache is more than 120 minutes old when a render is triggered, `is_stale` is set to `true`.

### Geocoding & Map Tiles

Rivian provides GPS coordinates, not place names. Two Mapbox calls per vehicle (cached, only re-fetched when the vehicle has moved more than ~100 m):

- **Reverse geocoding:** converts lat/lng to a human-readable location (`"Home · Asheville, NC"`).
- **Static map tile (TRMNL X only):** fetches a 512×200 grayscale PNG centered on the vehicle's coordinates.

Both are base64-encoded and embedded in the rendered HTML.

---

## Display States

### Charging State

Shown when `chargerStatus` indicates active charging.

Top-right panel contains:
- `⚡ CHARGING` badge
- Hero charge % + estimated range
- Charge progress bar with limit marker and full-capacity label
- Charging row: Rate (kW) · Added (mi) · Full by (time) · At 100% range (TRMNL X adds this fourth column)

### Parked State

Shown when the vehicle is not actively charging.

Top-right panel contains:
- `📍 PARKED` badge
- Hero charge % + estimated range
- Charge progress bar with limit marker and full-capacity label
- No charging row

---

## Templates

Four Jinja2 HTML templates cover the device × state combinations:

```
templates/
  og_charging.html.j2
  og_parked.html.j2
  x_charging.html.j2
  x_parked.html.j2
```

OG and X templates share the same layout structure and variable names. The X variants use larger typography, add the fourth charging column, include the Mapbox map tile in the location panel, show tire pressures, and add battery-used % to the last trip panel.

### Layout Structure (both devices)

```
┌─────────────────────────────────────────────────┐
│ [Car photo]          │  [State badge]            │
│ [Vehicle name]       │  [Hero charge %] [Range]  │
│ [Model·Motor·Year]   │  [Progress bar]           │
│                      │  [Charging row — if chrgng]│
├──────────────────────┴───────────────────────────┤
│  LAST TRIP      │  LOCATION        │  CABIN       │
│  Route A→B      │  Place name      │  Interior °  │
│  Distance · Time│  City, ST · dur  │  Exterior °  │
│  Efficiency     │  [Map tile — X]  │  Climate     │
│  [Batt used — X]│                  │  [Tires — X] │
├─────────────────────────────────────────────────┤
│ RIVIAN   🔢 18,204 mi   🔒 Locked   Updated 7:42 AM [Stale] │
└─────────────────────────────────────────────────┘
```

### Template Variables

```
vehicle.name                     "Blue Ridge"
vehicle.model                    "R1T"
vehicle.motor                    "QUAD-MOTOR"
vehicle.year                     "2025"
vehicle.image_b64                base64-encoded model-matched PNG
vehicle.state                    "charging" | "parked"

vehicle.charge_pct               62
vehicle.range_mi                 194
vehicle.charge_limit_pct         80
vehicle.full_range_mi            250

# Charging state only:
vehicle.charge_rate_kw           11.5
vehicle.range_added_mi           38
vehicle.full_by_time             "6:40 AM"
vehicle.at_100_range_mi          314        # X only

vehicle.odometer_mi              18204
vehicle.is_locked                true

vehicle.last_trip.route          "Work → Home"
vehicle.last_trip.time           "Yesterday 5:48 PM"  # derived: "Today HH:MM AM/PM" if same day, "Yesterday HH:MM" if prior day, else "Mon HH:MM"
vehicle.last_trip.distance_mi    23.4
vehicle.last_trip.duration_min   38
vehicle.last_trip.efficiency     2.1        # mi/kWh
vehicle.last_trip.battery_used_pct  -9     # X only; derived: -(energy_consumed / battery_capacity * 100)

vehicle.location.name            "Home"
vehicle.location.city_state      "Asheville, NC"
vehicle.location.parked_duration "2h"       # derived: floor((now - parked_since) / 3600)h
vehicle.location.parked_since    "5:48 PM"  # X only; derived: lastTripStartTime + lastTripDuration
vehicle.location.map_b64         base64 Mapbox tile  # X only

vehicle.cabin.interior_f         68
vehicle.cabin.exterior_f         54
vehicle.cabin.climate_status     "Climate off" | "Keep on · 72°"

vehicle.tires.fl                 48         # X only
vehicle.tires.fr                 48         # X only
vehicle.tires.rl                 47         # X only
vehicle.tires.rr                 48         # X only

vehicle.updated_at               "7:42 AM"
vehicle.is_stale                 false      # true if cache >120 min old
```

### Vehicle Image Selection

The renderer maps the Rivian API model string to a local PNG:

| API model value | Image file |
|---|---|
| `R1T` | `images/r1t.png` |
| `R1S` | `images/r1s.png` |
| `R2` | `images/r2.png` |
| `R3` | `images/r3.png` |

Images are 400×280 px grayscale PNGs with transparent or white backgrounds. They are base64-encoded at render time and embedded inline so the HTML payload is fully self-contained and requires no external image fetches by TRMNL's renderer.

If the API returns an unrecognized model string, the renderer omits the car image and leaves the top-left panel text-only (name + subtitle only).

---

## Configuration

### `config.yaml`

```yaml
rivian:
  email: your@email.com
  tokens_file: .rivian_tokens.json   # gitignored

mapbox:
  api_key: pk.ey...                  # free tier sufficient

poll_interval_minutes: 30
stale_threshold_minutes: 120

# One entry per TRMNL plugin slot.
# Each vehicle × device type = one slot.
plugins:
  - vin: 7PDSGDBS4NN000001
    device: og
    webhook_url: https://usetrmnl.com/api/custom_plugins/AAA
  - vin: 7PDSGDBS4NN000001
    device: x
    webhook_url: https://usetrmnl.com/api/custom_plugins/BBB
  - vin: 7FCTGDBS4NN000002
    device: og
    webhook_url: https://usetrmnl.com/api/custom_plugins/CCC
```

`config.yaml` (with real values) and `.rivian_tokens.json` are gitignored. `config.example.yaml` with placeholder values is committed.

### Environment Variables

| Variable | Purpose |
|---|---|
| `RIVIAN_PASSWORD` | Rivian account password (required, never in config file) |
| `MAPBOX_API_KEY` | Overrides `mapbox.api_key` in config (optional) |

---

## Project Layout

```
trmnl-plugin-rivian/
  config.example.yaml
  config.yaml                  # gitignored
  .rivian_tokens.json          # gitignored
  setup.py                     # one-time auth + VIN discovery
  poller.py                    # main poll loop
  rivian_client.py             # Rivian GraphQL API wrapper
  renderer.py                  # Jinja2 rendering + base64 image embedding
  trmnl_client.py              # TRMNL webhook push
  geocoder.py                  # Mapbox reverse geocode + static map tile
  templates/
    og_charging.html.j2
    og_parked.html.j2
    x_charging.html.j2
    x_parked.html.j2
  images/
    r1s.png
    r1t.png
    r2.png
    r3.png
  mockups/                     # design reference, not deployed
  docker-compose.yaml
  Dockerfile
  requirements.txt
  .gitignore
```

---

## Setup & Deployment

### First-Time Setup

```bash
# 1. Configure
cp config.example.yaml config.yaml
# Edit config.yaml: fill in email, Mapbox API key, TRMNL webhook URLs

# 2. Authenticate with Rivian (interactive — handles MFA OTP)
export RIVIAN_PASSWORD=yourpassword
python setup.py
# Prints discovered VINs to paste into config.yaml
# Saves .rivian_tokens.json

# 3. Start the service
docker compose up -d

# First push to TRMNL occurs within 30 minutes
```

### Docker Compose

```yaml
services:
  rivian-poller:
    build: .
    restart: unless-stopped
    environment:
      - RIVIAN_PASSWORD=${RIVIAN_PASSWORD}
    volumes:
      - ./config.yaml:/app/config.yaml
      - ./.rivian_tokens.json:/app/.rivian_tokens.json
      - ./images:/app/images
```

A `systemd` unit file is also provided for non-Docker deployments.

---

## Error Handling

- **Rivian API failure:** log the error, skip the push for this cycle, retry next poll. Do not overwrite the cache with partial data.
- **Token expiry:** if a token refresh fails, log a clear error message prompting the user to re-run `setup.py`.
- **Mapbox failure:** use the cached geocode result if available; omit the map tile if the tile fetch fails (location panel degrades to text-only).
- **TRMNL push failure:** log the HTTP status, retry once after 60 seconds, then skip until next poll cycle.

---

## Out of Scope

- Rivian API write operations (climate control, lock/unlock, etc.)
- TRMNL plugin installation automation (user creates plugin slots manually in the TRMNL dashboard)
- Support for models beyond R1T, R1S, R2, R3 (extensible by adding an image and a model mapping entry)
- Driving state (vehicle in motion) — treated as parked for display purposes
