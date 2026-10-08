"""Command line: login, run, once, preview, capture."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from rivian.const import VEHICLE_STATE_PROPERTIES
from rivian.parallax import PARALLAX_RVMS

from . import app
from .capture import write_capture
from .config import ConfigError, load_config
from .payload import encode
from .preview import PAYLOAD_FIXTURES, write_previews
from .rivian_source import RivianSource, SourceError, login
from .store import Store

log = logging.getLogger("rivian_trmnl")


def configure_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # rivian-python-client logs raw exceptions, which include session tokens. Never let them through.
    logging.getLogger("rivian").setLevel(logging.CRITICAL)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rivian_trmnl", description="Rivian status for TRMNL displays")
    parser.add_argument("--config", type=Path, default=Path("config.yaml"))
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="log in to Rivian (email, password, one-time code) and list vehicles")
    sub.add_parser("run", help="poll forever (container default)")
    once = sub.add_parser("once", help="run one poll cycle")
    once.add_argument("--dry-run", action="store_true", help="print payloads instead of pushing")
    preview = sub.add_parser("preview", help="render the TRMNL template to HTML files")
    preview.add_argument("--fixture", default="charging", help='payload fixture name, or "live" for a dry run')
    preview.add_argument("--device", choices=["og", "x"], help="default: both")
    preview.add_argument("--out", type=Path, default=Path("preview"))
    sub.add_parser("capture", help="save redacted raw Rivian data to data/captures/")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(args.verbose)
    try:
        return COMMANDS[args.command](args)
    except ConfigError as ex:
        print(f"Config error: {ex}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


def cmd_login(args: argparse.Namespace) -> int:
    email = input("Rivian email: ").strip()
    password = getpass.getpass("Rivian password: ")

    async def go() -> list[dict]:
        tokens = await login(email, password, lambda: input("One-time code: ").strip())
        Store(args.data).save_tokens(tokens)
        async with RivianSource(tokens) as source:
            return await source.vehicles()

    try:
        vehicles = asyncio.run(go())
    except SourceError as ex:
        print(f"Login failed: {ex}", file=sys.stderr)
        return 1
    print(f"Logged in. Session saved to {args.data / 'tokens.json'}.\nVehicles on this account:")
    for v in vehicles:
        info = v.get("vehicle") or {}
        print(f"  {v.get('name') or '(unnamed)'}  {info.get('model')} {info.get('modelYear')}  VIN {v['vin']}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)

    async def go() -> None:
        async with app.default_deps(args.data) as deps:
            await app.run_forever(cfg, deps)

    asyncio.run(go())
    return 0


def cmd_once(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)

    async def go() -> dict:
        async with app.default_deps(args.data) as deps:
            return await app.run_cycle(cfg, deps, dry_run=args.dry_run)

    payloads = asyncio.run(go())
    if args.dry_run:
        for vin, payload in payloads.items():
            print(f"# {app.mask_vin(vin)}: {len(encode(payload))} bytes")
            print(json.dumps(payload, indent=2, ensure_ascii=False))
    return 0


def cmd_preview(args: argparse.Namespace) -> int:
    if args.fixture == "live":
        cfg = load_config(args.config)

        async def go() -> dict:
            async with app.default_deps(args.data) as deps:
                return await app.run_cycle(cfg, deps, dry_run=True)

        payloads = list(asyncio.run(go()).values())
    else:
        path = PAYLOAD_FIXTURES / f"{args.fixture}.json"
        if not path.exists():
            names = ", ".join(sorted(p.stem for p in PAYLOAD_FIXTURES.glob("*.json")))
            print(f"Unknown fixture {args.fixture!r}. Available: {names}, live", file=sys.stderr)
            return 2
        payloads = [json.loads(path.read_text())]

    devices = (args.device,) if args.device else ("og", "x")
    for i, payload in enumerate(payloads):
        name = args.fixture if len(payloads) == 1 else f"{args.fixture}-{i + 1}"
        for path in write_previews(payload, name, args.out, devices):
            print(path)
    return 0


def cmd_capture(args: argparse.Namespace) -> int:
    tokens = Store(args.data).load_tokens()
    if tokens is None:
        print("No Rivian session saved; run login first.", file=sys.stderr)
        return 1

    async def go() -> list:
        # Ask for everything the library knows about, so captures reveal new or changed fields.
        async with RivianSource(tokens, fields=VEHICLE_STATE_PROPERTIES, topics=PARALLAX_RVMS) as source:
            return [await source.fetch(v) for v in await source.vehicles()]

    try:
        raws = asyncio.run(go())
    except SourceError as ex:
        print(f"Capture failed: {ex}", file=sys.stderr)
        return 1
    for path in write_capture(raws, args.data, datetime.now(UTC)):
        print(path)
    return 0


COMMANDS = {
    "login": cmd_login,
    "run": cmd_run,
    "once": cmd_once,
    "preview": cmd_preview,
    "capture": cmd_capture,
}

if __name__ == "__main__":
    sys.exit(main())
