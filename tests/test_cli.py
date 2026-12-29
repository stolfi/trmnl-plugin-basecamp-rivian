import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FakeHttp, FakeSource

from rivian_trmnl import __main__ as cli
from rivian_trmnl.app import Deps
from rivian_trmnl.capture import REDACTED_VIN, redact, write_capture
from rivian_trmnl.snapshot import RawVehicleData
from rivian_trmnl.store import Store

RAW = json.loads((Path(__file__).parent / "fixtures" / "raw" / "r2_plugged_in.json").read_text())

CONFIG = """\
timezone: America/New_York
image_base_url: https://example.com/images
vehicles:
  - vin: TESTVIN0000000001
    webhook_url: https://usetrmnl.com/api/custom_plugins/aaaa
"""


def test_rivian_library_logger_is_silenced():
    cli.configure_logging(verbose=True)

    assert logging.getLogger("rivian").getEffectiveLevel() == logging.CRITICAL
    assert logging.getLogger("rivian.rivian").getEffectiveLevel() == logging.CRITICAL


def test_preview_fixture_writes_html(tmp_path, capsys):
    code = cli.main(["preview", "--fixture", "charging", "--device", "og", "--out", str(tmp_path)])

    assert code == 0
    page = (tmp_path / "charging-og.html").read_text()
    assert "CHARGING" in page
    assert capsys.readouterr().out.strip().endswith("charging-og.html")


def test_preview_unknown_fixture_lists_choices(tmp_path, capsys):
    assert cli.main(["preview", "--fixture", "nope", "--out", str(tmp_path)]) == 2
    assert "charging" in capsys.readouterr().err


def test_missing_config_is_a_friendly_error(tmp_path, capsys):
    assert cli.main(["--config", str(tmp_path / "config.yaml"), "once", "--dry-run"]) == 2
    assert "config.example.yaml" in capsys.readouterr().err


def test_once_dry_run_prints_payloads_without_pushing(tmp_path, monkeypatch, capsys):
    (tmp_path / "config.yaml").write_text(CONFIG)
    store = Store(tmp_path / "data")
    store.save_tokens({"user_session_token": "u"})
    http = FakeHttp()
    source = FakeSource({"TESTVIN0000000001": RawVehicleData.from_dict(RAW)})

    @asynccontextmanager
    async def fake_deps(data_dir):
        yield Deps(store=store, open_source=source.opener(), post=http.post, fetch_json=http.fetch_json)

    monkeypatch.setattr(cli.app, "default_deps", fake_deps)

    code = cli.main(["--config", str(tmp_path / "config.yaml"), "--data", str(tmp_path / "data"), "once", "--dry-run"])

    out = capsys.readouterr().out
    assert code == 0
    assert "# …0001:" in out and "bytes" in out
    assert '"state": "plugged_in"' in out
    assert http.posts == []


def test_capture_requires_a_session(tmp_path, capsys):
    assert cli.main(["--data", str(tmp_path), "capture"]) == 1
    assert "login" in capsys.readouterr().err


def test_redact_removes_identifying_data():
    data = json.loads(json.dumps(RAW))
    data["vehicle"]["vin"] = "7PDREALVIN0123456"
    data["vehicle"]["id"] = "01-9876543210"
    data["vehicle"]["vehicle"] |= {"vin": "7PDREALVIN0123456", "id": "01-9876543210"}  # Rivian repeats them here
    data["state"]["activeDriverName"] = {"timeStamp": "t", "value": "Real Name"}
    data["parallax"]["dynamics.vehicle.gnss"]["gnssLocation"].update(latitude=40.0, longitude=-83.0)

    out = redact(RawVehicleData.from_dict(data))

    text = json.dumps(out)
    assert "7PDREALVIN0123456" not in text and "9876543210" not in text and "Real Name" not in text
    assert "40.0" not in text and "-83.0" not in text
    assert out["vehicle"]["vin"] == REDACTED_VIN
    assert out["parallax"]["energy.high_voltage.battery_state"] == RAW["parallax"]["energy.high_voltage.battery_state"]


def test_write_capture_names_files_by_model_and_vin_suffix(tmp_path):
    raw = RawVehicleData.from_dict(RAW)

    paths = write_capture([raw], tmp_path, datetime(2026, 10, 7, 12, 0, tzinfo=UTC))

    assert [p.relative_to(tmp_path).as_posix() for p in paths] == ["captures/20261007T120000Z/r2-0001.json"]
    assert json.loads(paths[0].read_text())["vehicle"]["vin"] == REDACTED_VIN


@pytest.mark.parametrize("command", ["login", "run", "once", "preview", "capture"])
def test_every_command_is_wired(command):
    assert command in cli.COMMANDS
    assert cli.build_parser().parse_args(([command])).command == command
