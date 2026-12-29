# Rivian TRMNL Plugin — Design Spec

**Date:** 2026-09-30 (revised 2026-10-07 after API spike; amended 2026-10-07 during implementation planning)
**Author:** stolfi

---

## Overview

A self-hosted Python service that reads vehicle status from Rivian's unofficial cloud API every 30 minutes, reduces it to a small JSON payload, and pushes it to a TRMNL private plugin webhook. A Liquid template stored in the TRMNL plugin renders the payload on TRMNL OG and TRMNL X displays.

Supports R1T, R1S, R2 and R3. One TRMNL plugin per vehicle.

### Revision notes (2026-10-07)

A spike against a real 2027 R2 and the TRMNL docs invalidated parts of the first draft:

- TRMNL webhooks accept a small JSON `merge_variables` object (5 KB limit, 12 pushes/hour), not rendered HTML. Rendering moved into a Liquid template inside TRMNL; images are referenced by URL.
- One Liquid template can target both OG and X using TRMNL framework responsive prefixes (`lg:` for X, `1bit:`/`2bit:`/`4bit:` for bit depth), so there is one plugin per vehicle, not per device.
- On the R2, the standard `vehicleState` query returns only ~12 populated fields. Locks, GPS, cabin temperature, tires, odometer and power state come from **Parallax** (a protobuf-over-websocket channel the `rivian-python-client` library supports).
- Rivian provides no last-trip data and no outside temperature. The "Last Trip" panel is replaced by **miles driven today**, the original requirement. Outside temperature is dropped.
- Rivian returns the saved-location name (e.g. `"HOME"`) directly, so named places need no config.
- Smartcar was evaluated and rejected: its free plan gates charging state and cabin temperature, it has no R2 tire pressure, and Rivian accounts with MFA must re-authorize roughly every 2 weeks.

---

## Goals

- Show live Rivian status on TRMNL OG (800×480, 1–2 bit) and TRMNL X (renders markup at 1040×780 CSS px; 1872×1404 physical; 4 bit) from one template.
- Model-matched vehicle photo for R1T, R1S, R2, R3.
- Distinct display states: Charging, Plugged in, Driving, Parked.
- No inbound network access: every connection is outbound HTTPS.
- Runs unattended for months; re-login is rare, visible on the display, and takes one command.
- Survives partial API breakage: a missing or renamed Rivian field blanks one value, not the whole screen.

## Non-Goals

