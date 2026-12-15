"""Encrypted backup of everything on the SD card that is not a photograph.

The code lives on GitHub and the pictures live on the external drive; what
dies with the card is the *state*: the settings, the secrets in them (MQTT
password, API keys), the photo index with its play counts and recentre
points, the Syncthing identity, and a few system lines (the drive's fstab
entry, the HDMI settings).  This gathers those into one archive, encrypts it
with a passphrase (``gpg --symmetric``, AES-256 with an integrity check) and
pushes it to a *private* Git repository, where it replaces the previous
snapshot -- one commit, so the repository stays the size of one backup.

Everything is read-only on the frame's side, and nothing here needs root.

Run on the Pi as ``picframe3 backup setup|run|status``, and on a fresh card
as ``picframe3 restore`` -- or, before the frame is installed at all, as
``python3 src/picframe3/backup.py restore --repo URL`` from the source tree:
this module uses only the standard library and imports nothing else of the
package, so it runs on its own.

Deliberately not included: photographs, the edit originals and the deleted
folder (move them to the external drive with ``library.edit_backup_folder``
and ``library.deleted_folder`` if you want them to survive the card), Wi-Fi
passwords (type them into Raspberry Pi Imager), and SSH private keys.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
CONFIG_DIR = HOME / ".config" / "picframe3"
CONFIG_FILE = CONFIG_DIR / "config.yaml"
SETTINGS = CONFIG_DIR / "backup.json"          # {"repo": ..., "branch": ...}
PASS_FILE = CONFIG_DIR / "backup.pass"         # the passphrase, 0600
DEPLOY_KEY = CONFIG_DIR / "backup_key"         # SSH key that may push to the repo
WORK = HOME / ".cache" / "picframe3" / "backup"
ARCHIVE_NAME = "picframe-backup.tar.gz.gpg"
DEFAULT_DB = HOME / ".local" / "share" / "picframe3" / "library.db3"
#: Files in the config folder that belong to the backup itself and so must not
#: be inside it (the passphrase would be sealed in the thing it opens).
_NOT_BACKED_UP = {"backup.pass", "backup_key", "backup_key.pub"}

README = """\
# picframe backup

An encrypted snapshot of the picture frame's settings and state. It holds no
photographs. `picframe-backup.tar.gz.gpg` is encrypted with a passphrase;
without it this file is unreadable. Only the latest snapshot is kept.

Restore onto a new card: see docs/INSTALL.md in the main repository,
"If the memory card dies".
"""


class BackupError(Exception):
    """Something the person can fix; printed without a traceback."""


# ------------------------------------------------------------------ helpers
def _say(text: str = "") -> None:
    print(text, flush=True)


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(cmd, **kw)


def _need(tool: str, package: str) -> None:
    if shutil.which(tool) is None:
        raise BackupError(f"`{tool}` is not installed. Install it with: "
                          f"sudo apt-get install -y {package}")


def _read_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _git_env() -> dict:
    """Environment that makes git push with the backup's own deploy key."""
    env = dict(os.environ)
    if DEPLOY_KEY.exists():
        env["GIT_SSH_COMMAND"] = (
            f"ssh -i {DEPLOY_KEY} -o IdentitiesOnly=yes "
            "-o StrictHostKeyChecking=accept-new")
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _ssh_url(repo: str) -> str:
    """https://github.com/o/r(.git) -> git@github.com:o/r.git (a deploy key
    works over SSH only); anything else is returned unchanged."""
    match = re.match(r"https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?/?$", repo)
    if match:
        return f"git@github.com:{match.group(1)}/{match.group(2)}.git"
    return repo


# --------------------------------------------------------------- encryption
def _gpg(extra: list[str], data: bytes, passphrase: str) -> subprocess.CompletedProcess:
    """Run gpg with the passphrase on a pipe, never on the command line (where
    ``ps`` would show it) and never in a file."""
    _need("gpg", "gnupg")
    read_end, write_end = os.pipe()
    try:
        os.write(write_end, (passphrase + "\n").encode())
        os.close(write_end)
        write_end = -1
        return subprocess.run(
            ["gpg", "--batch", "--yes", "--quiet", "--pinentry-mode", "loopback",
             "--passphrase-fd", str(read_end), *extra, "--output", "-"],
            input=data, capture_output=True, pass_fds=(read_end,))
    finally:
        os.close(read_end)
        if write_end != -1:
            os.close(write_end)


