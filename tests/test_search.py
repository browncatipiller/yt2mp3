import os
import sys
import time

import pytest
from mutagen.id3 import COMM, ID3, TXXX
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from yt2mp3 import search, system, trim
from yt2mp3.metadata import video_ids
from yt2mp3.search import SearchWindow, is_link, parse, short
from yt2mp3.window import Window

# Answers like yt-dlp: page 1 has 20 results, page 2 repeats one and adds two.
FAKE = r"""
import json, os, shutil, sys, time
if "--format" in sys.argv:  # to listen to
    video = sys.argv[-1][-11:]
    if video.endswith("5"):
        sys.exit("WARNING: x\nERROR: not available")
    if video.endswith("6"):
        time.sleep(60)
    if not video.endswith("7"):  # too long
        path = os.path.join(sys.argv[sys.argv.index("--paths") + 1], video + ".mp3")
        shutil.copy(os.environ["TEST_SONG"], path)
        print(path)
    sys.exit()
query = sys.stdin.buffer.read().decode().strip()
items = sys.argv[sys.argv.index("--playlist-items") + 1]
text = query.split(":", 1)[1]
if text == "slow":
    time.sleep(60)
if text == "broken":
    print("Reading URLs\nERROR: no internet", file=sys.stderr)
    sys.exit(1)
numbers = {"1-20": range(20), "21-40": [19, 20, 21]}.get(items, [])
for n in numbers if text != "nothing" else []:
    print(json.dumps({"id": f"{text[:3]:_<3}{n:08}", "title": f"<b>{text}</b> {n} \u00e9",
                      "channel": "Someone", "duration": 65.0, "view_count": 1234567}))
print(json.dumps({"id": "live", "title": "x", "live_status": "is_live"}))
print("not json")
"""


def wait_for(condition) -> bool:
    end = time.monotonic() + 15
    while not condition() and time.monotonic() < end:
        QTest.qWait(10)
    return bool(condition())


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(system, "worker_command", lambda: [sys.executable, "-c", FAKE])
    monkeypatch.setattr(SearchWindow, "load_picture", lambda *_: None)
    monkeypatch.setenv("PYTHONUTF8", "1")


@pytest.fixture
def results(app, tmp_path):
    window = SearchWindow("song", str(tmp_path))
    window.show()
    assert wait_for(lambda: window.search.process is None)
    yield window
    window.reject()


def click_row(window, row):
    table = window.table
    table.scrollToItem(table.item(row, 0))
    y = table.rowViewportPosition(row) + 20
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(300, y))


@pytest.mark.parametrize("text, link", [
    ("https://www.youtube.com/watch?v=x", True), ("youtu.be/x", True),
    ("music.youtube.com/watch?v=x", True), ("vimeo.com/1", True),
    ("AC/DC", False), ("AC/DC thunderstruck", False), ("st. elmo's fire/man", False),
    ("artist: song", False), ("mr. big", False),
])
def test_is_link(text, link):
    assert is_link(text) == link


def test_short_numbers():
    assert [short(n) for n in (0, 999, 1500, 1234567, 45_000_000, 1_850_599_501)] == [
        "", "999", "1.5K", "1.2M", "45M", "1.9B",
    ]


def test_missing_details():
    result = parse('{"id": "a", "title": null, "channel": null, "duration": null}')
    assert (result.title, result.channel, result.seconds, result.views) == ("a", "", 0, 0)


def test_results(results):
    table = results.table
    assert table.rowCount() == 20
    assert [table.item(0, n).text() for n in range(4)] == [
        "<b>song</b> 0 é", "Someone", "1:05", "1.2M",
    ]
    assert "&lt;b&gt;" in table.item(0, 0).toolTip()
    QTest.mouseClick(results.more, Qt.MouseButton.LeftButton)
    assert wait_for(lambda: results.search.process is None)
    assert table.rowCount() == 22  # one was a repeat


def test_choose_from_several_searches(results):
    assert not results.download.isEnabled()
    click_row(results, 1)
    click_row(results, 3)
    click_row(results, 15)
    click_row(results, 1)  # not after all
    assert results.download.text() == "Download 2"
    results.text.selectAll()
    QTest.keyClicks(results.text, "other")
    QTest.keyClick(results.text, Qt.Key.Key_Return)
    assert wait_for(lambda: results.search.process is None)
    assert results.isVisible() and results.table.rowCount() == 22
    click_row(results, 2)
    QTest.mouseClick(results.download, Qt.MouseButton.LeftButton)
    assert results.result() == SearchWindow.DialogCode.Accepted
    start = "https://www.youtube.com/watch?v="
    assert [result.url for result in results.chosen()] == [f"{start}son00000003", f"{start}son00000015", f"{start}oth00000000"]


@pytest.mark.parametrize("text, message", [
    ("broken", "no internet"), ("nothing", "Nothing was found"),
])
def test_no_results(results, text, message):
    results.text.setText(text)
    results.new_search()
    assert wait_for(lambda: results.search.process is None)
    assert message in results.status.text() and "Reading" not in results.status.text()
    assert not results.more.isEnabled()


def test_search_text_arrives_unchanged(results):
    results.text.setText("Beyoncé 가나 が")
    results.new_search()
    assert wait_for(lambda: results.search.process is None)
    assert results.table.item(0, 0).text().startswith("<b>Beyoncé 가나 が</b>")