- Vehicle commands (lock, climate, charging control).
- Trip history or outside temperature (not exposed by Rivian's API).
- Smartcar or Home Assistant as data sources (see Future Work).

---

## Architecture

```
┌──────────────┐  user info + vehicleState query   ┌──────────────┐
│              │ ─────────────────────────────────▶│ Rivian cloud │
│  poller      │  Parallax websocket snapshot      │  (GraphQL)   │
│  (Docker,    │ ─────────────────────────────────▶└──────────────┘
│  home server)│  reverse geocode (when moved)     ┌──────────────┐
│              │ ─────────────────────────────────▶│ Mapbox       │
│              │  POST merge_variables (~1 KB)     └──────────────┘
│              │ ─────────────────────────────────▶┌──────────────┐
└──────────────┘                                   │ TRMNL cloud  │◀── TRMNL device polls
                                                   │ Liquid render│    (outbound, own schedule)
                                                   └──────┬───────┘
                                        fetches image URLs│ (car PNG, Mapbox static map)
```

The poller never receives inbound connections. TRMNL's renderer fetches the car photo and map tile by URL at render time, so both must be publicly reachable URLs.

### Poll cycle (every `poll_interval_minutes`, default 30)

For each configured vehicle:

1. **Fetch** user info (name, model, year) and the standard `vehicleState` query.
2. **Snapshot Parallax:** subscribe to the Parallax topics, collect messages until every topic has reported once or 15 seconds pass, then unsubscribe. Parallax returns current state on subscribe even when the car is asleep (verified in spike).
3. **Merge** both sources into a normalized `VehicleSnapshot` (US units, see Data Mapping). Parallax wins when both provide a field.
4. **Derive** display state, miles today, stale flag, location text.
5. **Build** the `merge_variables` payload and **push** it to the vehicle's TRMNL webhook.
6. **Persist** the snapshot and derived state to `data/state.json`.

Vehicles are processed sequentially; one vehicle's failure does not block the others.

---

## Data Layer

### Rivian access

Library: `rivian-python-client` (async, `import rivian`), version 2.1.0 or later, pinned in `requirements.txt`.

**Authentication.** The library logs in as the Rivian iOS app (email, password, OTP) and receives session tokens (`app_session_token`, `user_session_token`, `access_token`, `refresh_token`, `csrf_token`). It has no refresh call; it reuses the tokens until Rivian rejects them.

- **Session lifetime:** spike tokens kept working past 2 days. Rivian's support article on two-factor login reportedly gives mobile-app sessions **6 months**. Treat this as expected-but-unverified; the design must handle expiry gracefully whatever the real lifetime is.
- **Credentials:** the password is never stored. It is typed into the `login` command and discarded. Recommended: use a dedicated Rivian **guest driver account** rather than the owner login.
- **Expiry handling:** an authentication error from Rivian sets `auth_error` in the payload, pushes it once, and logs `Rivian login needed: run "docker compose run --rm rivian-trmnl login"`. The display shows a "Rivian login needed" banner. Polling continues and recovers automatically once new tokens are saved.

### Field-level resilience

Rivian changes its GraphQL schema without notice. The spike hit two breaks in one library release (`gnssLocation` rejected in `vehicleState`; `getLiveSessionData` removed).

- The `vehicleState` query requests only the fields this project needs (listed below), not the library's full default set.
- If the server returns `GRAPHQL_VALIDATION_FAILED`, the poller bisects the field list to find the rejected fields, drops them, logs a warning naming them, and caches the dropped set for the process lifetime.
- Every snapshot field is optional. The template renders `—` for missing values.

### Data mapping

All values below were observed on the spike R2 unless marked **unverified**.

| Snapshot field | Source | Raw unit / form | Conversion |
|---|---|---|---|
| `name` | user info `vehicles[].name` | string | — |
| `model` | user info `vehicle.model` | `R1T`/`R1S`/`R2`/`R3` | — |
| `year` | user info `vehicle.modelYear` | int | — |
| `soc_pct` | Parallax `energy.high_voltage.battery_state.soc` (fallback `vehicleState.batteryLevel`) | % float | round to int |
| `range_mi` | `vehicleState.distanceToEmpty` | km | × 0.621371, round |
| `charge_limit_pct` | `vehicleState.batteryLimit` | % | — |
| `pack_kwh` | Parallax `battery_state.packEnergyKwh` | kWh | — |
| `odometer_mi` | Parallax `dynamics.vehicle.odometer.vehicleMileage` (fallback `vehicleState.vehicleMileage`) | metres | ÷ 1609.344 |
| `charger_state` | `vehicleState.chargerState` | e.g. `charging_ready` | see State Mapping |
| `plugged_in` | Parallax `charging.session.status.plugConnectionStatus` | code (`1` observed while plugged in) | **unverified** code meanings |
| `charging_display_status` | Parallax `charging.session.status.displayStatus` | code | **unverified** code meanings |
| `charge_power_kw`, `energy_added_kwh`, `time_to_full_min` | Parallax `charging.session.time_estimation`, `energy_edge_compute.graphs.charge_session_breakdown`; `vehicleState.timeToEndOfCharge` | **unverified** (empty when not charging) | see Charging Verification |
| `locked` | Parallax `body.locks.states` | per-closure `locked`/`unlocked` | `true` only if every reported closure is locked |
| `unlocked_closures` | same | — | list of names, for display when unlocked |
| `cabin_f` | Parallax `comfort.cabin.cabin_temperatures.cabinClimateInteriorTemperature` | °C | × 9/5 + 32, round |
| `preconditioning` | Parallax `comfort.cabin.cabin_preconditioning_status` | `off`/… | — |
| `update_version` | `getOTAUpdateDetails` available version | — | shown only when it differs from the installed one |
| `closures` | Parallax `body.closures.states` | `open`/`closed` | short name → open? (windows are not reported on the R2) |
| `tires_psi` (fl, fr, rl, rr) | Parallax `dynamics.tires.state` | bar | × 14.5038, round |
| `tires_status` (fl, fr, rl, rr) | same | `OK`/`Warning` | — |
| `lat`, `lng` | Parallax `dynamics.vehicle.gnss.gnssLocation` | degrees | — |
| `place_name` | `vehicleState.geoLocation` | saved-location label, e.g. `HOME` | title-case; absent when not at a saved place (**unverified** away-from-home behavior) |
| `power_state` | Parallax `vehicle.power.state` | `sleep` observed | other values **unverified** |
| `gear` | `vehicleState.gearStatus` | null on R2 in spike | used only if present |
| `online`, `last_sync` | `vehicleState.cloudConnection` | bool, ISO time | — |
| `data_time` | newest `timeStamp` across all fields used | ISO time | drives staleness |

### Charging verification

The spike ran while the car was plugged in but not charging (at its 70% limit), so live charging values were empty. **The final implementation task (it depends on the car actually charging) captures Parallax and `vehicleState` output during an active charge** and finalizes the mapping for `charge_power_kw`, `energy_added_kwh`, `time_to_full_min`, and the `displayStatus`/`plugConnectionStatus` codes. Until then these fields are optional and the charging row hides any value that is missing.

### Miles today

- `data/state.json` stores, per vehicle, `{date, odometer_at_midnight_mi, yesterday_mi}`.
- On the first poll of a new local date (per `timezone`), the previous day's total is saved as `yesterday_mi` and the baseline resets to the current odometer.
- `miles_today = odometer_mi − odometer_at_midnight_mi`, floored at 0.
- If the service was down across midnight, the first poll of the day becomes the baseline, so miles driven before that poll are not counted. Unless the odometer shows the car did not move during the gap, that day's total is unknown and shows as "—". The same applies to the day the service is first started.

### Location

- **Place line:** `place_name` if Rivian provides one (e.g. "Home"). Otherwise the Mapbox reverse-geocoded street or neighborhood.
- **City line:** Mapbox reverse geocode, `"City, ST"`.
- **Parked duration:** time since the GPS position last moved more than 100 m, tracked in `data/state.json` (`parked_since`). Rendered as `"Parked 2 h"`. Hidden while driving.
- **Geocoding cache:** reverse geocoding is called only when the position has moved more than 100 m since the last lookup. Results are stored in `data/state.json`.
- **Map (X only):** the poller builds a Mapbox Static Images URL (light style, 512×256 @2x, pin at the vehicle) and sends it as `map_url`. TRMNL's renderer fetches it. Use a Mapbox **public** token restricted to the Static Images and Geocoding scopes, since the URL is stored in TRMNL.
- **Mapbox failure:** fall back to the cached place/city; omit `map_url`.

### Staleness

- `stale` is true when the last **successful Rivian fetch** is older than `stale_threshold_minutes` (default 120); the cached payload keeps being re-pushed while Rivian is unreachable.
- The car's own data timestamps are **not** used: a sleeping car reports hours-old timestamps (observed in the spike) while its data is still current, and must not show Stale.
- There is no separate offline indicator.

---

## Display

### State mapping

Evaluated in order; first match wins.

| State | Condition | Badge |
|---|---|---|
| Driving | `gear` in drive/reverse, or (`power_state` indicates drive **[unverified value]** ) | `DRIVING` |
| Charging | `charger_state == "charging_active"` **[unverified value]** or `charge_power_kw > 0` | `CHARGING` |
| Plugged in | `plugged_in` true, not charging (e.g. complete or at limit; spike value `charging_ready`) | `PLUGGED IN` |
| Parked | otherwise | `PARKED` |

Badges are plain text: emoji may not render on the device.

The exact Driving and Charging values are finalized in the charging-verification task. A drive capture can be recorded the same way.

### Layout

Single full-screen layout, following the user's mockups in `mockups/`. The OG and X differ through responsive classes, not separate templates.

```
┌──────────────────────────┬──────────────────────────────────┐
│ [car photo]              │ [STATE BADGE]                    │
│                          │  62%              EST. RANGE     │
│ Electric Mayhem          │                   194 mi         │
│ R2 · 2027                │ [██████████░░|  ] Limit 80% · 250 mi │
│                          │ Charging row (Charging only)     │
├──────────────┬───────────┴────────┬─────────────────────────┤
│ TODAY        │ LOCATION           │ CABIN                   │
│ 23 mi        │ Home               │ 68°                     │
│ Yesterday 31 │ Asheville, NC      │ Preconditioning off     │
│              │ Parked 2 h         │ Tires OK (OG) / 4× psi (X) │
│              │ [map — X only]     │                         │
├──────────────┴────────────────────┴─────────────────────────┤
│ RIVIAN   18,204 mi   🔒 Locked        Updated 7:42 AM [Stale]│
└─────────────────────────────────────────────────────────────┘
```

**Differences between OG and X** (via `lg:` and bit-depth classes):

| Element | OG (800×480) | X (1872×1404) |
|---|---|---|
| Charging row | one line: `+11.5 kW · Full by 6:40 AM` | four cells: Rate · Added · Full by · At 100% |
| Location | text only | text + map image |
| Tires | one line in Cabin panel: `Tires OK` or `Tire low: FL` | four psi values |
| Typography | base sizes | `lg:` larger sizes |
| Car photo | dithered by TRMNL to 1–2 bit | 4-bit grayscale |

**Header subtitle:** `model · year` (e.g. `R2 · 2027`). Rivian's API does not expose motor configuration; an optional per-vehicle `trim` config value (e.g. `QUAD-MOTOR`) is inserted between them when set.

**Banners** (replace the state badge, highest priority first):
- `auth_error` → "Rivian login needed".
- No snapshot yet → "Waiting for first update".

**Footer:** RIVIAN wordmark · odometer · lock status (`Locked` or `Unlocked: Liftgate`) · `Updated h:mm AM` in the configured timezone · `Stale` pill when `stale`.

### Derived values

- `range_at_limit_mi = range_mi / soc_pct × charge_limit_pct`
- `range_at_100_mi = range_mi / soc_pct × 100`
- `full_by` = now + `time_to_full_min`, formatted `h:mm AM` in the configured timezone.
- All derived values are omitted when an input is missing or `soc_pct` is 0.

### Vehicle images

| `model` | Image |
|---|---|
| `R1T` | `images/r1t.png` |
| `R1S` | `images/r1s.png` |
| `R2` | `images/r2.png` |
| `R3` | `images/r3.png` |

- Images are grayscale PNGs, about 400 px wide, on a transparent or white background (provided by the user).
- The payload sends `image_url = image_base_url + "/" + filename`. `image_base_url` is required config and must be publicly reachable by TRMNL's renderer, for example the raw-content URL of a public GitHub repository or any static host.
- Unknown model → `image_url` is omitted and the template hides the photo.

---

## TRMNL Integration

### Plugin setup (manual, once per vehicle)

1. In TRMNL, create a **Private Plugin** with the **Webhook** strategy.
2. Paste the template from `trmnl/full.liquid` (and `trmnl/shared.liquid` if used) into the Markup Editor.
3. Copy the plugin's webhook URL into `config.yaml`.
4. Add the plugin to the device's playlist (OG and/or X).

Only the **Full** layout is supported. Half and quadrant layouts are out of scope.

### Payload

`POST <webhook_url>` with `Content-Type: application/json`:

```json
{
  "merge_variables": {
    "v": 1,
    "name": "Electric Mayhem",
    "subtitle": "R2 · 2027",
    "image_url": "https://…/images/r2.png",
    "state": "charging",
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
    "map_url": "https://api.mapbox.com/styles/v1/…",
    "cabin_f": 68,
    "precond": "off",
    "tires": {"psi": [35, 36, 36, 37], "status": "OK", "low": []},
    "odometer": "18,204",
    "locked": true,
    "unlocked": [],
    "updated": "7:42 AM",
    "stale": false,
    "auth_error": false
  }
}
```

- Keys with no value are omitted, not sent as `null`. `charging` is sent only in the Charging state.
- `charge_limit`, not `limit`: `limit` is a reserved word in Liquid expressions.
- `odometer` is pre-formatted with thousands separators; Liquid has no portable filter for it.
- `charging.added_mi` is estimated: energy added (kWh) × current mi/kWh, where mi/kWh = range ÷ (SoC × pack kWh). Rivian reports energy, not miles.
- `v` is a payload schema version, so template and poller changes can be coordinated.
- **Size budget:** under 2 KB (well below the 5 KB limit). A unit test enforces this against a worst-case fixture.
- **Rate budget:** 2 pushes/hour per plugin at the default interval, against TRMNL's limit of 12/hour. Whether that limit is per plugin or per account is unverified. If it is per account, the interval supports up to 6 vehicles.

### Push failure

- 429 → skip until the next cycle.
- Other 4xx → don't retry (a rejected payload won't succeed on retry); log it.
- 5xx or network error → retry once after 60 s, then skip until the next cycle.
- Log the status code but never the webhook URL in full (it acts as a credential).

