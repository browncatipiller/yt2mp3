import os
import time

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TPE1, USLT
from PySide6.QtCore import QBuffer, QSettings, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest

from yt2mp3 import lyrics, system, trim
from yt2mp3.karaoke import SUNG, sung
from yt2mp3.loudness import key_of
from yt2mp3.lyrics import Line, Lyrics
from yt2mp3.window import Window

LRC = "[00:01.00]First line\n[00:03.00]Second line\n[00:05.00]\n[00:06.50]Third line\n[00:09.00]"
WORDS = """version: '1.0'
lines:
- text: No
  start_ms: 1000
  end_ms: 1500
  words:
  - text: No
    start_ms: 1000
- text: 'one, one: two'
  start_ms: 8000
  end_ms: 9000
  words:
  - text: 'one, '
    start_ms: 8000
  - text: 'one: '
    start_ms: 8300
  - text: two
    start_ms: 8600
"""


def record(**changes) -> dict:
    return {
        "artistName": "Band", "trackName": "Song", "albumName": "Album", "duration": 12.0,
        "hasWordSync": False, "syncedLyrics": LRC, "plainLyrics": "First line", "lyricsfile": "",
    } | changes


def wait_for(condition) -> bool:
    end = time.monotonic() + 15
    while not condition() and time.monotonic() < end:
        QTest.qWait(10)
    return bool(condition())


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "songs"
    folder.mkdir()
    for name in ("Song", "Other"):
        path = folder / f"{name}.mp3"
        result = system.run_hidden([
            trim.ffmpeg(), "-v", "error", "-f", "lavfi", "-i", "sine=440:duration=12",
            "-b:a", "128k", str(path),
        ])
        assert result.returncode == 0, result.stderr
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=[f"Band - {name} (Official Video)"]))
        tags.add(TPE1(encoding=3, text=["Band"]))
        picture = QImage(160, 90, QImage.Format.Format_RGB32)
        picture.fill(QColor("teal"))
        data = QBuffer()
        data.open(QBuffer.OpenModeFlag.WriteOnly)
        picture.save(data, "PNG")
        tags.add(APIC(encoding=3, mime="image/png", type=3, data=data.data().data()))
        tags.save(path, v2_version=3)
    return folder


@pytest.fixture
def site(monkeypatch):
    """Stands in for the web site; has the queries it got, and what it answers."""
    class Site:
        queries, answer = [], [record()]

        def fetch(self, **query):
            self.queries.append(query)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
    site = Site()
    site.queries = []
    monkeypatch.setattr(lyrics, "fetch", site.fetch)
    return site


@pytest.fixture
def window(app, folder, site, tmp_path):
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    settings.setValue("volume", 0)
    window = Window(settings)
    window.show()
    yield window
    window.close()


def press(button):
    assert button.isEnabled() and button.isVisible()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def tick(box):
    QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=box.rect().center() / 4)


def click_row(panel, row):
    panel.list.scrollToItem(panel.list.item(row))
    place = panel.list.visualItemRect(panel.list.item(row)).center()
    QTest.mouseClick(panel.list.viewport(), Qt.MouseButton.LeftButton, pos=place)


def play(window, folder, name="Song"):
    window.library.play(str(folder / f"{name}.mp3"))
    return window.library.lyrics


def opened(window, folder):
    """The panel with lyrics in it."""
    tick(window.lyrics)
    tick(window.library.lyrics.online)
    panel = play(window, folder)
    assert wait_for(lambda: panel.lyrics)
    return panel


@pytest.mark.parametrize("artist, title, expected", [
    ("Adele", "Adele - Rolling in the Deep (Official Music Video)", ("Adele", "Rolling in the Deep")),
    ("Metallica", "Metallica: One (Official Music Video)", ("Metallica", "One")),
    ("DJ Khaled", "DJ Khaled - I'm The One ft. Justin Bieber, Quavo", ("DJ Khaled", "I'm The One")),
    ("Fetty Wap, Monty", "679 (feat. Monty)", ("Fetty Wap", "679")),
    ("Coolio", "Coolio - Gangsta's Paradise (feat. L.V.) [Official Music Video]",
     ("Coolio", "Gangsta's Paradise")),
    ("Justin Bieber", "Despacito (Remix)", ("Justin Bieber", "Despacito (Remix)")),
    ("Wham!", "Wham! - Wake Me Up Before You Go-Go (Official Video)",
     ("Wham!", "Wake Me Up Before You Go-Go")),
    ("", "Queen - Innuendo", ("Queen", "Innuendo")),
    ("宇多田ヒカル", "First Love", ("宇多田ヒカル", "First Love")),
    ("Swift", "Swiftly", ("Swift", "Swiftly")),
])
def test_song_name(artist, title, expected):
    assert lyrics.song_name(artist, title) == expected


