# Rivian for TRMNL

Shows your Rivian's charge, range, charging status, location, cabin temperature, tires, lock state and miles driven today on a [TRMNL](https://usetrmnl.com) e-ink display. Works with R1T, R1S, R2 and R3, on TRMNL OG and TRMNL X.

A small service on your own machine reads Rivian's (unofficial) cloud API every 30 minutes and pushes about 1 KB of JSON to a TRMNL private plugin. TRMNL renders it with the Liquid template in `trmnl/full.liquid`. Nothing needs to reach your machine from the internet.

> Rivian has no public API. This uses the same API as the Rivian app via [rivian-python-client](https://github.com/bretterer/rivian-python-client). Rivian can change or block it at any time.

## Setup

You need Docker, a TRMNL account, and (optionally) a free [Mapbox](https://account.mapbox.com) token for the address, city and map.

1. **Host the fallback car photos.** The display uses Rivian's pictures of your own car, changing between parked, charging and driving. When Rivian has none, it shows a photo from `images/`. TRMNL's servers load the photo by URL, so `images/` must be reachable on the public internet. The simplest way is a public GitHub repository: use `https://raw.githubusercontent.com/<user>/<repo>/main/images` as `image_base_url`.

2. **Configure.**
   ```bash
   cp config.example.yaml config.yaml
   ```
   Set `timezone` and `image_base_url`. For Mapbox, create a **public** token limited to the Geocoding and Static Images scopes and put it in `mapbox_token` (or the `MAPBOX_TOKEN` environment variable).

3. **Log in to Rivian.** Consider creating a guest driver account in the Rivian app for this, instead of using your own login.
   ```bash
   docker compose run --rm rivian-trmnl login
   ```
   Enter your email, password and the one-time code. Your password is not saved; a session is stored in `data/tokens.json`. The command lists your vehicles and VINs.

4. **Create one TRMNL plugin per vehicle.** In TRMNL: *Plugins → Private Plugin → New*, strategy **Webhook**. Open the **Markup Editor**, paste all of `trmnl/full.liquid` into the **Full** layout, and save. Copy the plugin's **webhook URL**.

5. **Add vehicles to `config.yaml`:** each VIN with its webhook URL.

6. **Check, then start.**
   ```bash
   docker compose run --rm rivian-trmnl once --dry-run   # prints each payload and its size
   docker compose up -d
   ```
   Add the plugin to your device's playlist. The first screen appears after the next device refresh.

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
- **A value shows "—".** Rivian didn't report it. If it never appears, run `capture` and open an issue with the file (it has no VIN or location).

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest
.venv/bin/python -m rivian_trmnl preview --fixture charging   # open preview/charging-og.html
```

## License

[MIT](LICENSE). The license does not cover the vehicle pictures in `images/` and `mockups/`, which belong to their respective owners. This project is not affiliated with Rivian or TRMNL.
