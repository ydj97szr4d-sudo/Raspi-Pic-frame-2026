"""The settings page's Update button: the module, the files it relies on, the API."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from picframe3 import update
from picframe3.config import Config
from picframe3.wizard import _rule_for

PACKAGING = Path(__file__).resolve().parent.parent / "packaging"


# -- the log ----------------------------------------------------------------

def test_the_log_is_read_from_an_offset_and_colour_codes_are_removed(tmp_path):
    log = tmp_path / "u.log"
    log.write_bytes(b"\x1b[32m   \xe2\x9c\x93\x1b[0m one\ntwo\n")
    text, start, end = update.read_log(0, str(log))
    assert text == "   ✓ one\ntwo\n" and start == 0
    log.write_bytes(log.read_bytes() + b"three\n")
    more, start2, end2 = update.read_log(end, str(log))
    assert more == "three\n" and start2 == end and end2 == log.stat().st_size


def test_a_new_run_truncating_the_log_restarts_the_page_from_the_top(tmp_path):
    log = tmp_path / "u.log"
    log.write_text("a long first run\n" * 50)
    _, _, end = update.read_log(0, str(log))
    log.write_text("fresh\n")                      # systemd truncated it
    text, start, _ = update.read_log(end, str(log))
    assert text == "fresh\n" and start == 0


def test_a_missing_log_is_empty_not_an_error(tmp_path):
    assert update.read_log(0, str(tmp_path / "nope")) == ("", 0, 0)


# -- the state --------------------------------------------------------------

@pytest.fixture
def systemd(monkeypatch):
    monkeypatch.setattr(update, "available", lambda: True)
    shown = {}
    monkeypatch.setattr(update, "_show", lambda user: dict(shown))
    return shown


def test_the_state_follows_the_unit(systemd, tmp_path):
    log = str(tmp_path / "u.log")
    systemd.update(ActiveState="activating", Result="success")
    assert update.state("pi", log) == "running"
    systemd.update(ActiveState="failed", Result="exit-code")
    assert update.state("pi", log) == "failed"
    systemd.update(ActiveState="inactive", Result="success")
    assert update.state("pi", log) == "idle"          # nothing logged yet
    Path(log).write_text("...\n" + update.OK_MARKER + ", 2026-12-14 08:00:00 ==\n")
    assert update.state("pi", log) == "ok"


def test_without_the_helper_the_button_is_unavailable(monkeypatch):
    monkeypatch.setattr(update, "available", lambda: False)
    assert update.state("pi") == "unavailable"
    with pytest.raises(update.UpdateError, match="picframe3 setup"):
        update.start("pi")


def test_starting_asks_systemd_for_exactly_the_one_unit(systemd, monkeypatch):
    systemd.update(ActiveState="inactive", Result="success")
    calls = []

    def fake(*args):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(update, "_systemctl", fake)
    update.start("pi")
    assert calls == [("start", "--no-block", "picframe3-update@pi.service")]


def test_a_second_press_while_running_is_refused(systemd):
    systemd.update(ActiveState="activating")
    with pytest.raises(update.UpdateError, match="already running"):
        update.start("pi")


def test_a_polkit_refusal_says_what_to_do(systemd, monkeypatch):
    systemd.update(ActiveState="inactive", Result="success")
    monkeypatch.setattr(update, "_systemctl", lambda *a: subprocess.CompletedProcess(
        a, 1, "", "Access denied"))
    with pytest.raises(update.UpdateError, match="Access denied.*picframe3 setup"):
        update.start("pi")


# -- the permission files ---------------------------------------------------

def test_the_polkit_rule_names_exactly_one_unit():
    rule = _rule_for("pi", "65-picframe3-update.rules")
    assert 'picframe3-update@pi.service' in rule and 'subject.user !== "pi"' in rule
    body = "\n".join(line for line in rule.splitlines()
                     if not line.lstrip().startswith("//"))
    assert "@USER@" not in body
    assert "manage-unit-files" not in rule
    assert body.count("action.lookup") == 1


def test_the_unit_runs_the_helper_and_nothing_else():
    unit = (PACKAGING / "picframe3-update@.service").read_text(encoding="utf-8")
    assert f"ExecStart={update.HELPER} run %i" in unit
    assert unit.count("ExecStart=") == 1
    assert update.LOG in unit


def test_the_helper_takes_nothing_from_the_page():
    script = (PACKAGING / "update-helper.sh").read_text(encoding="utf-8")
    assert "update-helper run <user>" in script
    # The tree comes from a record the installer wrote, never an argument.
    assert "source_tree" in script and '"${3' not in script
    assert update.OK_MARKER in script
    # It will not run a tree the frame's user does not own as root.
    assert "is not owned by" in script


@pytest.mark.parametrize("args", [[], ["run"], ["frob", "pi"]])
def test_the_helper_rejects_bad_arguments(args):
    result = subprocess.run(["bash", str(PACKAGING / "update-helper.sh"), *args],
                            capture_output=True, text=True)
    assert result.returncode == 2 and "usage" in result.stderr


@pytest.mark.parametrize("name", ["update-helper.sh", "install.sh", "install_companions.sh"])
def test_the_shell_scripts_parse(name):
    assert subprocess.run(["bash", "-n", str(PACKAGING / name)]).returncode == 0


def test_the_installer_records_where_the_tree_is():
    script = (PACKAGING / "install.sh").read_text(encoding="utf-8")
    assert "source_tree" in script


# -- the web API ------------------------------------------------------------

@pytest.fixture
def web(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from picframe3.app import PicFrame
    from picframe3.control.http import HttpServer
    from picframe3.library.db import Library

    cfg = Config()
    cfg.library.picture_folders = [str(tmp_path / "Pictures")]
    cfg.library.database = str(tmp_path / "library.db3")
    frame = PicFrame(cfg)
    frame.library = Library(cfg.library.database)
    yield TestClient(HttpServer(frame, cfg.http).api), frame
    frame.library.close()


def test_the_page_can_ask_where_the_update_stands(web, monkeypatch):
    client, _ = web
    monkeypatch.setattr(update, "available", lambda: False)
    body = client.get("/api/update").json()
    assert body["available"] is False and body["state"] == "unavailable"


def test_pressing_update_saves_first_and_starts_the_job(web, monkeypatch):
    client, frame = web
    started, saved = [], []
    monkeypatch.setattr(update, "start", lambda *a: started.append(True))
    monkeypatch.setattr(frame, "save_config", lambda *a, **k: saved.append(True))
    monkeypatch.setattr(type(frame), "state",
                        lambda self: type("S", (), {"unsaved_changes": True})())
    body = client.post("/api/update").json()
    assert body == {"ok": True, "saved": True}
    assert started and saved


def test_a_refusal_comes_back_as_words_for_the_page(web, monkeypatch):
    client, frame = web

    def refuse():
        raise update.UpdateError("an update is already running.")

    monkeypatch.setattr(update, "start", refuse)
    monkeypatch.setattr(type(frame), "state",
                        lambda self: type("S", (), {"unsaved_changes": False})())
    response = client.post("/api/update")
    assert response.status_code == 409
    assert "already running" in response.json()["detail"]