---

## Configuration

### `config.yaml`

```yaml
timezone: America/New_York        # used for "Updated", full-by, and the miles-today rollover
poll_interval_minutes: 30
stale_threshold_minutes: 120

mapbox_token: pk.ey...            # public token, Static Images + Geocoding scopes
image_base_url: https://raw.githubusercontent.com/<user>/<repo>/main/images

vehicles:
  - vin: <VIN>                    # from `login` output
    webhook_url: https://usetrmnl.com/api/custom_plugins/<uuid>
    trim: null                    # optional subtitle text, e.g. QUAD-MOTOR
```

- `config.yaml` is gitignored; `config.example.yaml` is committed.
- Vehicles on the Rivian account that are not listed are ignored.
- The Mapbox token may also come from the `MAPBOX_TOKEN` environment variable, which overrides the file.

### `data/` directory (gitignored, mounted as a volume)

| File | Contents | Permissions |
|---|---|---|
| `tokens.json` | Rivian session tokens | `0600` |
| `state.json` | last snapshot per vehicle, odometer baselines, parked-since, geocode cache | `0644` |

The directory is mounted, not individual files: Docker creates a directory when a bind-mounted file does not exist yet, and tokens are rewritten on login.

---

## Commands

Entry point `python -m rivian_trmnl <command>`, wrapped by Docker Compose:

