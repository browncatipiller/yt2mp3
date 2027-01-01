import hashlib
import io
import json
import subprocess
import zipfile

import pytest

from yt2mp3 import packages, system, updater


@pytest.fixture
def installed_app(tmp_path, monkeypatch):
    """Pretends to be the installed app, with an empty data folder."""
    monkeypatch.setattr(system, "FROZEN", True)
    monkeypatch.setattr(packages, "FROZEN", True)
    monkeypatch.setattr(packages, "data_dir", lambda: tmp_path)
    return tmp_path / "packages"


def fake_pypi(monkeypatch, version, works=True, damaged=False):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("module.py", "")
    data = buffer.getvalue()

    def fetch(url):
        if url.endswith(".whl"):
            return b"damaged" if damaged else data
        return json.dumps({
            "info": {"name": "x", "version": version, "requires_dist": ["yt-dlp-ejs==1.0"]},
            "urls": [{
                "filename": "x-py3-none-any.whl", "url": "x.whl",
                "digests": {"sha256": hashlib.sha256(data).hexdigest()},
            }],
        }).encode()

    output = json.dumps({"yt-dlp": version, "mutagen": version}) if works else "crash"
    monkeypatch.setattr(updater, "fetch", fetch)
    monkeypatch.setattr(
        system, "run_hidden",
        lambda *_, **__: subprocess.CompletedProcess([], 0, output, ""),
    )


def test_version_order():
    key = packages.version_key
    assert key("2026.12.12") > key("2026.9.30") and key("2026.09.30") == key("2026.9.30")


def test_newer_packages_are_installed(installed_app, monkeypatch):
    (installed_app / "yt-dlp-9000.1").mkdir(parents=True)
    fake_pypi(monkeypatch, "9999.1.1")
    assert len(updater.update()) == 2
    names = sorted(path.name for path in installed_app.iterdir())
    assert names == ["mutagen-9999.1.1", "yt-dlp-9999.1.1"]  # and the old one is gone
    assert packages.installed("yt-dlp") == "9999.1.1"
    assert updater.update() == []


def test_nothing_to_update(installed_app, monkeypatch):
    fake_pypi(monkeypatch, "0.0.1")
    assert updater.update() == []


@pytest.mark.parametrize("problem", [{"works": False}, {"damaged": True}])
def test_bad_updates_are_not_kept(installed_app, monkeypatch, problem):
    fake_pypi(monkeypatch, "9999.1.1", **problem)
    with pytest.raises(RuntimeError):
        updater.update()
    assert list(installed_app.iterdir()) == []


def test_system_python_is_left_alone(monkeypatch):
    monkeypatch.setattr(system, "FROZEN", False)
    monkeypatch.setattr(updater.sys, "prefix", updater.sys.base_prefix)
    assert "virtual environment" in updater.update()[0]
