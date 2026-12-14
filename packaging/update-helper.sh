#!/usr/bin/env bash
#
# Brings the frame up to date from GitHub -- the whole of packaging/update.sh --
# for the "Update" button in the settings page, and does nothing else.
#
#   update-helper run <user>
#
# Run by picframe3-update@<user>.service, the only unit the frame's polkit rule
# (65-picframe3-update.rules) lets the frame start. The frame itself has no
# route to root (its unit sets NoNewPrivileges=yes), so the root part lives
# here, in a script whose text is ours and which takes nothing from the web
# page: not a path, not a branch, not a command. The source tree it updates is
# the one the installer recorded in ~/.config/picframe3/source_tree.
#
# Why root, when update.sh is normally run as the owner with sudo for the apt
# steps: a unit started from the web page cannot type a sudo password. So the
# installers run as root here, told who the frame's user is (SUDO_USER) and
# where their home is, and everything they created is handed back to that
# user afterwards -- otherwise the next hand-run update would meet files it
# cannot overwrite.
#
# The git pull is done as the owner, so the tree stays theirs.
#
# Installed by `picframe3 setup` as /usr/local/lib/picframe3/update-helper.

set -euo pipefail

ACTION="${1:-}"
USER_NAME="${2:-}"

if [ "$ACTION" != "run" ] || [ -z "$USER_NAME" ]; then
  echo "usage: update-helper run <user>" >&2
  exit 2
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "update-helper must run as root (it is started by systemd)" >&2
  exit 2
fi
if ! id "$USER_NAME" >/dev/null 2>&1; then
  echo "no such user: $USER_NAME" >&2
  exit 2
fi

USER_HOME="$(getent passwd "$USER_NAME" | cut -d: -f6)"
RECORD="$USER_HOME/.config/picframe3/source_tree"

say() { printf '%s\n' "$*"; }

say "== picframe3 update, $(date '+%Y-%m-%d %H:%M:%S') =="

if [ ! -r "$RECORD" ]; then
  say "FAILED: no record of where the source tree is ($RECORD)."
  say "Run bash packaging/install.sh once from the source tree, then try again."
  exit 1
fi
TREE="$(head -n1 "$RECORD")"
case "$TREE" in /*) ;; *) say "FAILED: $RECORD does not hold an absolute path."; exit 1 ;; esac
if [ ! -f "$TREE/packaging/update.sh" ] || [ ! -d "$TREE/.git" ]; then
  say "FAILED: $TREE is not a git checkout of the frame's source."
  exit 1
fi
if [ "$(stat -c %U "$TREE")" != "$USER_NAME" ]; then
  say "FAILED: $TREE is not owned by $USER_NAME, so it will not be run as root."
  exit 1
fi
say "source tree: $TREE"

# An apt that something else is already using (the usual culprit is a package
# manager that stopped answering) would make every step below fail with a
# confusing message. Say so plainly instead.
if pgrep -x -a apt-get >/dev/null 2>&1 || pgrep -x -a dpkg >/dev/null 2>&1 \
   || pgrep -x -a apt >/dev/null 2>&1; then
  say "FAILED: another package manager is running right now:"
  pgrep -a -x apt-get || true
  pgrep -a -x dpkg || true
  pgrep -a -x apt || true
  say "Wait for it to finish (or stop it), then press Update again."
  exit 1
fi

export HOME="$USER_HOME"
export USER="$USER_NAME"
export LOGNAME="$USER_NAME"
export SUDO_USER="$USER_NAME"
export DEBIAN_FRONTEND=noninteractive
# Nothing in a root unit should ever wait for a person to answer.
export GIT_TERMINAL_PROMPT=0

say
say "-- pulling the latest from GitHub"
runuser -u "$USER_NAME" -- env HOME="$USER_HOME" git -C "$TREE" pull --ff-only

say
say "-- installing the app"
bash "$TREE/packaging/install.sh"

if [ -f "$USER_HOME/.config/picframe3/companions.env" ]; then
  say
  say "-- installing the companion services"
  bash "$TREE/packaging/install_companions.sh"
fi

# Everything above ran as root; hand back what belongs to the owner.
say
say "-- tidying file ownership"
for path in \
    "$USER_HOME/.local/share/picframe3" \
    "$USER_HOME/.config/picframe3" \
    "$USER_HOME/myenv" \
    "$USER_HOME/dht_mqtt.py" "$USER_HOME/motion_display.py" \
    "$USER_HOME/video_proxy.py" "$USER_HOME/panchang.py" \
    "$USER_HOME/faces.py" "$USER_HOME/faces_legacy.py"; do
  [ -e "$path" ] && chown -R "$USER_NAME:$(id -gn "$USER_NAME")" "$path"
done

say
say "== update finished OK, $(date '+%Y-%m-%d %H:%M:%S') =="
