"""Encrypted backup and restore: round trip, wrong passphrase, hostile archive."""
import gzip
import io
import json
import shutil
import sqlite3
import subprocess
import tarfile
from pathlib import Path

import pytest

from picframe3 import backup

pytestmark = pytest.mark.skipif(shutil.which("gpg") is None or shutil.which("git") is None,
                                reason="needs gpg and git")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    cfg = h / ".config" / "picframe3"
    cfg.mkdir(parents=True)
    monkeypatch.setattr(backup, "HOME", h)
    monkeypatch.setattr(backup, "CONFIG_DIR", cfg)
    monkeypatch.setattr(backup, "CONFIG_FILE", cfg / "config.yaml")
    monkeypatch.setattr(backup, "SETTINGS", cfg / "backup.json")
    monkeypatch.setattr(backup, "PASS_FILE", cfg / "backup.pass")
    monkeypatch.setattr(backup, "DEPLOY_KEY", cfg / "backup_key")
    monkeypatch.setattr(backup, "WORK", h / ".cache" / "backup")
    monkeypatch.setattr(backup, "DEFAULT_DB", h / ".local" / "share" / "picframe3" / "library.db3")
    monkeypatch.setattr(backup, "_fstab_extra", lambda: "UUID=abc /mnt/hdd ext4 defaults 0 2\n")
    monkeypatch.setattr(backup, "_crontab", lambda: "")
    monkeypatch.setattr(backup, "_boot_dir", lambda: h / "boot")
    return h


def _populate(h):
    (h / ".config/picframe3/config.yaml").write_text("library:\n  include_videos: true\n")
    (h / ".config/picframe3/companions.env").write_text("OWM_KEY=secret123\n")
    (h / ".config/picframe3/backup.pass").write_text("hunter2hunter2\n")
    (h / ".config/picframe3/backup_key").write_text("PRIVATE KEY")
    db = h / ".local/share/picframe3/library.db3"
    db.parent.mkdir(parents=True)
    conn = sqlite3.connect(db)
    conn.execute("create table files (id integer primary key, path text)")
    conn.execute("insert into files (path) values ('/a.jpg')")
    conn.commit()
    conn.close()


def test_the_passphrase_and_deploy_key_are_not_in_the_backup(home, tmp_path):
    _populate(home)
    stage = tmp_path / "stage"
    stage.mkdir()
    found = backup.collect(stage)
    assert "config/companions.env" in found and "library.db3" in found
    assert not any("backup.pass" in f or "backup_key" in f for f in found)


def test_round_trip_and_wrong_passphrase(home, tmp_path):
    _populate(home)
    stage = tmp_path / "stage"
    stage.mkdir()
    backup.collect(stage)
    blob = backup.encrypt(backup.make_archive(stage), "correct horse")
    assert b"secret123" not in blob
    assert gzip.decompress(backup.decrypt(blob, "correct horse"))[:1]
    with pytest.raises(backup.BackupError):
        backup.decrypt(blob, "wrong")


def test_archive_is_repeatable(home, tmp_path):
    _populate(home)
    a = tmp_path / "a"; a.mkdir()
    (a / "files").mkdir(); (a / "files" / "x").write_text("1")
    assert backup.make_archive(a) == backup.make_archive(a)


def test_push_replaces_history_and_skips_when_unchanged(home, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    assert backup.push_snapshot(b"one", "h1", str(bare), "main") is True
    assert backup.push_snapshot(b"one", "h1", str(bare), "main") is False   # unchanged
    assert backup.push_snapshot(b"two", "h2", str(bare), "main") is True
    count = subprocess.run(["git", "--git-dir", str(bare), "rev-list", "--count", "main"],
                           capture_output=True, text=True).stdout.strip()
    assert count == "1"                      # one snapshot, not a growing history


def test_full_backup_then_restore_on_a_new_card(home, tmp_path, monkeypatch):
    _populate(home)
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    backup.SETTINGS.write_text(json.dumps({"repo": str(bare), "branch": "main"}))
    ns = type("A", (), {"quiet": True})()
    assert backup.cmd_run(ns) == 0

    # a brand-new card: empty home
    new = tmp_path / "newhome"
    cfg = new / ".config" / "picframe3"
    monkeypatch.setattr(backup, "HOME", new)
    monkeypatch.setattr(backup, "CONFIG_DIR", cfg)
    monkeypatch.setattr(backup, "CONFIG_FILE", cfg / "config.yaml")
    monkeypatch.setattr(backup, "SETTINGS", cfg / "backup.json")
    monkeypatch.setattr(backup, "PASS_FILE", cfg / "backup.pass")
    monkeypatch.setattr(backup, "DEFAULT_DB", new / ".local/share/picframe3/library.db3")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
    pf = tmp_path / "pp"
    pf.write_text("hunter2hunter2\n")
    args = type("A", (), {"file": str(clone / backup.ARCHIVE_NAME), "repo": None,
                          "passphrase_file": str(pf), "force": False,
                          "apply_system": False})()
    assert backup.cmd_restore(args) == 0
    assert (cfg / "companions.env").read_text() == "OWM_KEY=secret123\n"
    conn = sqlite3.connect(new / ".local/share/picframe3/library.db3")
    assert conn.execute("select path from files").fetchone()[0] == "/a.jpg"
    assert "/mnt/hdd" in (new / "picframe-restore" / "fstab-extra.txt").read_text()


def test_restore_refuses_a_hostile_archive(tmp_path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        info = tarfile.TarInfo("files/../../evil")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    raw.seek(0)
    with tarfile.open(fileobj=raw) as tar:
        with pytest.raises(backup.BackupError):
            backup._safe_members(tar)


def test_backup_units_ship_in_the_wheel_and_run_the_quiet_job():
    root = Path(__file__).resolve().parent.parent
    pyproject = (root / "pyproject.toml").read_text()
    for name in ("picframe3-backup@.service", "picframe3-backup@.timer"):
        assert (root / "packaging" / name).exists()
        assert f'"packaging/{name}"' in pyproject
    unit = (root / "packaging" / "picframe3-backup@.service").read_text()
    assert "backup run --quiet" in unit and "User=%i" in unit
