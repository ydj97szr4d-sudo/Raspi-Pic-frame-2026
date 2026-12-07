"""motion_display picks the CEC device whose HDMI port has the TV."""

from __future__ import annotations

import sys
import types
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "packaging" / "companions" / "motion_display.py"


def _load():
    for name, attrs in (("paho", {}), ("paho.mqtt", {}), ("paho.mqtt.client", {}),
                        ("gpiozero", {"MotionSensor": object})):
        mod = sys.modules.setdefault(name, types.ModuleType(name))
        for k, v in attrs.items():
            setattr(mod, k, v)
    text = SRC.read_text(encoding="utf-8")
    for a, b in (("__PIR_PIN__", "17"), ("__CEC_DEVICE__", "/dev/cec0"), ("__PHYS_ADDR__", "1.0.0.0")):
        text = text.replace(a, b)
    ns: dict = {"__name__": "md_under_test"}
    exec(compile(text[:text.index("def load_settings")], str(SRC), "exec"), ns)
    return ns


def test_commands_follow_the_device():
    ns = _load()
    claim, active, wake = ns["cec_commands"]("/dev/cec1")
    assert claim[:3] == ["cec-ctl", "-d", "/dev/cec1"]
    assert "phys-addr=1.0.0.0" in active and wake[-1] == "--image-view-on"


def test_falls_back_to_last_device_when_nothing_connected():
    ns = _load()
    ns["_connected_cec_device"] = lambda: None
    assert ns["cec_device"]() == "/dev/cec0"
    ns["_connected_cec_device"] = lambda: "/dev/cec1"
    assert ns["cec_device"]() == "/dev/cec1"
    ns["_connected_cec_device"] = lambda: None
    assert ns["cec_device"]() == "/dev/cec1"   # remembers where the TV was
