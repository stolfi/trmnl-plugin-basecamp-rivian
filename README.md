# Rivian for TRMNL

Shows your Rivian's status on a [TRMNL](https://usetrmnl.com) e-ink display. Works with R1T, R1S, R2 and R3, on TRMNL OG and TRMNL X.

![The plugin on TRMNL X, showing a charging R2](samples/trmnl-x.png)

*TRMNL X with sample data and Rivian's picture of an R2. Yours shows your own car.*

- **Battery:** charge, charge limit, range, energy left, efficiency, charging progress, and charge lost while parked
- **Driving:** miles today and yesterday, the last drive, the odometer, and a 7-day chart (TRMNL X only)
- **Car:** location, cabin temperature, climate, tires, locks, doors, frunk and trunk, whether it is asleep, and available software updates

A small service on your own machine reads Rivian's (unofficial) cloud API every 30 minutes and pushes less than 2 KB of JSON to a TRMNL private plugin. TRMNL renders it with the Liquid template in `trmnl/full.liquid`. Nothing needs to reach your machine from the internet.

> Rivian has no public API. This uses the same API as the Rivian app via [rivian-python-client](https://github.com/bretterer/rivian-python-client). Rivian can change or block it at any time.

## Setup

You need Docker, a TRMNL account, and (optionally) a free [Mapbox](https://account.mapbox.com) token for the address, city and map.

1. **Configure.**
   ```bash
   cp config.example.yaml config.yaml
   ```
   Set `timezone`. For Mapbox, create a **public** token limited to the Geocoding and Static Images scopes and put it in `mapbox_token` (or the `MAPBOX_TOKEN` environment variable).

2. **Log in to Rivian.** Consider creating a guest driver account in the Rivian app for this, instead of using your own login.
   ```bash
   docker compose run --rm rivian-trmnl login
   ```
   Enter your email, password and the one-time code. Your password is not saved; a session is stored in `data/tokens.json`. The command lists your vehicles and VINs.

3. **Create one TRMNL plugin per vehicle.** In TRMNL: *Plugins → Private Plugin → New*, strategy **Webhook**. Open the **Markup Editor**, paste all of `trmnl/full.liquid` into the **Full** layout, and save. Copy the plugin's **webhook URL**.

4. **Add vehicles to `config.yaml`:** each VIN with its webhook URL.

5. **Check, then start.**
   ```bash
   docker compose run --rm rivian-trmnl once --dry-run   # prints each payload and its size
   docker compose up -d
   ```
   Add the plugin to your device's playlist. The first screen appears after the next device refresh.

The car pictures come from Rivian and show your own car, changing between parked, plugged in or charging, and driving.

Rivian provides no trip history, so the service works out some values by comparing one poll with the next:

- Miles today shows "—" until the first full day after you start the service.
- The 7-day chart appears once a full day has been recorded.
- Efficiency is based on Rivian's range estimate until the service has measured at least 10 miles of driving. After that it is a 30-day average.

## Updating

```bash
git pull
docker compose up -d --build
```

If `trmnl/full.liquid` changed, paste it into each plugin's Markup Editor again. TRMNL keeps its own copy.

## Commands

| Command | What it does |
|---|---|
| `login` | Log in to Rivian and list vehicles. |
| `run` | Poll forever (the container's default). |
| `once [--dry-run]` | One poll. `--dry-run` prints payloads instead of pushing. |
| `preview [--fixture NAME\|live] [--device og\|x]` | Writes HTML previews of the template to `preview/`. |
| `capture` | Saves redacted raw Rivian data to `data/captures/` for troubleshooting. |

Run any of them with `docker compose run --rm rivian-trmnl <command>`.

## When something goes wrong

- **The display says "Rivian login needed."** Your Rivian session expired. Run `docker compose run --rm rivian-trmnl login`. The display recovers on the next poll.
- **"Stale" in the footer.** The service hasn't reached Rivian for over two hours (`stale_threshold_minutes`). Check `docker compose logs rivian-trmnl`.
- **A value shows "—".** Rivian didn't report it. If it never appears, run `capture` and open an issue with the file. The VIN, names and coordinates are removed from its contents, but the file name ends with the last four characters of your VIN, and the file can include the name of a saved place such as "Home". Rename and check it before you share it.

## Development

You need Python 3.12 or later.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m rivian_trmnl preview --fixture charging   # open preview/charging-og.html
```

## License

[MIT](LICENSE). The license does not cover the vehicle picture in `samples/`, which belongs to Rivian. This project is not affiliated with Rivian or TRMNL.
