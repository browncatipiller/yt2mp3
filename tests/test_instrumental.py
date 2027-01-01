import json
import os
import random
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from mutagen.mp3 import MP3
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox

from test_lyrics import wait_for
from yt2mp3 import instrumental, library, lyrics, match, system, trim
from yt2mp3.instrumentalwindow import InstrumentalWindow
from yt2mp3.lyrics import Line, Lyrics
from yt2mp3.window import Window

SECONDS = 40
# Stands in for yt-dlp: a search, or a download of $TEST_VIDEOS/<id>.mp3.
FAKE = """
import json, os, shutil, sys
if sys.argv[1] == "--match":
    from yt2mp3 import match
    match.main(*sys.argv[2:])
elif "--batch-file" in sys.argv:
    open(os.environ["TEST_VIDEOS"] + "/query", "w").write(sys.stdin.read())
    for id, title, seconds in (
        ("own________", "Band - Song", 40), ("video______", "Band - Song (Lyrics)", 40),
        ("wrong______", "Other (Instrumental)", 44), ("missing____", "Song karaoke", 41),
        ("long_______", "Song instrumental 1 hour", 3600), ("right______", "Song Instrumental", 42),
    ):
        print(json.dumps({"id": id, "title": title, "channel": "Someone", "duration": seconds}))
else:
    video = sys.argv[-1][-11:]
    path = os.path.join(sys.argv[sys.argv.index("--paths") + 1], video + ".mp3")
    shutil.copy(os.environ["TEST_VIDEOS"] + f"/{video}.mp3", path)
    print(path)
"""


def music(seed: int, seconds: float = SECONDS, repeat: float = 0) -> np.ndarray:
    """Notes at random moments, or the same few again and again."""
    random, sound = np.random.default_rng(seed), np.zeros(int(seconds * 44100))
    length = repeat or seconds
    notes = [(random.uniform(0, length), random.uniform(100, 4000)) for _ in range(int(length * 6))]
    time = np.arange(8820) / 44100
    for start, pitch in notes:
        while start < seconds - 0.3:
            at = int(start * 44100)
            sound[at:at + 8820] += np.sin(2 * np.pi * pitch * time) * np.exp(-20 * time) * 0.2
            start += repeat or seconds
    return sound


def write(path, sound: np.ndarray, *options):
    subprocess.run(
        [trim.ffmpeg(), "-v", "error", "-y", "-f", "f32le", "-ar", "44100", "-ac", "1", "-i", "-",
         *options, "-b:a", "128k", str(path)],
        input=sound.astype("<f4").tobytes(), check=True,
    )


def compared(song, other) -> dict:
    return match.line_up(*(match.starts(match.read_sound(str(path))) for path in (song, other)))


@pytest.fixture(scope="module")
def sounds(tmp_path_factory):
    """A song with a voice, and what YouTube has: the same without, and another one."""
    folder = tmp_path_factory.mktemp("sounds")
    band, voice = music(1), music(2) * 0.7
    write(folder / "own________.mp3", band + voice)
    write(folder / "video______.mp3", band + voice)
    write(folder / "wrong______.mp3", music(3, 44))
    # Starts 1.5 seconds later, and is 0.2% faster.
    late = np.concatenate([np.zeros(66150), band])
    write(folder / "right______.mp3", late, "-af", "asetrate=44188,aresample=44100")
    return folder


@pytest.fixture
def folder(tmp_path, sounds):
    folder = tmp_path / "songs"
    folder.mkdir()
    for name in ("001 - Song.mp3", "002 - Other.mp3"):
        path = folder / name
        path.write_bytes((sounds / "own________.mp3").read_bytes())
        tags = ID3(path)
        tags.add(TIT2(encoding=3, text=["Song (Official Video)"]))
        tags.add(TPE1(encoding=3, text=["Band"]))
        tags.save(path)
    return folder


@pytest.fixture
def window(app, folder, sounds, tmp_path, monkeypatch):
    trash = tmp_path / "trash"
    trash.mkdir()

    def move_to_trash(path):
        place = trash / f"{len(list(trash.iterdir()))}-{os.path.basename(path)}"
        os.rename(path, place)
        return True, str(place)

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(library, "move_to_trash", move_to_trash)
    monkeypatch.setattr(system, "worker_command", lambda: [sys.executable, "-c", FAKE])
    monkeypatch.setenv("TEST_VIDEOS", str(sounds))
    monkeypatch.setenv("PYTHONUTF8", "1")
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    settings.setValue("volume", 0)
    window = Window(settings)
    window.show()
    yield window
    window.close()