| Command | Purpose |
|---|---|
| `login` | Interactive: prompts for email, password, OTP; saves `data/tokens.json`; prints vehicles (name, model, VIN) for `config.yaml`. |
| `run` | Default container command: poll loop forever. |
| `once [--dry-run]` | One poll cycle. `--dry-run` prints each vehicle's payload instead of pushing. |
| `preview [--fixture NAME] [--device og\|x]` | Renders `trmnl/full.liquid` locally with a payload (fixture or live dry-run) to `preview/<name>-<device>.html`, for comparison with `mockups/`. |
| `capture` | Records raw `vehicleState` and Parallax output to `data/captures/<timestamp>/` with GPS coordinates and VIN redacted. Used for the charging verification and for new test fixtures. |

### Docker Compose

```yaml
services:
  rivian-trmnl:
    build: .
    restart: unless-stopped
    command: run
    volumes:
      - ./config.yaml:/app/config.yaml:ro
      - ./data:/app/data
```

First-time setup:

```bash
cp config.example.yaml config.yaml          # fill in timezone, Mapbox token, image URL
docker compose run --rm rivian-trmnl login  # email, password, OTP; prints VINs
# add VINs + TRMNL webhook URLs to config.yaml
docker compose run --rm rivian-trmnl once --dry-run   # check payloads
docker compose up -d
```