def encrypt(plain: bytes, passphrase: str) -> bytes:
    """AES-256, passphrase-based, integrity-checked (OpenPGP symmetric)."""
    result = _gpg(["--symmetric", "--cipher-algo", "AES256", "--s2k-digest-algo",
                   "SHA512", "--s2k-count", "65011712", "--compress-algo", "none"],
                  plain, passphrase)
    if result.returncode != 0:
        raise BackupError("gpg could not encrypt the backup: "
                          + result.stderr.decode(errors="replace").strip())
    return result.stdout


def decrypt(blob: bytes, passphrase: str) -> bytes:
    result = _gpg(["--decrypt"], blob, passphrase)
    if result.returncode != 0:
        raise BackupError("could not decrypt: wrong passphrase, or the file is "
                          "damaged. " + result.stderr.decode(errors="replace").strip())
    return result.stdout


# ------------------------------------------------------------ what to save
def _library_path() -> Path:
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
        value = (data.get("library") or {}).get("database")
        if value:
            return Path(os.path.expanduser(value))
    except Exception:
        pass
    return DEFAULT_DB


def _copy_database(source: Path, destination: Path) -> bool:
    """A consistent copy of a live SQLite file (plain copying can catch it
    mid-write)."""
    if not source.exists():
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(destination)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return True


def _fstab_extra() -> str:
    """fstab lines other than the system's own (root and boot): the photo
    drive's mount, a NAS, a swap file -- whatever the person added."""
    try:
        lines = Path("/etc/fstab").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    keep = []
    for line in lines:
        fields = line.split()
        if not fields or line.lstrip().startswith("#") or len(fields) < 2:
            continue
        if fields[1] in ("/", "/boot", "/boot/firmware") or fields[2:3] == ["proc"]:
            continue
        keep.append(line)
    return "\n".join(keep) + ("\n" if keep else "")


def _boot_dir() -> Path:
    new = Path("/boot/firmware")
    return new if (new / "config.txt").exists() else Path("/boot")


def _crontab() -> str:
    if shutil.which("crontab") is None:
        return ""
    result = _run(["crontab", "-l"])
    return result.stdout if result.returncode == 0 else ""


def _source_commit() -> str:
    try:
        tree = (CONFIG_DIR / "source_tree").read_text(encoding="utf-8").strip()
        result = _run(["git", "-C", tree, "rev-parse", "--short", "HEAD"])
        return result.stdout.strip() if result.returncode == 0 else ""
    except OSError:
        return ""


