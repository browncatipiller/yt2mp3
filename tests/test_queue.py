import sys
import time

import pytest
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from yt2mp3 import system
from yt2mp3.window import Window

# Stands in for yt-dlp: saves a file named after the link once a file "go" exists.
FAKE = r"""
import os, pathlib, signal, sys, time
signal.signal(signal.SIGINT, signal.default_int_handler)
args, name = sys.argv[1:], sys.argv[-1].rsplit("/", 1)[1]
folder = pathlib.Path(args[args.index("--paths") + 1])
print(f"video\tTitle {name}", flush=True)
while not (folder / "go").exists():
    time.sleep(0.02)
if name == "broken":
    sys.exit("ERROR: broken")
if "--autonumber-start" in args:
    name = f"{int(args[args.index('--autonumber-start') + 1]):03} - {name}"
(folder / f"{name}.mp3").write_bytes(b"x")
print(f"saved\t{folder / name}.mp3", flush=True)
"""


def wait_for(condition) -> bool:
    end = time.monotonic() + 15
    while not condition() and time.monotonic() < end:
        QTest.qWait(10)
    return bool(condition())


def click(button):
    assert button.isVisible() and button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


@pytest.fixture
def window(app, tmp_path, tmp_path_factory, monkeypatch):
    monkeypatch.setattr(system, "worker_command", lambda: [sys.executable, "-c", FAKE])
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    file = tmp_path_factory.mktemp("settings") / "settings.ini"
    settings = QSettings(str(file), QSettings.Format.IniFormat)
    settings.setValue("folder", str(tmp_path))
    settings.setValue("number", True)
    window = Window(settings)
    window.show()
    yield window
    window.close()


def add(window, *names):
    for name in names:
        window.url.setFocus()
        QTest.keyClicks(window.url, f"https://youtu.be/{name}")
        QTest.keyClick(window.url, Qt.Key.Key_Return)
        assert window.url.text() == ""


def idle(window) -> bool:
    return not (window.job or window.queue or window.downloader.running)


def songs(folder):
    return sorted(path.name for path in folder.glob("*.mp3"))


def test_queue(window, tmp_path):
    assert not window.cancel_button.isVisible() and not window.queue_button.isVisible()
    add(window, "a", "broken", "b", "b", "a")
    assert window.queue_button.text() == "Queue: 2"  # links are only added once
    assert "already in the queue" in window.log.toPlainText()
    assert wait_for(lambda: window.status.text() == "Title a")
    (tmp_path / "go").touch()
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path) == ["001 - a.mp3", "002 - b.mp3"]  # a failure leaves no gap
    assert window.status.text() == "Finished with errors, 2 saved"
    assert not window.cancel_button.isVisible()
    add(window, "c")
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path)[-1] == "003 - c.mp3" and window.status.text() == "Done, 1 saved"


def test_each_download_keeps_its_settings(window, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    add(window, "a", "b")
    window.folder.setText(str(other))
    window.library.show_folder(str(other))
    assert not window.library.locked  # only the folder being downloaded to is
    window.number.setChecked(False)
    add(window, "a")
    (other / "go").touch()
    (tmp_path / "go").touch()
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path) == ["001 - a.mp3", "002 - b.mp3"] and songs(other) == ["a.mp3"]


def test_cancel_continues_with_the_next(window, tmp_path):
    add(window, "a", "b")
    assert wait_for(lambda: window.status.text() == "Title a")
    click(window.cancel_button)
    assert wait_for(lambda: window.status.text() == "Title b")
    assert window.cancel_button.isEnabled()
    (tmp_path / "go").touch()
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path) == ["001 - b.mp3"] and window.status.text() == "Done, 1 saved"


def test_queue_menu(window, tmp_path):
    def pick(text):
        def choose():
            menu = QApplication.activePopupWidget()
            action = next(a for a in menu.actions() if text in a.text())
            QTest.mouseClick(
                menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center()
            )
        QTimer.singleShot(100, choose)
        click(window.queue_button)

    add(window, "a", "b", "c")
    pick("/b")
    assert [job.url[-1] for job in window.queue] == ["c"]
    pick("everything")
    assert wait_for(lambda: idle(window))
    assert window.status.text() == "Cancelled, 0 saved" and songs(tmp_path) == []


def test_link_added_just_as_a_download_ends(window, tmp_path):
    (tmp_path / "go").touch()
    window.downloader.finished.connect(
        lambda _: window.count == 1 and add(window, "b"), Qt.ConnectionType.SingleShotConnection
    )
    add(window, "a")
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path) == ["001 - a.mp3", "002 - b.mp3"]
    assert window.status.text() == "Done, 2 saved"


def test_numbers_stop_at_999(window, tmp_path):
    (tmp_path / "998 - x.mp3").touch()
    (tmp_path / "go").touch()
    add(window, "a", "b")
    assert wait_for(lambda: idle(window))
    assert songs(tmp_path) == ["998 - x.mp3", "999 - a.mp3"]
    assert "999" in window.log.toPlainText()


def test_worker_that_does_not_start(window, monkeypatch):
    monkeypatch.setattr(system, "worker_command", lambda: ["/does/not/exist"])
    add(window, "a", "b")
    assert wait_for(lambda: idle(window))
    assert window.status.text() == "Finished with errors, 0 saved"


def test_closing_stops_the_queue(window, tmp_path):
    add(window, "a", "b")
    assert wait_for(lambda: window.status.text() == "Title a")
    window.close()
    (tmp_path / "go").touch()
    QTest.qWait(300)
    assert idle(window) and songs(tmp_path) == []