---

## Project Layout

```
rivian_trmnl/
  __main__.py        # CLI dispatch
  config.py          # load + validate config.yaml
  rivian_source.py   # login, user info, vehicleState (with field bisection), Parallax snapshot
  snapshot.py        # VehicleSnapshot dataclass + raw→normalized mapping and unit conversion
  derive.py          # display state, miles today, staleness, derived ranges, formatting
  location.py        # place/city resolution, Mapbox geocode + static map URL, parked-since
  payload.py         # snapshot + derived → merge_variables (size-checked)
  trmnl.py           # webhook push with retry policy
  store.py           # data/state.json + data/tokens.json persistence
  preview.py         # local Liquid render
trmnl/
  full.liquid        # TRMNL markup, pasted into the plugin's Markup Editor
tests/
  fixtures/          # redacted spike/capture JSON (R2 parked, plugged in; charging once captured)
  test_*.py
images/              # r1s.png r1t.png r2.png r3.png
mockups/             # design reference, not deployed
config.example.yaml
Dockerfile
docker-compose.yaml
requirements.txt
.gitignore           # config.yaml, data/, smartcar.yaml, spike/, .superpowers/, preview/
```

---

## Error Handling

| Failure | Behavior |
|---|---|
| Rivian auth rejected | Push payload with `auth_error: true` (once per failure streak), log the login command, keep polling. |
| `GRAPHQL_VALIDATION_FAILED` | Bisect and drop the rejected fields, log them, continue with the rest. |
| Other Rivian error or timeout | Re-push the cached snapshot (staleness computed from `data_time`), log, retry next cycle. |
| Parallax snapshot incomplete after 15 s | Use the topics received; missing fields fall back to `vehicleState` or are omitted. |
| Mapbox error | Use the cached place/city; omit `map_url`. |
| TRMNL push failure | See Push failure. |
| One vehicle fails | Others still process. |
| Corrupt `state.json` | Log, move it to `state.json.bad`, start fresh. |

