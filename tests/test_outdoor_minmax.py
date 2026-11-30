"""Today's outdoor high/low kept by the dht_mqtt companion."""

from __future__ import annotations

import datetime
import json
import sys
import types
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "packaging" / "companions" / "dht_mqtt.py"


def _load(tmp_path):
    for name in ("board", "adafruit_dht", "paho", "paho.mqtt", "paho.mqtt.client"):
        sys.modules.setdefault(name, types.ModuleType(name))
    text = SRC.read_text(encoding="utf-8")
    for a, b in (("__LAT__", "0.0"), ("__LON__", "0.0"), ("__SCREEN_W__", "1920"),
                 ("__SCREEN_H__", "1080"), ("__OWM_KEY__", "x")):
        text = text.replace(a, b)
    ns: dict = {"__name__": "dht_under_test", "__file__": str(SRC)}
    exec(compile(text[:text.index("sensor = adafruit_dht.DHT11")], str(SRC), "exec"), ns)
    ns["MINMAX_FILE"] = str(tmp_path / "mm.json")
    ns["daily_minmax"].update({"date": None, "min": None, "max": None})
    return ns


def test_tracks_high_and_low_and_formats(tmp_path):
    ns = _load(tmp_path)
    assert ns["minmax_line"]() is None
    note = ns["note_outside_temperature"]
    assert note(20.0)
    assert note(14.4)
    assert note(27.6)
    assert not note(21.0)               # inside the range: nothing changes
    assert not note(None)
    assert ns["minmax_line"]() == "Max 28°C|Min 14°C"
    saved = json.loads((tmp_path / "mm.json").read_text())
    assert (saved["min"], saved["max"]) == (14.4, 27.6)


def test_a_new_day_starts_over(tmp_path):
    ns = _load(tmp_path)
    ns["daily_minmax"].update({"date": "2000-01-01", "min": 1.0, "max": 40.0})
    assert ns["minmax_line"]() is None   # yesterday's numbers are not shown
    ns["note_outside_temperature"](18.0)
    assert ns["daily_minmax"]["date"] == datetime.date.today().isoformat()
    assert (ns["daily_minmax"]["min"], ns["daily_minmax"]["max"]) == (18.0, 18.0)


def test_overlapping_widgets_are_pushed_apart(tmp_path):
    from PIL import Image
    ns = _load(tmp_path)
    resolve, H = ns["_resolve_overlaps"], ns["SCREEN_H"]
    clock = [Image.new("RGBA", (300, 100)), [1500, H - 140]]    # bottom half
    weather = [Image.new("RGBA", (400, 90)), [1400, H - 130]]   # bottom half, drawn last
    status = [Image.new("RGBA", (300, 120)), [20, 20]]          # top half, elsewhere
    resolve([clock, weather, status], 12)
    assert weather[1] == [1400, H - 130]                # nearest the edge: stays put
    assert clock[1][1] + 100 + 12 <= weather[1][1]      # the one above rides higher
    assert status[1] == [20, 20]                        # no clash, untouched


def test_widgets_that_do_not_share_width_are_left_alone(tmp_path):
    from PIL import Image
    ns = _load(tmp_path)
    left = [Image.new("RGBA", (200, 100)), [20, ns["SCREEN_H"] - 130]]
    right = [Image.new("RGBA", (200, 100)), [1600, ns["SCREEN_H"] - 130]]
    ns["_resolve_overlaps"]([left, right], 12)
    assert left[1][1] == right[1][1] == ns["SCREEN_H"] - 130


def test_fraction_block_is_exactly_as_tall_as_asked(tmp_path):
    ns = _load(tmp_path)
    for height in (18, 29, 40, 64):
        img = ns["_fraction_image"](ns["FONT_PATH"], 48, height, "Max 28°C", "Min 14°C",
                                    (255, 255, 255, 220))
        assert img.height == height
        assert img.getbbox() is not None
