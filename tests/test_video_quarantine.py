"""A video that crashes the decoder is remembered and never played in-process."""
from picframe3.media import video
from picframe3.media.loader import SlideLoader
from picframe3.media.metadata import PhotoMeta


def test_crashing_poster_helper_quarantines_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "_QUARANTINE_FILE", str(tmp_path / "bad.txt"))
    monkeypatch.setattr(video, "_quarantined", None)

    class Result:
        returncode = -11

    monkeypatch.setattr("subprocess.run", lambda *a, **k: Result())
    assert video.poster_frame_isolated("/x/a.MOV", (64, 64)) is None
    assert video.is_quarantined("/x/a.MOV")
    assert (tmp_path / "bad.txt").read_text().strip() == "/x/a.MOV"
    # survives a restart
    monkeypatch.setattr(video, "_quarantined", None)
    assert video.is_quarantined("/x/a.MOV")


def test_loader_refuses_a_quarantined_video(tmp_path, monkeypatch):
    monkeypatch.setattr(video, "_QUARANTINE_FILE", str(tmp_path / "bad.txt"))
    monkeypatch.setattr(video, "_quarantined", {"/x/a.MOV"})
    loader = SlideLoader((64, 64), None)
    meta = PhotoMeta(path="/x/a.MOV", is_video=True)
    assert loader._prepare_sync([meta]) is None