def collect(stage: Path) -> list[str]:
    """Copy everything worth keeping into ``stage/files``; return what was found."""
    files = stage / "files"
    found: list[str] = []

    def put(source: Path, relative: str) -> None:
        if not source.is_file():
            return
        target = files / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        found.append(relative)

    if CONFIG_DIR.is_dir():
        for path in sorted(CONFIG_DIR.rglob("*")):
            if path.is_file() and path.name not in _NOT_BACKED_UP:
                put(path, "config/" + str(path.relative_to(CONFIG_DIR)))

    if _copy_database(_library_path(), files / "library.db3"):
        found.append("library.db3")

    for base in (HOME / ".local" / "state" / "syncthing", HOME / ".config" / "syncthing"):
        for name in ("config.xml", "cert.pem", "key.pem", "https-cert.pem", "https-key.pem"):
            put(base / name, f"syncthing/{base.name}/{name}")

    put(HOME / ".ssh" / "authorized_keys", "ssh/authorized_keys")

    for name, text in (("crontab.txt", _crontab()), ("system/fstab-extra.txt", _fstab_extra())):
        if text.strip():
            target = files / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            found.append(name)
    boot = _boot_dir()
    put(boot / "config.txt", "system/config.txt")
    put(boot / "cmdline.txt", "system/cmdline.txt")
    put(Path("/etc/netdata/netdata.conf"), "system/netdata.conf")

    meta = {
        "made": time.strftime("%Y-%m-%d %H:%M:%S"),
        "user": getpass.getuser(),
        "home": str(HOME),
        "host": socket.gethostname(),
        "source_commit": _source_commit(),
        "files": found,
    }
    (stage / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return found


def make_archive(stage: Path) -> bytes:
    """A tar.gz of ``stage``, byte-for-byte repeatable for the same content
    (sorted, no timestamps) so an unchanged frame produces an unchanged hash."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in sorted(stage.rglob("*")):
            if not path.is_file():
                continue
            info = tar.gettarinfo(str(path), arcname=str(path.relative_to(stage)))
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o600
            with open(path, "rb") as handle:
                tar.addfile(info, handle)
    import gzip

    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()


# ---------------------------------------------------------------- git side
def _git(args: list[str], cwd: Path | None = None, check: bool = True):
    result = _run(["git", *args], cwd=cwd, env=_git_env())
    if check and result.returncode != 0:
        raise BackupError(f"git {' '.join(args[:2])} failed: "
                          + (result.stderr or result.stdout).strip())
    return result


def push_snapshot(blob: bytes, digest: str, repo: str, branch: str) -> bool:
    """Replace the repository's contents with this one snapshot.

    A fresh single-commit history is force-pushed every time: the archive is
    encrypted with a random salt, so it never diffs against the last one, and
    keeping each night's copy would grow the repository by a full backup a
    day.  Skips the push when nothing changed since the last one.
    """
    _need("git", "git")
    state = WORK / "last_hash"
    if state.exists() and state.read_text().strip() == digest:
        return False
    tree = WORK / "repo"
    shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir(parents=True)
    _git(["init", "-q", "-b", branch], cwd=tree)
    _git(["config", "user.name", "picframe backup"], cwd=tree)
    _git(["config", "user.email", "picframe-backup@localhost"], cwd=tree)
    (tree / ARCHIVE_NAME).write_bytes(blob)
    (tree / "README.md").write_text(README, encoding="utf-8")
    _git(["add", "-A"], cwd=tree)
    _git(["commit", "-q", "-m", "backup " + time.strftime("%Y-%m-%d %H:%M")], cwd=tree)
    _git(["remote", "add", "origin", _ssh_url(repo)], cwd=tree)
    _git(["push", "-q", "--force", "origin", f"HEAD:{branch}"], cwd=tree)
    state.write_text(digest + "\n")
    shutil.rmtree(tree, ignore_errors=True)
    return True


# -------------------------------------------------------------- commands
def cmd_setup(args) -> int:
    _need("gpg", "gnupg")
    _need("git", "git")
    _need("ssh-keygen", "openssh-client")
    repo = args.repo or _read_settings().get("repo")
    if not repo:
        raise BackupError("give the private repository: "
                          "picframe3 backup setup --repo https://github.com/you/name.git")
    _write_private(SETTINGS, json.dumps({"repo": repo, "branch": "main"}, indent=2))

    if not DEPLOY_KEY.exists():
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                        f"picframe-backup@{socket.gethostname()}", "-f", str(DEPLOY_KEY)],
                       check=True)
    if args.passphrase_file:
        passphrase = Path(args.passphrase_file).read_text().strip()
    elif PASS_FILE.exists() and not args.new_passphrase:
        passphrase = PASS_FILE.read_text().strip()
    else:
        _say("Choose the backup passphrase. You will need it again to restore,")
        _say("and nobody can recover it for you -- write it somewhere safe.")
        first = getpass.getpass("Passphrase: ")
        if len(first) < 8:
            raise BackupError("use at least 8 characters")
        if first != getpass.getpass("Again: "):
            raise BackupError("the two did not match")
        passphrase = first
    _write_private(PASS_FILE, passphrase + "\n")

    _say("")
    _say("One step on GitHub. Add this as a DEPLOY KEY with write access to")
    _say(f"  {repo}")
    _say("(repository -> Settings -> Deploy keys -> Add deploy key -> tick")
    _say(" 'Allow write access'):")
    _say("")
    _say(Path(str(DEPLOY_KEY) + ".pub").read_text().strip())
    _say("")
    _say("Then run:  picframe3 backup run")
    return 0


def cmd_run(args) -> int:
    settings = _read_settings()
    if not settings.get("repo") or not PASS_FILE.exists():
        if args.quiet:
            return 0                     # the nightly timer on a frame never set up
        raise BackupError("not set up yet: picframe3 backup setup --repo URL")
    passphrase = PASS_FILE.read_text().strip()
    with tempfile.TemporaryDirectory(prefix="picframe-backup-") as tmp:
        stage = Path(tmp)
        found = collect(stage)
        # The meta file carries the time, so hash the content without it.
        archive = make_archive(stage)
        # Hash the files, not the archive: meta.json carries the time, so the
        # archive differs every run even when nothing else does.
        content = hashlib.sha256()
        for path in sorted((stage / "files").rglob("*")):
            if path.is_file():
                content.update(str(path.relative_to(stage)).encode())
                content.update(path.read_bytes())
        digest = content.hexdigest()
        blob = encrypt(archive, passphrase)
    pushed = push_snapshot(blob, digest, settings["repo"], settings.get("branch", "main"))
    if not args.quiet:
        _say(f"{len(found)} files, {len(blob) // 1024} KiB encrypted; "
             + ("pushed." if pushed else "nothing changed since the last backup."))
    return 0


def cmd_status(args) -> int:
    settings = _read_settings()
    if not settings:
        _say("backup: not set up (picframe3 backup setup --repo URL)")
        return 0
    _say(f"repository  {settings.get('repo')}")
    _say(f"passphrase  {'saved on this card' if PASS_FILE.exists() else 'MISSING'}")
    last = WORK / "last_hash"
    if last.exists():
        _say("last push   " + time.strftime("%Y-%m-%d %H:%M",
                                           time.localtime(last.stat().st_mtime)))
    else:
        _say("last push   never")
    return 0


# ----------------------------------------------------------------- restore
def _safe_members(tar: tarfile.TarFile) -> list[tarfile.TarInfo]:
    """Only plain files inside the archive's own tree -- an archive can be
    crafted, and a restore must never write outside the folders it means to."""
    keep = []
    for member in tar.getmembers():
        name = member.name
        if (not member.isfile() or name.startswith("/") or ".." in Path(name).parts
                or not (name == "meta.json" or name.startswith("files/"))):
            raise BackupError(f"the backup contains something unexpected ({name!r}); "
                              "not restoring it")
        keep.append(member)
    return keep


def _place(source: Path, target: Path, force: bool, done: list[str]) -> None:
    if target.exists():
        if not force and target.read_bytes() == source.read_bytes():
            return
        backup = target.with_name(target.name + time.strftime(".before-restore-%Y%m%d%H%M%S"))
        shutil.move(str(target), str(backup))
        done.append(f"kept the existing {target} as {backup.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    if "backup" not in target.name and (target.suffix in (".pem", ".env") or target.name == "key.pem"):
        os.chmod(target, 0o600)
    done.append(f"restored {target}")


def cmd_restore(args) -> int:
    _need("gpg", "gnupg")
    if args.file:
        blob = Path(args.file).read_bytes()
    elif args.repo:
        _need("git", "git")
        tmp = Path(tempfile.mkdtemp(prefix="picframe-restore-"))
        _say("Fetching the backup. GitHub will ask for your username and, as the")
        _say("password, a personal access token with read access to that repository")
        _say("(GitHub -> Settings -> Developer settings -> Fine-grained tokens).")
        env = dict(os.environ)
        result = subprocess.run(["git", "clone", "--depth", "1", args.repo, str(tmp / "r")],
                                env=env)
        if result.returncode != 0:
            raise BackupError("could not clone the backup repository")
        blob = (tmp / "r" / ARCHIVE_NAME).read_bytes()
        shutil.rmtree(tmp, ignore_errors=True)
    else:
        raise BackupError("give --repo URL (or --file picframe-backup.tar.gz.gpg)")

    passphrase = (Path(args.passphrase_file).read_text().strip() if args.passphrase_file
                  else getpass.getpass("Backup passphrase: "))
    import gzip

    archive = decrypt(blob, passphrase)
    done: list[str] = []
    with tempfile.TemporaryDirectory(prefix="picframe-restore-") as tmp:
        root = Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(gzip.decompress(archive))) as tar:
            members = _safe_members(tar)
            for member in members:
                data = tar.extractfile(member).read()          # type: ignore[union-attr]
                target = root / member.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        meta = json.loads((root / "meta.json").read_text(encoding="utf-8"))
        if meta.get("user") != getpass.getuser():
            _say(f"! This backup was made for user '{meta.get('user')}', you are "
                 f"'{getpass.getuser()}'. Paths inside the settings may need editing.")
        files = root / "files"

        for path in sorted((files / "config").rglob("*")) if (files / "config").is_dir() else []:
            if path.is_file():
                _place(path, CONFIG_DIR / path.relative_to(files / "config"), args.force, done)
        if (files / "library.db3").exists():
            target = _library_path() if CONFIG_FILE.exists() else DEFAULT_DB
            _place(files / "library.db3", target, args.force, done)
        for folder in (files / "syncthing").glob("*") if (files / "syncthing").is_dir() else []:
            base = HOME / ".local" / "state" / "syncthing" if folder.name == "syncthing" \
                else HOME / ".config" / "syncthing"
            for path in folder.iterdir():
                _place(path, base / path.name, args.force, done)
        if (files / "ssh" / "authorized_keys").exists():
            _place(files / "ssh" / "authorized_keys", HOME / ".ssh" / "authorized_keys",
                   args.force, done)
            os.chmod(HOME / ".ssh" / "authorized_keys", 0o600)
        if (files / "crontab.txt").exists() and not _crontab().strip() and shutil.which("crontab"):
            _run(["crontab", str(files / "crontab.txt")])
            done.append("restored your crontab")

        notes = HOME / "picframe-restore"
        if (files / "system").is_dir():
            if notes.exists():
                shutil.rmtree(notes)
            shutil.copytree(files / "system", notes)
            done.append(f"saved the system files in {notes} (not applied)")
            if args.apply_system:
                done.extend(_apply_system(files / "system"))

    # The passphrase file is not in the backup; save it again so the nightly
    # job works without asking.
    if SETTINGS.exists() or args.repo:
        if args.repo:
            _write_private(SETTINGS, json.dumps({"repo": args.repo, "branch": "main"}, indent=2))
        _write_private(PASS_FILE, passphrase + "\n")
        done.append("saved the passphrase for the nightly backup (run `picframe3 backup setup` "
                    "to add this Pi's deploy key)")
    for line in done:
        _say("  " + line)
    _say("")
    _say("Next: cd ~/digital-picture-frame-pi-2026 && bash packaging/update.sh")
    if (notes / "fstab-extra.txt").exists() and not args.apply_system:
        _say("Then the drive: re-run with --apply-system to add its /etc/fstab "
             "line and the HDMI settings (asks for sudo).")
    return 0


def _apply_system(system: Path) -> list[str]:
    """The root-owned parts: drive mounts, HDMI settings. Only ever *adds* what
    is missing; nothing existing is rewritten."""
    done: list[str] = []

    def sudo(*cmd: str) -> bool:
        return subprocess.run(["sudo", *cmd]).returncode == 0

    fstab_extra = system / "fstab-extra.txt"
    if fstab_extra.exists():
        have = Path("/etc/fstab").read_text(encoding="utf-8")
        for line in fstab_extra.read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if len(fields) < 2 or re.search(rf"\s{re.escape(fields[1])}\s", have):
                continue
            sudo("mkdir", "-p", fields[1])
            if subprocess.run(["sudo", "tee", "-a", "/etc/fstab"], input=line + "\n",
                              text=True, capture_output=True).returncode == 0:
                done.append(f"added to /etc/fstab: {line}")
        if done:
            sudo("systemctl", "daemon-reload")
            sudo("mount", "-a")
    boot = _boot_dir()
    config_txt = system / "config.txt"
    if config_txt.exists():
        have_lines = {l.strip() for l in (boot / "config.txt").read_text().splitlines()}
        missing = [l for l in config_txt.read_text().splitlines()
                   if l.strip() and not l.lstrip().startswith("#") and l.strip() not in have_lines]
        if missing:
            block = "\n# restored by picframe3 restore\n" + "\n".join(missing) + "\n"
            if subprocess.run(["sudo", "tee", "-a", str(boot / "config.txt")], input=block,
                              text=True, capture_output=True).returncode == 0:
                done.append(f"added {len(missing)} line(s) to {boot / 'config.txt'} (reboot to apply)")
    cmdline = system / "cmdline.txt"
    if cmdline.exists():
        current = (boot / "cmdline.txt").read_text().strip()
        extra = [t for t in cmdline.read_text().split() if t not in current.split()
                 and not t.startswith(("root=", "PARTUUID", "init=", "console="))]
        if extra:
            new = current + " " + " ".join(extra) + "\n"
            if subprocess.run(["sudo", "tee", str(boot / "cmdline.txt")], input=new, text=True,
                              capture_output=True).returncode == 0:
                done.append(f"added to {boot / 'cmdline.txt'}: {' '.join(extra)} (reboot to apply)")
    netdata = system / "netdata.conf"
    if netdata.exists() and Path("/etc/netdata").is_dir():
        if sudo("cp", str(netdata), "/etc/netdata/netdata.conf"):
            sudo("systemctl", "restart", "netdata")
            done.append("restored /etc/netdata/netdata.conf")
    return done


# ------------------------------------------------------------------- entry
def add_arguments(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="action")
    setup = sub.add_parser("setup", help="choose the repository and passphrase")
    setup.add_argument("--repo", help="the private repository (https or ssh URL)")
    setup.add_argument("--passphrase-file", help="read the passphrase from this file")
    setup.add_argument("--new-passphrase", action="store_true",
                       help="replace the saved passphrase")
    run = sub.add_parser("run", help="back up now")
    run.add_argument("--quiet", action="store_true", help="for the nightly timer")
    sub.add_parser("status", help="show where the backup goes and when it last ran")


def add_restore_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", help="the private backup repository URL")
    parser.add_argument("--file", help="a downloaded picframe-backup.tar.gz.gpg instead")
    parser.add_argument("--passphrase-file")
    parser.add_argument("--force", action="store_true",
                        help="replace files that already exist (the old ones are kept "
                             "beside them)")
    parser.add_argument("--apply-system", action="store_true",
                        help="also add the drive's fstab line and HDMI settings (sudo)")


def dispatch_backup(args) -> int:
    try:
        action = getattr(args, "action", None)
        if action == "setup":
            return cmd_setup(args)
        if action == "run":
            return cmd_run(args)
        if action == "status" or action is None:
            return cmd_status(args)
    except BackupError as exc:
        print(f"backup: {exc}", file=sys.stderr)
        return 1
    return 2


def dispatch_restore(args) -> int:
    try:
        return cmd_restore(args)
    except BackupError as exc:
        print(f"restore: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    """Standalone entry: ``python3 backup.py backup ...`` / ``... restore ...``."""
    parser = argparse.ArgumentParser(prog="picframe-backup")
    top = parser.add_subparsers(dest="which", required=True)
    add_arguments(top.add_parser("backup"))
    add_restore_arguments(top.add_parser("restore"))
    args = parser.parse_args(argv)
    return dispatch_restore(args) if args.which == "restore" else dispatch_backup(args)


if __name__ == "__main__":
    raise SystemExit(main())
