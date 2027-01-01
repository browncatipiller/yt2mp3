import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Prefer the ffmpeg that the installers include, once it is built.
OWN_FFMPEG = Path(__file__).parents[1] / "build/ffmpeg"
os.environ["PATH"] = os.pathsep.join([str(OWN_FFMPEG), os.environ.get("PATH", "")])


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def own_data_folder(monkeypatch, tmp_path_factory):
    folder = tmp_path_factory.mktemp("data")
    monkeypatch.setattr("yt2mp3.system.data_dir", lambda: folder)


@pytest.fixture(autouse=True)
def no_hidden_errors(monkeypatch):
    """Python only prints errors from Qt signals; make the test fail instead."""
    errors = []
    monkeypatch.setattr("sys.excepthook", lambda *details: errors.append(details[1]))
    yield
    assert not errors
