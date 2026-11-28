"""Hand-framing a photo: zoom and position from the Recentre box."""

from __future__ import annotations

from PIL import Image, ImageDraw

from picframe3.media import prepare as P
from picframe3.media.metadata import PhotoMeta


def _wide(tmp_path):
    im = Image.new("RGB", (4000, 1500), (200, 0, 0))
    ImageDraw.Draw(im).rectangle([0, 0, 199, 1499], fill=(0, 255, 0))   # left edge marker
    path = str(tmp_path / "wide.jpg")
    im.save(path, quality=95)
    return path


def _prep(path, **kw):
    meta = PhotoMeta(path=path, width=4000, height=1500, **kw)
    return P.prepare([meta], (960, 540), P.PrepareOptions(fit="cover"))


def test_default_is_the_ordinary_cover_crop(tmp_path):
    out = _prep(_wide(tmp_path))
    assert out.size == (960, 540)
    assert out.info["picframe3_fit"] == "cover"


def test_zooming_out_shows_the_whole_photo_with_a_backdrop(tmp_path):
    path = _wide(tmp_path)
    # whole width of the photo: 4000 / (cover window 2666) = 1.5
    out = _prep(path, focus_point=(0.5, 0.5), focus_zoom=1.5)
    assert out.info["picframe3_fit"] == "framed"
    # the green marker at the photo's left edge is now on screen...
    assert out.getpixel((2, 270))[1] > 200
    # ...and the top rows are backdrop, not picture red.
    r, g, b = out.getpixel((480, 2))
    assert not (r > 180 and g < 60)


def test_cover_crop_cuts_the_edge_that_zooming_out_keeps(tmp_path):
    out = _prep(_wide(tmp_path), focus_point=(0.5, 0.5))
    assert out.getpixel((2, 270))[1] < 100          # left marker cropped away


def test_zooming_in_magnifies(tmp_path):
    out = _prep(_wide(tmp_path), focus_point=(0.0, 0.5), focus_zoom=0.5)
    assert out.size == (960, 540)
    # flush left, half-size window: the 200px marker is now ~ 0.18 of the width
    assert out.getpixel((100, 270))[1] > 200
    assert out.getpixel((300, 270))[0] > 150


def test_zoom_without_a_point_is_ignored(tmp_path):
    assert _prep(_wide(tmp_path), focus_zoom=2.0).info["picframe3_fit"] == "cover"


def test_zoom_round_trips_through_the_library(library):
    rec = library.get(1)
    library.set_focus_point(rec.id, (0.3, 0.7), 1.4)
    got = library.get(rec.id)
    assert (got.focus_x, got.focus_y, got.focus_zoom) == (0.3, 0.7, 1.4)
    assert got.as_meta().focus_zoom == 1.4
    library.set_focus_point(rec.id, None)
    got = library.get(rec.id)
    assert (got.focus_x, got.focus_zoom) == (None, None)