def test_a_new_search_replaces_a_running_one(results):
    results.text.setText("slow")
    results.new_search()
    results.text.setText("quick")
    results.new_search()
    assert wait_for(lambda: results.search.process is None)
    assert results.table.rowCount() == 20 and "quick" in results.table.item(0, 0).text()


def test_marks_songs_in_the_folder(app, tmp_path):
    for name, frame in (
        ("a.mp3", TXXX(encoding=3, desc="purl", text="https://www.youtube.com/watch?v=son00000002")),
        ("b.mp3", COMM(encoding=3, lang="eng", desc="", text="https://youtu.be/son00000004")),
    ):
        tags = ID3()
        tags.add(frame)
        tags.add(TXXX(encoding=3, desc="description", text="My other https://youtu.be/son00000009"))
        tags.save(tmp_path / name)
    (tmp_path / "junk.mp4").write_bytes(b"junk")
    assert video_ids(str(tmp_path)) == {"son00000002", "son00000004"}
    window = SearchWindow("song", str(tmp_path))
    assert wait_for(lambda: window.known and window.search.process is None)
    marked = [row for row in range(20) if window.table.item(row, 4).text()]
    assert marked == [2, 4]
    window.reject()


# Listening

@pytest.fixture
def song(tmp_path, monkeypatch):
    path = tmp_path / "sample.mp3"
    made = system.run_hidden([
        trim.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=440:duration=20", str(path),
    ])
    assert made.returncode == 0, made.stderr
    monkeypatch.setenv("TEST_SONG", str(path))
    return path


def click_listen(window, row):
    window.table.scrollToItem(window.table.item(row, 0))
    button = window.listen_button(row)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    return button


def test_listen(results, song):
    preview = results.preview
    button = click_listen(results, 0)
    assert button.text() == "Loading…" and preview.isVisible()
    assert wait_for(lambda: preview.media.position() > 0)
    assert button.text() == "Stop" and "0 é" in preview.title.text()
    assert not results.chosen()  # listening doesn't tick
    slider = preview.position
    QTest.mouseClick(slider, Qt.MouseButton.LeftButton, pos=slider.rect().center())
    assert wait_for(lambda: preview.media.position() > 8000)
    other = click_listen(results, 1)
    assert button.text() == "Listen" and other.text() == "Loading…"
    assert wait_for(lambda: other.text() == "Stop")
    click_listen(results, 1)
    assert other.text() == "Listen" and not preview.isVisible()
    click_listen(results, 0)
    assert button.text() == "Stop"  # it was kept
    folder = preview.folder.name
    results.reject()
    assert not preview.media.isPlaying()
    assert system.WINDOWS or not os.path.exists(folder)


@pytest.mark.parametrize("row, message", [(5, "not available"), (7, "too long")])
def test_listening_fails(results, song, row, message):
    button = click_listen(results, row)
    assert wait_for(lambda: button.text() == "Listen")
    assert message in results.status.text() and "WARNING" not in results.status.text()


def test_stop_while_loading(results, song):
    button = click_listen(results, 6)
    QTest.qWait(100)
    click_listen(results, 6)
    assert button.text() == "Listen" and results.preview.process is None


def test_listening_survives_a_new_search(results, song):
    click_listen(results, 0)
    results.text.setText("other")
    results.new_search()
    assert wait_for(lambda: results.search.process is None)
    assert results.results[0].id == "son00000000" and results.preview.video == "son00000000"


def test_from_the_main_window(app, tmp_path, song, monkeypatch):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(tmp_path))
    settings.setValue("number", True)
    window = Window(settings)
    window.playlist.setChecked(True)  # must not apply to songs that were searched for
    window.show()
    window.library.play(str(song))
    media = window.library.player.media
    assert wait_for(media.isPlaying)
    started = []
    monkeypatch.setattr(window.downloader, "start", lambda *a, **k: started.append((a, k)))
    marks = []

    def choose():
        results = QApplication.activeModalWidget()
        assert isinstance(results, search.SearchWindow)
        assert wait_for(lambda: results.search.process is None)
        marks.append([row for row in range(20) if results.table.item(row, 4).text()])
        button = click_listen(results, 0)
        assert not media.isPlaying()  # only one at a time
        assert wait_for(lambda: button.text() == "Stop")
        media.play()  # with a media key
        assert wait_for(lambda: button.text() == "Listen")
        click_listen(results, 0)
        click_row(results, 0)
        click_row(results, 1)
        QTimer.singleShot(0, results.download.click)

    def search_and_choose():
        window.url.setText("some song")
        assert window.button.text() == "Search"
        QTimer.singleShot(200, choose)
        QTest.mouseClick(window.button, Qt.MouseButton.LeftButton)

    window.url.setText("https://youtu.be/x")
    assert window.button.text() == "Download"
    search_and_choose()
    assert wait_for(media.isPlaying)  # the music continues
    (urls, folder), options = started[0]
    assert len(urls) == 1 and folder == str(tmp_path)
    assert options == {"playlist": False, "video": False, "number": 1}
    assert window.queue_button.text() == "Queue: 1"
    search_and_choose()  # during the download
    assert marks == [[], [0, 1]]
    assert len(started) == 1 and len(window.queue) == 1
    window.queue.clear()
    window.show_finished(True)
    assert wait_for(lambda: window.status.text() == "Done, 0 saved")
    window.close()