def test_reading_times():
    lines = lyrics.read_lrc("[ar:Band]\n[00:10.5][01:02:25]Twice\n[00:01]Once\n[02:00.00] ")
    assert [(line.start, line.text) for line in lines] == [
        (1, "Once"), (10.5, "Twice"), (62.25, "Twice")]
    lines = lyrics.read_words(WORDS)
    assert [(line.start, line.text) for line in lines] == [
        (1, "No"), (1.5, ""), (8, "one, one: two")]
    assert lines[2].words == [(8, 0), (8.3, 5), (8.6, 10)]
    broken = lyrics.read_record(record(hasWordSync=True, lyricsfile="lines: [{"))
    assert broken.lines[0].text == "First line"


def test_best_version_first(site):
    site.answer = [
        record(albumName="live", duration=30.0),
        record(albumName="untimed", syncedLyrics=None),
        record(albumName="too long", duration=12.5, syncedLyrics="[00:01.00]a\n[00:20.00]b"),
        record(albumName="lines", syncedLyrics="[00:01.10]a"),
        record(albumName="words", duration=13.0, hasWordSync=True, lyricsfile=WORDS),
        record(albumName="other singer", artistName="Somebody"),
        record(albumName="empty", syncedLyrics=None, plainLyrics=None),
        record(albumName="same as live", duration=30.0),
    ]
    found = [version.album for version in lyrics.search("Band", "Song", 12.2)]
    assert found == ["words", "lines", "live", "too long", "untimed"]
    assert site.queries == [{"track_name": "Song", "artist_name": "Band"}]


def test_nothing_is_sent_until_turned_on(window, folder, site):
    panel = play(window, folder)
    QTest.qWait(900)
    tick(window.lyrics)
    assert panel.isVisible() and "lrclib.net" in panel.note.text()
    QTest.qWait(900)
    assert not site.queries
    tick(panel.online)
    assert wait_for(lambda: panel.lyrics) and len(site.queries) == 1
    tick(window.lyrics)
    play(window, folder, "Other")
    QTest.qWait(900)
    assert len(site.queries) == 1  # the panel is closed


def test_follows_the_song(window, folder):
    panel = opened(window, folder)
    media = window.library.player.media
    media.pause()
    for milliseconds, row in ((0, -1), (1500, 0), (5500, 2), (7000, 3)):
        window.library.player.seek(milliseconds)
        assert wait_for(lambda: panel.list.currentRow() == row)
    assert panel.list.item(2).text() == "♪"
    click_row(panel, 1)
    assert wait_for(lambda: 3000 <= media.position() < 3300)
    assert panel.list.currentRow() == 1
    for _ in range(3):
        press(panel.later)
    assert panel.timing.text() == "+1.5 s" and panel.list.currentRow() == 0
    press(panel.earlier)
    assert panel.lyrics.offset == 1.0


def test_saved_in_the_file(window, folder, site):
    path = str(folder / "Song.mp3")
    os.utime(path, ns=(10**18, 10**18))
    sound = system.run_hidden([trim.ffmpeg(), "-v", "error", "-i", path, "-c", "copy", "-f", "md5", "-"]).stdout
    window.library.loudness.levels[key_of(path)] = -9.0
    panel = opened(window, folder)
    press(panel.later)
    assert lyrics.load(path) is None  # not while it is playing
    play(window, folder, "Other")
    saved = lyrics.load(path)
    assert saved.offset == 0.5 and [line.text for line in saved.lines][:2] == ["First line", "Second line"]
    assert os.stat(path).st_mtime_ns == 10**18
    assert window.library.loudness.level(path) == -9.0
    tags = ID3(path)
    assert tags.version == (2, 3, 0) and str(tags["TPE1"]) == "Band"
    assert tags.getall("USLT")[0].text.startswith("First line\nSecond line")
    assert sound == system.run_hidden(
        [trim.ffmpeg(), "-v", "error", "-i", path, "-c", "copy", "-f", "md5", "-"]).stdout
    asked = len(site.queries)
    play(window, folder)
    assert panel.lyrics == saved
    QTest.qWait(900)
    assert len(site.queries) <= asked + 1  # at most for the other song


