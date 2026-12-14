"""Editing the picture that is on screen redraws it at once."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest

from picframe3 import slideshow as slideshow_module
from picframe3.slideshow import SlideshowController


class FakeSlide:
    def __init__(self, texture=None, fit="cover", duration=0.0):
        self.texture, self.fit, self.duration = texture, fit, duration

    @classmethod
    def with_random_pan(cls, texture, duration, zoom):
        return cls(texture, "pan", duration)


class FakeTexture:
    @staticmethod
    def from_image(image, **kwargs):
        return SimpleNamespace(image=image)


def _record(file_id, video=False, tag="old"):
    rec = SimpleNamespace(id=file_id, is_video=video, path=f"/p/{file_id}.jpg", tag=tag)
    rec.as_meta = lambda: SimpleNamespace(id=file_id, tag=tag)
    return rec


@pytest.fixture
def rig(monkeypatch):
    monkeypatch.setattr(slideshow_module, "Slide", FakeSlide)
    monkeypatch.setattr(slideshow_module, "Texture", FakeTexture)
    calls = SimpleNamespace(shown=[], loaded=[], played=[], dirty=0, refreshed=[],
                            prefetched=[], shown_events=[])
    fresh = {1: _record(1, tag="new"), 2: _record(2, tag="new")}
    frame = SimpleNamespace(
        config=SimpleNamespace(slideshow=SimpleNamespace(
            kenburns=False, kenburns_zoom=1.1, transition="slide", transition_time=2.0)),
        library=SimpleNamespace(get=lambda i: fresh.get(i),
                                mark_played=lambda *a: calls.played.append(a)),
        playlist=SimpleNamespace(round=1, peek=lambda: [_record(9)]),
        renderer=SimpleNamespace(show=lambda slide, **kw: calls.shown.append((slide, kw))),
        mark_dirty=lambda: setattr(calls, "dirty", calls.dirty + 1),
        on_slide_refreshed=lambda g: calls.refreshed.append(g),
        on_slide_shown=lambda g: calls.shown_events.append(g),
    )

    async def load(metas):
        calls.loaded.append([m.tag for m in metas])
        return SimpleNamespace(image="img", fit="mat", is_video=False)

    frame.loader = SimpleNamespace(load=load, prefetch=lambda m: calls.prefetched.append(m))
    show = SlideshowController(frame)
    show.slide_duration = lambda group: 30.0
    show.current = [_record(1)]
    show.next_change_at = time.monotonic() + 12.0
    show.slide_started = time.monotonic() - 18.0
    return show, calls


def test_the_picture_on_screen_is_redrawn_from_the_fresh_row(rig):
    show, calls = rig
    started, due = show.slide_started, show.next_change_at
    assert asyncio.run(show.refresh_current(1)) is True
    assert calls.loaded == [["new"]]                     # the saved row, not the stale one
    slide, kw = calls.shown[0]
    assert kw["transition"] == "fade" and kw["duration"] <= 0.6
    assert 10 < slide.duration <= 12.5                   # what is left, not a new interval
    assert show.current[0].tag == "new" and show.current_fit == "mat"
    assert calls.dirty == 1 and len(calls.refreshed) == 1


def test_it_is_a_redraw_not_a_new_slide(rig):
    show, calls = rig
    started, due = show.slide_started, show.next_change_at
    asyncio.run(show.refresh_current(1))
    assert show.slide_started == started and show.next_change_at == due
    assert calls.played == [] and calls.shown_events == [] and calls.prefetched == []


def test_another_picture_is_left_alone(rig):
    show, calls = rig
    assert asyncio.run(show.refresh_current(7)) is False
    assert calls.loaded == [] and calls.shown == []


def test_a_video_is_not_redrawn(rig):
    show, calls = rig
    show.current = [_record(1, video=True)]
    show.frame.library.get = lambda i: _record(1, video=True)
    assert asyncio.run(show.refresh_current(1)) is False


def test_a_picture_that_will_not_decode_leaves_the_old_one_up(rig):
    show, calls = rig

    async def broken(metas):
        return None

    show.frame.loader.load = broken
    assert asyncio.run(show.refresh_current(1)) is False
    assert calls.shown == []


def test_one_of_a_pair_refreshes_the_pair(rig):
    show, calls = rig
    show.current = [_record(1), _record(2)]
    assert asyncio.run(show.refresh_current(2)) is True
    assert calls.loaded == [["new", "new"]]


def test_the_frame_routes_edits_to_the_redraw():
    import inspect

    from picframe3.app import PicFrame

    for name in ("set_focus_point", "edit_photo", "undo_edit"):
        assert "refresh_if_showing" in inspect.getsource(getattr(PicFrame, name)), name
