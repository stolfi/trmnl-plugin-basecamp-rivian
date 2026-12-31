# CLAUDE.md

A Python service that polls Rivian's unofficial cloud API and pushes a small JSON payload to TRMNL private-plugin webhooks. TRMNL renders it with `trmnl/full.liquid`. See `README.md` for setup and user-facing commands.

## Commands

```bash
.venv/bin/python -m pytest                                    # all tests; no network or Rivian account needed
.venv/bin/python -m rivian_trmnl preview --fixture charging   # writes preview/charging-{og,x}.html
.venv/bin/python -m rivian_trmnl once --dry-run               # live: calls Rivian (and Mapbox), prints payloads, pushes nothing
```

Without `--dry-run`, `once` and `run` push to the real display.

## Data flow

`app.py` runs the poll cycle:

1. `rivian_source.py` fetches `vehicleState`, a Parallax (protobuf over websocket) snapshot, software versions and picture URLs.
2. `snapshot.py` normalizes them into a `VehicleSnapshot` in US units.
3. `derive.py`, `usage.py` and `location.py` work out the display state, daily miles, last drive, measured efficiency, parked loss and place. Rivian has no trip history, so these compare successive polls.
4. `payload.py` builds the display-ready `merge_variables`, and `trmnl.py` pushes them.

`store.py` keeps session tokens and per-vehicle state in `data/`.

## Rules

- **Never log secrets.** `rivian-python-client` exceptions contain session tokens, so log only the exception type or `describe_error()`. Mask VINs with `mask_vin()` and webhook URLs with `redact_url()`. Never log Mapbox URLs or coordinates.
- **Never commit** `config.yaml`, `smartcar.yaml`, `data/`, or an unredacted capture. Fixtures must not contain a real VIN, name or location.
- **Every Rivian field is optional.** A missing value blanks one item on the screen (usually "—"). Don't guess: leave a total out if driving may have been missed.
- **Keep the payload under 2 KB** (`MAX_PAYLOAD_BYTES`, enforced by tests). Empty keys are omitted, but `False` and `0` are kept.
- **One template serves both devices.** `.rv-og` elements show only on TRMNL OG and `.rv-x` only on TRMNL X. Check both previews after a change.
- **The template is deployed by hand,** by pasting it into TRMNL. Payload changes must therefore still work with the previously pasted template, or the user must be told to paste it again.
- **`data/state.json` outlives upgrades.** New stored fields need a default in `from_dict`.
- Some Rivian enum values, such as plug, gear and power states, are provisional. The comments next to them say what has been observed.

## Design docs

`docs/superpowers/` holds the original spec and plan. They are historical and partly out of date (for example, they describe the removed `images/` and `mockups/` folders and `image_base_url`). Trust the code where they differ.
