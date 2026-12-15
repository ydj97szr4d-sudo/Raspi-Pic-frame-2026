"""Every box has a corner setting, and 0 really is a sharp rectangle."""
from pathlib import Path

import pytest
from PIL import Image

from picframe3 import uischema
from picframe3.config import Config
from picframe3.gfx.overlays import _panel_wrap

KEYS = ["viewer.text_panel_corner_radius", "overlay.corner_radius", "calendar.corner_radius",
        "hindi_calendar.corner_radius", "clock.corner_radius", "status.corner_radius",
        "nowplaying.corner_radius"]


@pytest.mark.parametrize("key", KEYS)
def test_each_box_has_a_documented_setting_on_its_card(key):
    assert key in uischema.NOTES and key in uischema.LIMITS
    if not key.startswith("viewer."):          # the caption's labels are derived from the name
        assert key in uischema.LABELS
    assert any(key in job["fields"] for job in uischema.JOBS), key


def test_defaults_keep_todays_look_except_the_status_tile():
    config = Config()
    assert config.viewer.text_panel_corner_radius == -1
    assert config.overlay.corner_radius == config.calendar.corner_radius == -1
    assert config.clock.corner_radius == config.nowplaying.corner_radius == -1
    assert config.status.corner_radius == 0


def _corner_alpha(radius):
    content = Image.new("RGBA", (200, 60), (0, 0, 0, 0))
    panel = _panel_wrap(content, 10, (0, 0, 0), 1.0, radius=radius)
    return panel.getpixel((0, 0))[3]


def test_caption_panel_radius_zero_is_sharp_and_default_is_rounded():
    assert _corner_alpha(0) == 255        # a sharp corner is filled
    assert _corner_alpha(-1) == 0         # the automatic rounding cuts it away
    assert _corner_alpha(30) == 0


def test_uniform_style_panel_can_set_the_corner():
    js = (Path(__file__).resolve().parent.parent / "src/picframe3/web/app.js").read_text()
    assert 'id="uniform-corner-radius"' in js and "corner_radius: cornerRadius" in js
