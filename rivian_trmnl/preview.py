"""Render trmnl/full.liquid locally, wrapped the way TRMNL wraps it, for side-by-side checks with mockups/."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from liquid import Template

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_PATH = ROOT / "trmnl" / "full.liquid"
PAYLOAD_FIXTURES = ROOT / "tests" / "fixtures" / "payloads"

# TRMNL supplies these wrapper classes; sizes are CSS pixels.
SCREENS = {
    "og": ("screen screen--og screen--md screen--1bit", 800, 480),
    "x": ("screen screen--v2 screen--lg screen--4bit", 1040, 780),
}


def render_markup(merge_variables: dict[str, Any], template_text: str | None = None) -> str:
    text = template_text if template_text is not None else TEMPLATE_PATH.read_text()
    return Template(text).render(**merge_variables)


def render_page(merge_variables: dict[str, Any], device: str, title: str = "preview") -> str:
    classes, width, height = SCREENS[device]
    markup = render_markup(merge_variables)
    return f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>{html.escape(title)} ({device})</title>
<link rel="stylesheet" href="https://trmnl.com/css/latest/plugins.css">
<script src="https://trmnl.com/js/latest/plugins.js"></script>
<style>
  body {{ margin: 0; padding: 24px; background: #9a9a9a; }}
  .screen {{ width: {width}px; height: {height}px; margin: 0 auto; background: #fff; overflow: hidden; }}
  .view {{ width: 100%; height: 100%; }}
</style>
</head>
<body>
<div class="{classes}"><div class="view view--full">
{markup}
</div></div>
</body>
</html>
"""


def write_previews(
    merge_variables: dict[str, Any], name: str, out_dir: Path, devices: tuple[str, ...] = ("og", "x")
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for device in devices:
        path = out_dir / f"{name}-{device}.html"
        path.write_text(render_page(merge_variables, device, title=name))
        paths.append(path)
    return paths
