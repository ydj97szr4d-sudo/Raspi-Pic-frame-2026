"""Pi health logger helpers in the dht_mqtt companion."""

from __future__ import annotations

import datetime
import os
import subprocess
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "packaging" / "companions" / "dht_mqtt.py"


def _load():
    text = SRC.read_text(encoding="utf-8")
    a = text.index("# ---- Pi health logger")
    b = text.index("STATE_TOPIC = _picframe_state_topic()")
    ns: dict = {"socket": __import__("socket"), "os": os, "subprocess": subprocess, "datetime": datetime}
    exec(compile(text[a:b], str(SRC), "exec"), ns)
    return ns


def test_decode_throttled():
    ns = _load()
    assert ns["decode_throttled"](0) == []
    assert ns["decode_throttled"](0x50005) == [
        "undervoltage now", "throttled now",
        "undervoltage since boot", "throttled since boot"]


def test_format_line_and_rotation(tmp_path):
    ns = _load()
    h = {"temp": 48.3, "throttled": 0x50000, "uptime": 120, "load": 0.456, "mem_mb": 1800}
    line = ns["format_health_line"](h, when="2026-12-02T08:00:00")
    assert "temp=48.3C" in line and "throttled=0x50000" in line
    assert "FLAGS: undervoltage since boot" in line
    p = str(tmp_path / "h.log")
    for _ in range(30):
        ns["append_health_line"](line, path=p, max_bytes=500)
    assert os.path.exists(p + ".1")
    assert os.path.getsize(p) < 1000


def test_read_health_without_vcgencmd():
    ns = _load()
    ns["_vcgencmd"] = lambda *a: ""
    h = ns["read_pi_health"]()
    assert h["temp"] is None and h["throttled"] is None
    assert "--" in ns["format_health_line"](h)


def test_statsd_lines_and_send():
    import socket
    ns = _load()
    h = {"temp": 48.3, "throttled": 0x10001, "uptime": 90, "load": 0.1, "mem_mb": 1500}
    lines = ns["statsd_lines"](h)
    assert "picframe.cpu_temp:48.3|g" in lines
    assert "picframe.undervoltage_now:1|g" in lines
    assert "picframe.undervoltage_since_boot:1|g" in lines
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2)
    ns["send_statsd"](h, addr=rx.getsockname())
    assert b"picframe.uptime_s:90|g" in rx.recv(4096)
    rx.close()
