"""Which /dev/dri card the frame opens when it is not told."""

from __future__ import annotations

import glob

import pytest

pytest.importorskip("ctypes")
from picframe3.gfx import drm  # noqa: E402


def _cards(monkeypatch, states):
    monkeypatch.setattr(glob, "glob", lambda pattern: sorted(states))
    monkeypatch.setattr(drm.DrmDevice, "_card_state", staticmethod(lambda c: states[c]))


def test_a_connected_card_wins(monkeypatch):
    _cards(monkeypatch, {"/dev/dri/card0": (False, False), "/dev/dri/card1": (True, True)})
    assert drm.DrmDevice._autodetect() == "/dev/dri/card1"


def test_with_nothing_connected_the_card_that_can_drive_a_display_wins(monkeypatch):
    """The TV was off and had dropped HDMI: card0 is the Pi 4's 3D engine, which
    has no connectors, and choosing it crashed the frame on every start."""
    _cards(monkeypatch, {"/dev/dri/card0": (False, False), "/dev/dri/card1": (True, False)})
    assert drm.DrmDevice._autodetect() == "/dev/dri/card1"


def test_a_lone_card_is_used_whatever_its_state(monkeypatch):
    _cards(monkeypatch, {"/dev/dri/card0": (False, False)})
    assert drm.DrmDevice._autodetect() == "/dev/dri/card0"


def test_the_unit_never_gives_up_starting():
    from pathlib import Path

    unit = (Path(__file__).resolve().parents[1] / "packaging" / "picframe3.service") \
        .read_text(encoding="utf-8")
    assert "StartLimitIntervalSec=0" in unit


def test_a_crash_loop_backs_off_rather_than_retrying_every_ten_seconds():
    from pathlib import Path

    unit = (Path(__file__).resolve().parents[1] / "packaging" / "picframe3.service") \
        .read_text(encoding="utf-8")
    assert "RestartMaxDelaySec=300" in unit and "RestartSteps=" in unit
