"""The settings page's "Update the frame" button.

The update itself is not done here: it needs root (apt, systemd units) and the
frame has none -- its unit sets ``NoNewPrivileges=yes``.  So the work is one
fixed unit, ``picframe3-update@<user>``, running a fixed root-owned helper
(``/usr/local/lib/picframe3/update-helper``), and a polkit rule that lets this
one user start exactly that unit.  ``picframe3 setup`` installs all three; see
``packaging/update-helper.sh`` for what the update actually does.

All this module does is start that unit, say whether it is running, and hand
back what it has printed so far.  The unit is a separate job, not a child of
the frame, so the frame restarting in the middle of the update (which the
update causes) does not stop it -- and the page can pick the log up again as
soon as the frame is back.
"""

from __future__ import annotations

import getpass
import os
import re
import shutil
import subprocess

UNIT = "picframe3-update@{user}.service"
LOG = "/var/log/picframe3-update.log"
HELPER = "/usr/local/lib/picframe3/update-helper"
UNIT_FILE = "/etc/systemd/system/picframe3-update@.service"
POLKIT_RULE = "/etc/polkit-1/rules.d/65-picframe3-update.rules"

#: The helper prints this as its last line when every step worked.
OK_MARKER = "== update finished OK"

#: Most of the log handed back in one request, so a long first poll after a
#: reconnect cannot make one enormous response.
CHUNK = 64 * 1024

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def user_name() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


def unit(user: str | None = None) -> str:
    return UNIT.format(user=user or user_name())


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", *args], text=True, capture_output=True,
                          timeout=20)


def available() -> bool:
    """Whether the button can work here: systemd, and the three files setup installs.

    The polkit rule is not read -- ``/etc/polkit-1/rules.d`` is often
    unreadable by the user -- so a missing rule shows up as a refusal when the
    button is pressed, with a message that says so.
    """
    return (shutil.which("systemctl") is not None
            and os.path.exists(HELPER) and os.path.exists(UNIT_FILE))


def _show(user: str) -> dict[str, str]:
    try:
        out = _systemctl("show", unit(user), "-p", "ActiveState", "-p", "Result").stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def read_log(offset: int = 0, path: str = LOG) -> tuple[str, int, int]:
    """What the update has printed from ``offset`` on: (text, start, end).

    A smaller file than the offset means a new run truncated it (systemd does
    that when the unit starts), so reading restarts from the top -- ``start``
    says where the text really began, so the page knows to replace what it has
    rather than append.  Colour codes
    from the installers are removed; the page shows plain text.
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return "", 0, 0
    if offset < 0 or offset > size:
        offset = 0
    with open(path, "rb") as handle:
        handle.seek(offset)
        data = handle.read(CHUNK)
    text = _ANSI.sub("", data.decode("utf-8", errors="replace"))
    return text, offset, offset + len(data)


def state(user: str | None = None, log_path: str = LOG) -> str:
    """``unavailable``, ``running``, ``ok``, ``failed`` or ``idle``."""
    if not available():
        return "unavailable"
    shown = _show(user or user_name())
    active = shown.get("ActiveState", "")
    if active in ("activating", "active", "reloading", "deactivating"):
        return "running"
    if active == "failed" or (shown.get("Result") not in (None, "", "success")):
        return "failed"
    try:
        with open(log_path, "rb") as handle:
            handle.seek(max(0, os.path.getsize(log_path) - 2048))
            tail = handle.read().decode("utf-8", errors="replace")
    except OSError:
        return "idle"
    return "ok" if OK_MARKER in tail else "idle"


def snapshot(offset: int = 0, user: str | None = None, log_path: str = LOG) -> dict:
    text, start, end = read_log(offset, log_path)
    return {
        "available": available(),
        "state": state(user, log_path),
        "log": text,
        "start": start,
        "offset": end,
    }


class UpdateError(RuntimeError):
    """The update could not be started; worded for the settings page."""


def start(user: str | None = None) -> None:
    """Start the update job, or raise ``UpdateError`` saying why not."""
    user = user or user_name()
    if not available():
        raise UpdateError(
            "this frame has not got the update helper installed. Run "
            "'picframe3 setup' once from a terminal (or bash packaging/update.sh "
            "from the source tree), then try again."
        )
    if state(user) == "running":
        raise UpdateError("an update is already running.")
    result = _systemctl("start", "--no-block", unit(user))
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise UpdateError(
            "systemd would not start the update"
            + (f": {detail}" if detail else ".")
            + " The frame may be missing its polkit rule; run 'picframe3 setup' again."
        )
