import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QLineEdit, QMessageBox, QScrollBar, QSlider

from yt2mp3 import app as app_module
from yt2mp3 import system
from yt2mp3.metadata import clock, read_track
from yt2mp3.window import Window


@pytest.fixture
def window(app, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(tmp_path))
    window = Window(settings)
    yield window
    window.close()


def test_clock():
    assert [clock(s) for s in (0, 65, 3725)] == ["0:00", "1:05", "1:02:05"]


def test_damaged_files_are_listed(window, tmp_path):
    for name in ("b.mp3", "A.mp3", "012 - c.mp3", "video.mp4", "._hidden.mp3"):
        (tmp_path / name).write_bytes(b"junk")
    window.library.refresh()
    while window.library.pending:
        window.library.load_next()
    table = window.library.table
    assert [table.item(row, 0).text() for row in range(3)] == ["012 - c", "A", "b"]
    assert table.rowCount() == 3
    assert "013" in window.number.text()
    assert read_track(str(tmp_path / "video.mp4")).title == ""


def test_defaults(window):
    assert not window.video.isChecked()
    window.url.setText("https://www.youtube.com/playlist?list=x")
    assert window.playlist.isChecked() and window.number.isChecked()


def test_no_download_while_updating(window, monkeypatch):
    monkeypatch.setattr("threading.Thread.start", lambda self: None)
    window.check_for_updates()
    window.url.setText("https://youtu.be/x")
    window.start()
    assert not window.downloader.running
    window.show_updated(["Updated yt-dlp"])
    assert window.button.isEnabled() and "Updated yt-dlp" in window.log.toPlainText()


def test_missing_ffmpeg_names_the_download_page(app, monkeypatch):
    shown = []
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(
        QMessageBox, "exec", lambda box: shown.append(box.text() + box.informativeText())
    )
    assert app_module.require_ffmpeg() is False
    assert "ffmpeg and ffprobe" in shown[0] and system.FFMPEG_URL in shown[0]


def test_controls_that_leak_on_macos_are_not_native(window):
    controls = [
        control for kind in (QSlider, QLineEdit, QScrollBar)
        for control in window.findChildren(kind)
    ]
    assert len(controls) >= 8
    assert all(control.style().name() != "macos" for control in controls)


def test_installed_app_prefers_its_own_ffmpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", "elsewhere")
    monkeypatch.setattr(system, "FROZEN", True)
    monkeypatch.setattr(system.sys, "_MEIPASS", str(tmp_path), raising=False)
    system.prepare_environment()
    assert system.os.environ["PATH"].split(system.os.pathsep)[0] == str(tmp_path / "ffmpeg")