def test_lyrics_follow_a_renamed_song(window, folder):
    opened(window, folder)
    old, new = str(folder / "Song.mp3"), str(folder / "001 - Song.mp3")
    window.library.rename({old: new})
    window.library.player.clear()
    assert lyrics.load(new).lines


def test_choosing_a_version(window, folder, site):
    site.answer = [record(), record(albumName="Second", duration=40.0, syncedLyrics="[00:02.00]Else")]
    panel = opened(window, folder)
    press(panel.versions_button)
    assert panel.list.count() == 3 and "Second, 0:40, line by line" in panel.list.item(1).text()
    press(panel.versions_button)
    assert panel.list.item(0).text() == "First line"
    press(panel.versions_button)
    click_row(panel, 1)
    assert panel.lyrics.lines == [Line(2, "Else")]
    press(panel.versions_button)
    click_row(panel, 2)
    assert "no lyrics" in panel.note.text()
    play(window, folder, "Other")
    play(window, folder)
    assert panel.lyrics == Lyrics() and "no lyrics" in panel.note.text()
    press(panel.versions_button)  # has to look them up again
    assert wait_for(lambda: panel.choosing) and panel.list.count() == 3


def test_problems_can_be_tried_again(window, folder, site):
    site.answer = lyrics.LyricsError("lrclib.net can't be reached.")
    tick(window.lyrics)
    tick(window.library.lyrics.online)
    panel = play(window, folder)
    assert wait_for(lambda: "reached" in panel.note.text())
    site.answer = []
    press(panel.retry)
    assert wait_for(lambda: "No lyrics found" in panel.note.text())
    play(window, folder, "Other")
    count = len(site.queries)
    play(window, folder)
    QTest.qWait(900)
    assert len(site.queries) == count and "No lyrics found" in panel.note.text()


def test_answer_for_an_earlier_song_is_ignored(window, folder):
    panel = opened(window, folder)
    old = (str(folder / "Song.mp3"), "Band", "Song", False)
    play(window, folder, "Other")
    panel.found.emit(old, [])
    assert not panel.missing


def test_cut():
    words = Lyrics([Line(1, "a", [(1, 0), (1.5, 1)]), Line(4, "b"), Line(6, "c"),
                    Line(12, "d", [(12, 0)])], offset=1)
    result = lyrics.cut(words, [(4, 6), (6.5, 9)])
    # b is cut out, c still goes on after its cut
    assert [(line.start, line.text) for line in result.lines] == [(2, "a"), (4.5, "c"), (8.5, "d")]
    assert result.offset == 0 and result.lines[2].words == [(8.5, 0)]


def test_trimming_moves_the_lyrics(folder, site):
    path = str(folder / "Song.mp3")
    lyrics.save(path, Lyrics(lyrics.read_lrc(LRC)))
    trim.save(path, [(4, 6)], 12, False)
    trim.save(path, [(0, 0.5)], 10, False)
    assert [line.start for line in lyrics.load(path).lines] == [0.5, 2.5, 4.0]
    assert trim.cuts_of(path) == [[(4, 6)], [(0, 0.5)]]
    trim.restore(path)
    assert [line.start for line in lyrics.load(path).lines] == [1, 3, 5, 6.5]
    assert trim.cuts_of(path) == []


def test_lyrics_found_after_trimming(window, folder):
    trim.save(str(folder / "Song.mp3"), [(4, 6)], 12, False)
    window.library.refresh()
    panel = opened(window, folder)
    assert [line.start for line in panel.lyrics.lines] == [1, 3, 4.5]


