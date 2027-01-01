import threading
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtTest import QTest

from yt2mp3 import system, trim
from yt2mp3.audio import create_output
from yt2mp3.player import PlayerBar


@pytest.mark.parametrize("create, safe", [
    (lambda: PlayerBar().output.parent(), True),
    (lambda: SimpleNamespace(output=create_output()), True),
    (lambda: SimpleNamespace(output=QAudioOutput()), False),  # shows that this test works
])
def test_threads_of_old_songs_stay_out_of_python(app, tmp_path, create, safe):
    """They could wait for Python's lock while the app waits for them."""
    for name in "ab":
        result = system.run_hidden([
            trim.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=1000:duration=4",
            str(tmp_path / f"{name}.mp3"),
        ])
        assert result.returncode == 0, result.stderr
    owner = create()
    output, threads = owner.output, []
    media = QMediaPlayer()
    media.setAudioOutput(output)
    output.setVolume(0)
    # Written like this, because setting the attribute makes PySide look again.
    output.__dict__["disconnectNotify"] = lambda _: threads.append(threading.current_thread())
    for name in "aba":
        media.setSource(QUrl.fromLocalFile(str(tmp_path / f"{name}.mp3")))
        media.play()
        QTest.qWait(200)
    media.setSource(QUrl())
    QTest.qWait(200)
    assert (threading.main_thread() not in threads) and (not threads) == safe
