"""Uses the real media controls of the system, so only GitHub runs these by default."""

import json
import os
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest

from yt2mp3 import mediakeys
from yt2mp3.library import Library

wanted = pytest.mark.skipif(
    not os.environ.get("TEST_MEDIA_KEYS"), reason="would take over this computer's media keys"
)
SONG = mediakeys.Playing(
    "Söng", "Artist", "Album", seconds=3000, position=12, playing=True,
    can_go_next=True, can_go_previous=False,
)


def wait_for(condition) -> bool:
    end = time.monotonic() + 15
    while not condition() and time.monotonic() < end:
        QTest.qWait(20)
    return bool(condition())


class Fake(mediakeys.MediaKeys):
    playing = None

    def update(self, playing):
        self.playing = playing


def test_library_answers_media_keys(app, tmp_path):
    for name in "abc":
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=20", "-metadata",
             f"title={name}", "-metadata", "artist=Someone", str(tmp_path / f"{name}.mp3")],
            check=True,
        )
    library, keys = Library(0), Fake()
    library.show_folder(str(tmp_path))
    library.use_media_keys(keys)
    assert keys.playing is None
    keys.toggle.emit()
    assert wait_for(lambda: keys.playing and keys.playing.playing and keys.playing.seconds > 19)
    assert (keys.playing.title, keys.playing.artist) == ("a", "Someone")
    assert keys.playing.can_go_next and not keys.playing.can_go_previous
    keys.next.emit()
    assert wait_for(lambda: keys.playing.title == "b" and keys.playing.seconds > 19)
    assert keys.playing.can_go_previous
    keys.seek.emit(10.0)
    assert wait_for(lambda: keys.playing.position >= 9.5)
    keys.pause.emit()
    assert wait_for(lambda: not keys.playing.playing)
    keys.pause.emit()
    assert not library.player.media.isPlaying()
    keys.play.emit()
    assert wait_for(lambda: keys.playing.playing)
    keys.previous.emit()
    assert keys.playing.title == "a"
    library.player.clear()
    assert keys.playing is None


@pytest.fixture
def keys(app):
    parent = QObject()
    keys = mediakeys.create(parent)
    assert keys
    yield keys
    keys.update(None)


def received(signal) -> list:
    calls = []
    signal.connect(lambda *values: calls.append(values))
    return calls


@wanted
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS")
def test_macos(keys):
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    QImage(20, 10, QImage.Format.Format_RGB32).save(buffer, "PNG")
    SONG.cover = buffer.data().data()
    keys.update(SONG)
    api = keys.api
    info = keys.center.nowPlayingInfo()
    assert info[api.MPMediaItemPropertyTitle] == "Söng"
    assert info[api.MPNowPlayingInfoPropertyElapsedPlaybackTime] == 12
    assert info[api.MPMediaItemPropertyArtwork].imageWithSize_((20, 10)) is not None
    assert keys.commands.nextTrackCommand().isEnabled()
    assert not keys.commands.previousTrackCommand().isEnabled()
    calls = received(keys.toggle)
    assert keys.handlers[2][1](None) == api.MPRemoteCommandHandlerStatusSuccess
    assert calls == [()]


@wanted
@pytest.mark.skipif(sys.platform != "linux", reason="Linux")
def test_linux(keys):
    def ask(*arguments) -> str:
        """Runs playerctl while this process answers it."""
        process = subprocess.Popen(
            ["playerctl", "-p", "yt2mp3", *arguments], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True,
        )
        assert wait_for(lambda: process.poll() is not None)
        return process.stdout.read().strip()

    keys.position = lambda: 12.0
    SONG.cover = b"picture"
    keys.update(SONG)
    assert ask("status") == "Playing"
    shown = ask("metadata", "--format", "{{title}}|{{artist}}|{{album}}|{{mpris:length}}")
    assert shown == "Söng|Artist|Album|3000000000"
    cover = ask("metadata", "mpris:artUrl").removeprefix("file://")
    assert open(cover, "rb").read() == b"picture"
    assert float(ask("position")) == pytest.approx(12, abs=1)  # it is playing
    calls = received(keys.next), received(keys.toggle), received(keys.seek)
    ask("next")
    ask("play-pause")
    ask("position", "60")
    assert calls[0] == calls[1] == [()]
    assert calls[2] == [(pytest.approx(60, abs=1),)]
    keys.update(None)
    assert ask("status") == "Stopped"


@wanted
@pytest.mark.skipif(sys.platform != "win32", reason="Windows")
def test_windows(keys):
    keys.update(SONG)
    music = keys.controls.display_updater.music_properties
    assert (music.title, music.artist, music.album_title) == ("Söng", "Artist", "Album")
    assert keys.controls.is_next_enabled and not keys.controls.is_previous_enabled
    # Another process presses the button, the way the keyboard does.
    script = """
import asyncio, json
from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
async def main():
    manager = await Manager.request_async()
    for attempt in range(50):  # Windows can take a moment to show it to others
        for session in manager.get_sessions():
            shown = await session.try_get_media_properties_async()
            if shown.title == "S\\u00f6ng":
                return print(json.dumps([shown.artist, await session.try_skip_next_async()]))
        await asyncio.sleep(0.1)
asyncio.run(main())
"""
    calls = received(keys.next)
    process = subprocess.Popen(
        [sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    )
    assert wait_for(lambda: process.poll() is not None)
    output = process.stdout.read()
    assert output and json.loads(output) == ["Artist", True], output
    assert wait_for(lambda: calls == [()])
