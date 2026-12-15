"""Turning HTTPS back off clears the two certificate settings and keeps the files."""
from picframe3.config import Config
from picframe3 import tls


def test_disable_https_clears_the_settings_and_saves(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("http:\n  tls_cert: /x/cert.pem\n  tls_key: /x/key.pem\n")
    config = Config.load(str(path))
    assert tls.disable_https(config) is True
    reloaded = Config.load(str(path))
    assert reloaded.http.tls_cert == "" and reloaded.http.tls_key == ""
    assert tls.disable_https(reloaded) is False        # already off: nothing to do


def test_the_page_offers_the_button():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "src" / "picframe3"
    js = (root / "web" / "app.js").read_text()
    assert 'data-https="off"' in js and "/api/http/disable-https" in js
    assert "/api/http/disable-https" in (root / "control" / "http.py").read_text()