def give(song, sounds, tmp_path):
    """Adds an instrumental without the window."""
    file = tmp_path / "new.mp3"
    file.write_bytes((sounds / "right______.mp3").read_bytes())
    instrumental.add(str(song), str(file))
    return instrumental.of(song)


def names(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def press(button):
    assert button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


# Comparing

def test_lines_up_and_is_made_to_fit(sounds, tmp_path):
    song, other = sounds / "own________.mp3", sounds / "right______.mp3"
    found = compared(song, other)
    assert found["fit"] >= 90 and found["alike"] < 0.88
    assert abs(found["shift"] - 1.5) < 0.03 and abs(found["speed"] - 1.002) < 0.0003
    result = tmp_path / "result.mp3"
    fit = instrumental.filters(found["shift"], found["speed"], 1, SECONDS)
    assert not system.run_hidden(
        [trim.ffmpeg(), *instrumental.arguments(str(other), str(result), fit)]).returncode
    assert abs(MP3(result).info.length - SECONDS) < 0.06
    again = compared(song, result)
    assert abs(again["shift"]) < 0.02 and again["speed"] == 1 and again["fit"] >= 90


def test_one_that_starts_earlier(sounds, tmp_path):
    other, result = tmp_path / "early.mp3", tmp_path / "result.mp3"
    write(other, music(1)[44100 * 2:])
    found = compared(sounds / "own________.mp3", other)
    assert abs(found["shift"] + 2) < 0.03
    fit = instrumental.filters(found["shift"], found["speed"], 1, SECONDS)
    system.run_hidden([trim.ffmpeg(), *instrumental.arguments(str(other), str(result), fit)])
    assert abs(compared(sounds / "own________.mp3", result)["shift"]) < 0.02


def test_other_songs_and_repeating_beats(sounds, tmp_path):
    assert compared(sounds / "own________.mp3", sounds / "wrong______.mp3")["fit"] < 50
    assert compared(sounds / "own________.mp3", sounds / "video______.mp3")["alike"] > 0.95
    write(tmp_path / "beat.mp3", music(4, repeat=4))
    found = compared(tmp_path / "beat.mp3", tmp_path / "beat.mp3")
    assert abs(found["shift"]) < 0.02
    assert {round(place) for place in found["others"]} >= {-8, -4, 4, 8}


def test_the_worker_reports_problems(tmp_path):
    (tmp_path / "bad.mp3").write_bytes(b"nothing")
    result = system.run_hidden(
        [*system.worker_command(), "--match", str(tmp_path / "bad.mp3"), "missing"])
    assert "too short" in json.loads(result.stdout)["error"]


# Files

def test_trimming_and_restoring(folder, sounds, tmp_path):
    song = folder / "001 - Song.mp3"
    first = give(song, sounds, tmp_path)
    assert first == folder / "Instrumentals/Song.mp3"
    for left in (30, 25):  # trimmed twice
        length = MP3(song).info.length
        cuts = [(5, 5 + length - left)]
        trim.save(str(song), cuts, length, False)
        instrumental.follow_trim(str(song), cuts, length, False)
        assert abs(MP3(instrumental.of(song)).info.length - left) < 2.2
        assert len(names(folder / "Instrumentals")) == 2 and first.is_file()
    before = instrumental.files_of(str(song))
    trim.restore(str(song))
    instrumental.follow_restore(before, str(song))
    assert instrumental.of(song) == first and names(folder / "Instrumentals") == ["Song.mp3"]


def test_an_instrumental_from_after_trimming(folder, sounds, tmp_path):
    song = folder / "001 - Song.mp3"
    trim.save(str(song), [(0, 5)], SECONDS, False)
    give(song, sounds, tmp_path)
    before = instrumental.files_of(str(song))
    trim.restore(str(song))
    instrumental.follow_restore(before, str(song))
    assert instrumental.of(song) is None and not (folder / "Instrumentals").exists()


def test_replacing_deleting_and_undo(window, folder, sounds, tmp_path):
    song = folder / "001 - Song.mp3"
    give(song, sounds, tmp_path)
    assert give(song, sounds, tmp_path).name == "Song (2).mp3"
    before = names(folder)
    assert before == ["001 - Song.mp3", "002 - Other.mp3", str(instrumental.of(song).relative_to(folder))]
    window.library.delete(str(song))
    assert names(folder) == ["001 - Other.mp3"] and not (folder / "Instrumentals").exists()
    window.library.undo()
    assert names(folder) == before and instrumental.of(song)
    window.library.rename({str(song): str(folder / "009 - Song.mp3")})
    song = folder / "009 - Song.mp3"
    assert instrumental.of(song)
    window.library.refresh()
    window.library.remove_instrumental(str(song))
    assert instrumental.of(song) is None and not (folder / "Instrumentals").exists()


# Playing

def test_switching_goes_on_at_the_same_place(window, folder, sounds, tmp_path):
    song = str(folder / "001 - Song.mp3")
    file = give(song, sounds, tmp_path)
    lyrics.save(song, Lyrics([Line(0, "a"), Line(10, "b"), Line(30, "c")]))
    player, panel, view = window.library.player, window.library.lyrics, window.library.karaoke
    window.lyrics.click()
    window.library.play(song)
    assert wait_for(lambda: player.media.position() > 200)
    player.seek(12_000)
    assert wait_for(lambda: panel.list.currentRow() == 1)
    moments, rows = [], set()
    player.moved.connect(moments.append)
    panel.list.currentRowChanged.connect(rows.add)

    def source():
        return player.media.source().toLocalFile()

    assert os.path.samefile(source(), song)
    press(panel.karaoke)
    assert wait_for(lambda: view.isVisible() and not player.resume and player.media.isPlaying())
    assert os.path.samefile(source(), file)
    QTest.qWait(300)
    QTest.keyClick(view, Qt.Key.Key_V)
    assert wait_for(lambda: not player.resume and player.media.isPlaying())
    assert os.path.samefile(source(), song)
    assert window.settings.value("karaoke-voice", type=bool) is True
    QTest.keyClick(view, Qt.Key.Key_Space)
    QTest.qWait(100)
    QTest.keyClick(view, Qt.Key.Key_V)
    assert player.place() >= 12_000 and wait_for(lambda: not player.resume)
    QTest.qWait(200)
    assert not player.media.isPlaying() and player.play_pause.text() == "Play"
    assert min(moments) >= 12_000 and max(moments) < 16_000 and not rows
    QTest.keyClick(view, Qt.Key.Key_Escape)
    assert wait_for(lambda: not player.resume) and os.path.samefile(source(), song)
    assert player.position.maximum() > 39_000
    window.library.play(str(folder / "002 - Other.mp3"))
    assert not player.instrumental


# The window

def test_finding_one(window, folder, sounds):
    song = str(folder / "001 - Song.mp3")
    dialog = InstrumentalWindow(song, 0, window)
    dialog.own = {"own________"}
    dialog.show()
    assert wait_for(lambda: len(dialog.candidates) == 4 and not dialog.running)
    assert (sounds / "query").read_text().strip() == "ytsearch20:Band Song instrumental"
    states = {each.result.id.strip("_"): each.state for each in dialog.candidates}
    assert "poor" in states["wrong"] and "good" in states["right"]
    assert "downloaded" in states["missing"] and "may have the voice" in states["video"]
    assert dialog.chosen().result.id == "right______" and not dialog.more.isEnabled()
    assert abs(dialog.later.value() + 1.5) < 0.03
    press(dialog.listen)
    assert wait_for(lambda: dialog.preview.media.position() > 500)
    dialog.together.click()  # goes on at the same place
    assert wait_for(lambda: "True" in dialog.preview.video and dialog.preview.media.isPlaying())
    assert dialog.preview.place() > 400
    dialog.later.setValue(-1.6)
    assert wait_for(lambda: "-1.60" in dialog.preview.video)
    press(dialog.listen)
    assert not dialog.preview.video
    dialog.later.setValue(-1.5)
    press(dialog.use)
    assert wait_for(lambda: dialog.result() == QDialog.DialogCode.Accepted)
    assert abs(compared(song, dialog.result_file)["shift"]) < 0.02
    dialog.clean_up()
    assert system.WINDOWS or not os.path.exists(dialog.folder.name)  # it may still be open


@pytest.mark.parametrize("playing", [True, False])
def test_changing_files_does_not_stop_the_song(
    window, folder, sounds, tmp_path, monkeypatch, playing
):
    windows = SimpleNamespace(**{**vars(system), "WINDOWS": True})
    monkeypatch.setattr(library, "system", windows)  # there it has to close the file
    main, player = window.library, window.library.player
    rename, sources, moments = library.numbering.apply_renames, [], []

    def watch(renames):
        sources.append(player.media.source().toLocalFile())
        rename(renames)

    def goes_on(name):
        assert player.path == str(folder / name) and player.is_playing() == playing
        assert wait_for(lambda: not player.resume)
        assert os.path.samefile(player.media.source().toLocalFile(), folder / name)
        place = player.media.position()
        assert 12_000 <= place < 20_000
        if playing:
            assert wait_for(lambda: player.media.position() > place + 100)
        assert player.media.isPlaying() == playing
        assert player.play_pause.text() == ("Pause" if playing else "Play")

    def edit(dialog):
        dialog.title.setText("New")
        dialog.save()
        return dialog.result()

    monkeypatch.setattr(library.Details, "exec", edit)
    monkeypatch.setattr(QMessageBox, "warning", lambda *details: pytest.fail(details[-1]))
    monkeypatch.setattr(library.numbering, "apply_renames", watch)
    main.play(str(folder / "002 - Other.mp3"))
    assert wait_for(lambda: player.media.position() > 100)
    player.seek(12_000)
    assert wait_for(lambda: player.media.position() >= 12_000)
    if not playing:
        press(player.play_pause)
    player.moved.connect(moments.append)
    main.move_row(1, 0)
    goes_on("001 - Other.mp3")
    main.undo()
    goes_on("002 - Other.mp3")
    main.move_row(1, 0)
    main.undo()  # before the song is loaded again
    goes_on("002 - Other.mp3")
    for _ in range(10):
        main.move_row(1, 0)
        QTest.qWait(random.randrange(30))  # while it is loading
        main.undo()
    goes_on("002 - Other.mp3")
    main.delete(str(folder / "001 - Song.mp3"))
    goes_on("001 - Other.mp3")
    main.undo()
    goes_on("002 - Other.mp3")
    song = str(folder / "002 - Other.mp3")
    main.edit(song)
    goes_on("002 - Other.mp3")
    assert str(ID3(song)["TIT2"]) == player.title.text() == "New"
    main.undo()
    goes_on("002 - Other.mp3")
    assert player.title.text() != "New" and "Could not" not in window.log.toPlainText()
    with main.closed([song]):
        give(song, sounds, tmp_path)
    goes_on("002 - Other.mp3")
    main.remove_instrumental(str(folder / "002 - Other.mp3"))
    goes_on("002 - Other.mp3")
    assert sources == [""] * 26 and min(moments) >= 12_000


def test_the_menu_adds_it(window, folder, monkeypatch):
    song = str(folder / "001 - Song.mp3")
    level = window.library.loudness

    def choose(dialog):
        dialog.show()
        assert wait_for(lambda: dialog.chosen() and not dialog.running)
        press(dialog.use)
        assert wait_for(lambda: dialog.result_file)
        return dialog.result()

    monkeypatch.setattr(InstrumentalWindow, "exec", choose)
    window.library.play(song)
    level.levels[library.loudness.key_of(song)] = -9.0
    menu = {action.text(): action for action in window.library.menu_for(song).actions()}
    assert not menu["Remove instrumental"].isEnabled()
    menu["Find instrumental…"].data()()
    assert instrumental.of(song) and level.level(song) == -9.0
    assert "Added an instrumental" in window.log.toPlainText()
    assert window.library.player.instrumental == str(instrumental.of(song))


def test_closing_the_window_stops_everything(window, folder):
    dialog = InstrumentalWindow(str(folder / "001 - Song.mp3"), 0, window)
    dialog.show()
    assert wait_for(lambda: dialog.running)
    dialog.reject()
    assert not dialog.running
    dialog.clean_up()