**Logging hygiene:** `rivian-python-client` exceptions include request headers and bodies, which contain session tokens ([upstream issue #209](https://github.com/bretterer/rivian-python-client/issues/209)). The poller logs only the exception class, the HTTP status and the GraphQL error codes or messages, never the raw exception text. Webhook URLs, tokens and coordinates are never logged.

---

## Testing

- **Fixtures:** redacted R2 spike data (parked/plugged-in `vehicleState`, Parallax messages, user info). Charging and driving fixtures are added via `capture` during implementation. Fixtures never contain real VINs or coordinates.
- **Unit tests:**
  - Raw → snapshot mapping and unit conversions (km, metres, °C, bar).
  - Parallax-over-`vehicleState` precedence and missing-field tolerance.
  - State mapping table, including the banner priorities.
  - Miles-today rollover across local midnight, DST change, and service downtime.
  - Staleness and offline logic.
  - Derived ranges, including zero/missing `soc_pct`.
  - Field bisection against a fake client that rejects named fields.
  - Payload omits empty keys, stays under 2 KB on a worst-case fixture, and never includes tokens.
  - Push retry policy (429, 5xx, network error) against a fake HTTP server.
- **Template tests:** render `trmnl/full.liquid` with python-liquid for every fixture and state. Assert it renders without errors and shows the expected key strings (state badge, banners, `—` for missing values).
- **Visual check:** `preview` output for OG and X compared by eye against `mockups/`. Final acceptance is the real device.

---

## Risks

- **Unofficial API.** Rivian can change or block it at any time. Mitigations: field-level degradation, a pinned library version, and the `capture` command to diagnose breakages quickly.
- **Session lifetime unknown.** The 6-month figure is from Rivian's description of app sessions, not verified for this client. Mitigation: visible on-screen banner and a one-command login.
- **Rivian terms of service.** Using a reverse-engineered API may conflict with them. Personal, read-only use at a 30-minute interval keeps the footprint small.

---

## Future Work (out of scope)

- **Home Assistant as the data source.** When the HA Rivian integration supports Parallax for the R2 ([PR #270](https://github.com/bretterer/home-assistant-rivian/pull/270)), an HA automation could send the same `merge_variables` payload. The template and payload schema are the contract that makes this a drop-in replacement.
- **Smartcar** as an official-API fallback (rejected for now: free-plan gating and 2-week re-auth with MFA).
- Half and quadrant TRMNL layouts, and mashups.
- Week or month mileage, charging history.
