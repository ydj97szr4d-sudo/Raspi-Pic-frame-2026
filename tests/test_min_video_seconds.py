"""`library.min_video_seconds`: leave short clips (Live Photos) out of the show."""

from __future__ import annotations

import pytest

from picframe3.library.db import Library
from picframe3.library.playlist import Playlist
from picframe3.media.metadata import PhotoMeta


def _add(lib, name, *, video=False, duration=None):
    meta = PhotoMeta(path=f"/pics/{name}", is_video=video, duration=duration,
                     width=100, height=100)
    return lib.upsert(meta, mtime=1.0, size=10)


@pytest.fixture
def lib(tmp_path):
    library = Library(str(tmp_path / "l.db3"))
    yield library
    library.close()


def _names(playlist):
    return sorted(playlist.library.get(i).path.rsplit("/", 1)[-1] for i in playlist._ids)


def test_short_videos_are_left_out_and_everything_else_stays(lib):
    for name, kw in (("a.jpg", {}), ("live.mov", dict(video=True, duration=2.1)),
                     ("clip.mp4", dict(video=True, duration=12.0)),
                     ("edge.mp4", dict(video=True, duration=5.0)),
                     ("unknown.mp4", dict(video=True, duration=None))):
        _add(lib, name, **kw)
    off = Playlist(lib, persist=False)
    assert _names(off) == ["a.jpg", "clip.mp4", "edge.mp4", "live.mov", "unknown.mp4"]
    on = Playlist(lib, persist=False, min_video_seconds=5)
    # Exactly the threshold stays; a video whose length is not known stays too.
    assert _names(on) == ["a.jpg", "clip.mp4", "edge.mp4", "unknown.mp4"]


def test_the_setting_is_in_the_config_and_the_settings_page():
    from pathlib import Path

    from picframe3 import uischema
    from picframe3.config import Config

    assert Config().library.min_video_seconds == 0.0
    assert "library.min_video_seconds" in uischema.NOTES
    assert "library.min_video_seconds" in uischema.LABELS
    source = Path(uischema.__file__).read_text(encoding="utf-8")
    # On the Library page, next to the switch that turns videos on and off.
    assert '"library.include_videos", "library.min_video_seconds"' in source
