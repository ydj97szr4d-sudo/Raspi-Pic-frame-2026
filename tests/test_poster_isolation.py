"""A video that crashes GStreamer must cost one placeholder, not the frame."""

from __future__ import annotations

import subprocess
import sys

import pytest

from picframe3.media import video


def _fake_run(returncode, write=None):
    def run(cmd, **kwargs):
        if write is not None:
            with open(cmd[-1], "wb") as handle:
                handle.write(write)
        return subprocess.CompletedProcess(cmd, returncode, b"", b"")
    return run


def test_a_helper_killed_by_a_segfault_gives_no_poster_instead_of_dying(monkeypatch, caplog):
    monkeypatch.setattr(subprocess, "run", _fake_run(-11))
    with caplog.at_level("ERROR"):
        assert video.poster_frame_isolated("/v/a.mp4", (64, 36)) is None
    assert "signal 11" in caplog.text


def test_a_clean_helper_hands_back_the_frame(monkeypatch):
    pytest.importorskip("PIL")
    pixels = bytes([10, 20, 30]) * (4 * 2)
    monkeypatch.setattr(subprocess, "run", _fake_run(0, b"4 2\n" + pixels))
    image = video.poster_frame_isolated("/v/a.mp4", (4, 2))
    assert image.size == (4, 2) and image.getpixel((0, 0)) == (10, 20, 30)


def test_a_truncated_answer_is_refused(monkeypatch):
    monkeypatch.setattr(subprocess, "run", _fake_run(0, b"4 2\n" + b"\x00" * 5))
    assert video.poster_frame_isolated("/v/a.mp4", (4, 2)) is None


def test_the_helper_that_runs_is_this_module():
    seen = []

    def run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 3, b"", b"")

    orig = subprocess.run
    subprocess.run = run
    try:
        video.poster_frame_isolated("/v/a.mp4", (64, 36))
    finally:
        subprocess.run = orig
    assert seen[0][:3] == [sys.executable, "-m", "picframe3.media.video"]
    assert "--poster" in seen[0]


def test_the_helper_really_exits_nonzero_for_a_missing_file(tmp_path):
    """End to end through a real child: no GStreamer here, so it just says no."""
    result = subprocess.run(
        [sys.executable, "-m", "picframe3.media.video", "--poster",
         str(tmp_path / "nope.mp4"), "64", "36", "0.1", "2", str(tmp_path / "o.rgb")],
        capture_output=True, timeout=60,
    )
    assert result.returncode != 0
    assert not (tmp_path / "o.rgb").exists()


def test_the_loader_uses_the_isolated_grab():
    import inspect

    from picframe3.media import loader

    assert "poster_frame_isolated" in inspect.getsource(loader.SlideLoader._prepare_sync
                                                        if hasattr(loader, "SlideLoader")
                                                        else loader.Loader._prepare_sync)
