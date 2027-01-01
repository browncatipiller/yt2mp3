import math
import os
import shutil
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from yt2mp3 import loudness, system, trim
from yt2mp3.loudness import Loudness
from yt2mp3.window import Window


def wait_for(condition) -> bool:
    end = time.monotonic() + 15
    while not condition() and time.monotonic() < end:
        QTest.qWait(10)
    return bool(condition())


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "songs"
    folder.mkdir()
    for name, volume in (("loud", 0), ("quiet", -12), ("silent", -200)):
        result = system.run_hidden([
            trim.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=1000:duration=4",
            "-af", f"volume={volume + 12}dB", "-b:a", "128k", str(folder / f"{name}.mp3"),
        ])
        assert result.returncode == 0, result.stderr
    (folder / "junk.mp3").write_bytes(b"junk")
    return folder


@pytest.fixture
def window(app, folder, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    settings.setValue("volume", 50)
    window = Window(settings)
    window.show()
    yield window
    window.close()


def busy(window) -> bool:
    return bool(window.library.loudness.path or window.library.loudness.waiting)


def test_gain():
    assert loudness.gain(-14) == 1
    assert loudness.gain(-20) == pytest.approx(2, rel=0.01)
    assert loudness.gain(-8) == pytest.approx(0.5, rel=0.01)


def test_even_volume(window, folder):
    player = window.library.player
    loud, quiet = str(folder / "loud.mp3"), str(folder / "quiet.mp3")
    before = {path: open(path, "rb").read() for path in (loud, quiet)}
    window.library.play(loud)
    assert player.output.volume() == pytest.approx(0.25)
    QTest.mouseClick(window.even, Qt.MouseButton.LeftButton, pos=window.even.rect().center() / 4)
    assert window.even.isChecked()
    assert wait_for(lambda: not busy(window))
    measured = window.library.loudness
    difference = measured.level(loud) - measured.level(quiet)
    assert difference == pytest.approx(12, abs=0.5)
    volumes = {}
    for path in (loud, quiet):
        window.library.play(path)
        volumes[path] = player.output.volume()
    assert 20 * math.log10(volumes[quiet] / volumes[loud]) == pytest.approx(difference, abs=0.1)
    player.volume.setValue(100)
    assert player.output.volume() <= 1
    player.volume.setValue(50)
    window.even.click()
    assert player.output.volume() == pytest.approx(0.25)
    assert before == {path: open(path, "rb").read() for path in (loud, quiet)}


def test_levels_are_remembered(app, folder, tmp_path):
    file = tmp_path / "cache" / "loudness.json"
    first = Loudness(file)
    paths = [str(path) for path in folder.iterdir()]
    first.measure(paths)
    assert wait_for(lambda: not first.path and not first.waiting)
    assert first.level(str(folder / "silent.mp3")) is None
    os.rename(folder / "loud.mp3", folder / "001 - loud.mp3")
    second = Loudness(file)
    level = second.level(str(folder / "001 - loud.mp3"))
    assert level is not None and level == first.level(str(folder / "001 - loud.mp3"))
    file.write_text("[1]")
    assert Loudness(file).levels == {}


def test_stopping_lets_go_of_the_file(app, folder, tmp_path):
    measuring = Loudness(tmp_path / "loudness.json")
    measuring.measure([str(folder / "loud.mp3"), str(folder / "quiet.mp3")])
    assert measuring.path
    measuring.stop()
    shutil.rmtree(folder)
    QTest.qWait(50)
    assert not measuring.path and not measuring.failed