def test_trimming_a_video_down_to_the_song(folder, site):
    """The lyrics are for a song of 10 seconds, so they fit after trimming."""
    path = str(folder / "Song.mp3")
    words = Lyrics(lyrics.read_lrc(LRC), seconds=10)
    lyrics.save(path, words)
    trim.save(path, [(4, 6)], 12, False)
    assert lyrics.load(path) == words
    site.answer = [record(duration=12.0, albumName="video"), record(duration=10.0, albumName="album")]
    found = lyrics.search("Band", "Song", 10.0, trim.cuts_of(path))
    starts = {v.album: [line.start for line in v.lyrics.lines] for v in found}
    assert starts == {"album": [1, 3, 5, 6.5], "video": [1, 3, 4.5]}


def test_names_keep_their_space(window, folder):
    table = window.library.table
    assert not table.isColumnHidden(2) and not table.isColumnHidden(3)
    tick(window.lyrics)
    QTest.qWait(50)
    assert table.columnWidth(0) >= 200 and table.isColumnHidden(3)
    tick(window.lyrics)
    QTest.qWait(50)
    assert not table.isColumnHidden(2) and not table.isColumnHidden(3)


def test_other_programs_lyrics_stay(folder):
    path = folder / "Song.mp3"
    tags = ID3(path)
    tags.add(USLT(encoding=3, lang="eng", desc="", text="mine"))
    tags.save(path)
    lyrics.save(str(path), Lyrics(lyrics.read_lrc(LRC)))
    assert [frame.text for frame in ID3(path).getall("USLT")] == ["mine"]


def test_sung():
    line = Line(8, "one, one: two", [(8, 0), (8.4, 5), (8.6, 10)])
    assert [sung(line, 20, t) for t in (7, 8, 8.2, 8.4, 9.1, 30)] == pytest.approx(
        [0, 0, 2.5, 5, 11.5, 13])
    assert sung(line, 8.8, 8.7) == pytest.approx(11.5)  # the next line cuts it short
    assert sung(Line(3, "abc"), 5, 2.9) == 0 and sung(Line(3, "abc"), 5, 3) == 3


def painted(view) -> list[int]:
    """The columns that have the colour of sung words."""
    image = view.grab().toImage()
    return [
        x for x in range(0, image.width(), 2)
        if any(image.pixelColor(x, y).rgb() == SUNG.rgb() for y in range(0, image.height(), 2))
    ]


def test_karaoke(window, folder, site):
    words = (
        "lines:\n- text: aaaa bbbb\n  start_ms: 5000\n  end_ms: 9000\n  words:\n"
        "  - {text: 'aaaa ', start_ms: 5000}\n  - {text: bbbb, start_ms: 7000}\n"
        "- {text: cccc, start_ms: 9000, end_ms: 9500}\n"
    )
    site.answer = [record(hasWordSync=True, lyricsfile=words)]
    panel = opened(window, folder)
    player, view = window.library.player, window.library.karaoke
    player.media.pause()
    press(panel.karaoke)
    assert wait_for(lambda: view.isVisible() and not player.media.isPlaying())
    seen = []
    for milliseconds in (1000, 5000, 6000, 7000, 8500):
        player.seek(milliseconds)
        assert wait_for(lambda: abs(view.clock.now() * 1000 - milliseconds) < 60)
        seen.append(len(painted(view)))
    assert seen[0] == seen[1] == 0 < seen[2] < seen[3] < seen[4]
    player.seek(3500)  # the dots before the first line
    assert wait_for(lambda: painted(view))
    for key, change in ((Qt.Key.Key_Right, 5000), (Qt.Key.Key_Left, -5000)):
        before = player.media.position()
        QTest.keyClick(view, key)
        assert wait_for(lambda: abs(player.media.position() - before - change) < 60)
    QTest.keyClick(view, Qt.Key.Key_Down)
    assert panel.lyrics.offset == 0.5
    QTest.keyClick(view, Qt.Key.Key_Space)
    assert wait_for(player.media.isPlaying) and view.frames.isActive()
    site.answer = []
    play(window, folder, "Other")
    assert wait_for(lambda: "No lyrics found" in panel.note.text())
    assert not view.layouts and not painted(view)
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert not view.isVisible() and not view.frames.isActive() and view.awake.process is None
    assert not panel.karaoke.isEnabled()
