import math
import subprocess
import time

import pytest
from mutagen.id3 import APIC, CHAP, ID3, TIT2, TPE1
from mutagen.mp3 import MP3
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from yt2mp3 import trim
from yt2mp3.editor import Editor
from yt2mp3.library import Library

RATE = 8000


def wait_for(condition) -> bool:
    end = time.monotonic() + 20
    while not condition() and time.monotonic() < end:
        QTest.qWait(10)
    return bool(condition())


def make_song(path, *encoding):
    """Three notes of 4 seconds: 400, 800 and 1200 Hz."""
    subprocess.run(
        [trim.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
         "aevalsrc='0.5*sin(2*PI*t*400*(1+floor(t/4)))':d=12:s=44100",
         *(encoding or ("-b:a", "320k")), str(path)],
        check=True,
    )
    tags = ID3(path)
    tags.add(TIT2(encoding=3, text="Título"))
    tags.add(TPE1(encoding=3, text="Artist"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=b"\xff\xfb\x90\x00" * 400))
    tags.save(path, v2_version=3)
    return str(path)


@pytest.fixture
def song(tmp_path):
    return make_song(tmp_path / "001 - song.mp3")


def decode(path) -> list[int]:
    data = subprocess.run(
        [trim.ffmpeg(), "-v", "error", "-xerror", "-i", str(path), "-map", "0:a", "-ac", "1",
         "-ar", str(RATE), "-f", "s16le", "-"], check=True, capture_output=True,
    ).stdout
    return memoryview(data).cast("h").tolist()


def pitch(samples, start, end) -> float:
    part = samples[int(start * RATE):int(end * RATE)]
    rises = sum(a < 0 <= b for a, b in zip(part, part[1:]))
    return rises / (end - start)


def test_kept_ranges():
    assert trim.kept_ranges([(4, 8)], 12) == [(0, 4), (8, math.inf)]
    assert trim.kept_ranges([(10, 12), (0, 2), (1, 3)], 12) == [(3, 10)]
    assert trim.kept_ranges([(0, 12)], 12) == []


@pytest.mark.parametrize("smooth", [False, True])
@pytest.mark.parametrize("encoding", [
    ("-b:a", "320k"), ("-q:a", "4"), ("-b:a", "128k", "-write_xing", "0"),
    ("-b:a", "64k", "-ar", "22050"),
])
def test_cut_out_the_middle(tmp_path, encoding, smooth):
    song = make_song(tmp_path / "a.mp3", *encoding)
    trim.save(song, [(4, 8)], 12, smooth)
    samples = decode(song)
    assert len(samples) / RATE == pytest.approx(8, abs=0.12)
    assert MP3(song).info.length == pytest.approx(8, abs=0.15)
    assert pitch(samples, 0.5, 3.5) == pytest.approx(400, abs=3)
    assert pitch(samples, 4.5, 7.5) == pytest.approx(1200, abs=3)
    # The join is where it should be.
    assert pitch(samples, 3.4, 3.7) == pytest.approx(400, abs=8)
    assert pitch(samples, 4.3, 4.6) == pytest.approx(1200, abs=8)


@pytest.mark.parametrize("smooth", [False, True])
def test_cut_both_ends_and_the_middle(song, smooth):
    trim.save(song, [(0, 1), (5, 7), (11, 12)], 12, smooth)
    samples = decode(song)
    assert len(samples) / RATE == pytest.approx(8, abs=0.1)
    # 400 until 3, 800 until 5 (with a join at 4), then 1200
    assert pitch(samples, 0.5, 2.5) == pytest.approx(400, abs=3)
    assert pitch(samples, 3.1, 3.7) == pytest.approx(800, abs=5)
    assert pitch(samples, 5.5, 7.4) == pytest.approx(1200, abs=3)


def test_straight_cut_copies_the_sound(song):
    before = open(song, "rb").read()
    trim.save(song, [(4, 8)], 12, False)
    after = open(song, "rb").read()
    frames = [after[a:b] for a, b in trim.find_frames(after)[1][1:]]
    assert len(frames) > 300 and all(frame in before for frame in frames)


def test_tags_stay(song):
    tags = ID3(song)
    for number, (start, end) in enumerate([(0, 5000), (5000, 7000), (7000, 12000)]):
        tags.add(CHAP(element_id=f"c{number}", start_time=start, end_time=end,
                      start_offset=0xFFFFFFFF, end_offset=0xFFFFFFFF, sub_frames=[]))
    tags.save(song, v2_version=3)
    trim.save(song, [(4, 8)], 12, False)
    new = ID3(song)
    assert new.version[:2] == (2, 3)
    assert str(new["TIT2"]) == "Título" and str(new["TPE1"]) == "Artist"
    assert new.getall("APIC")[0].data == tags.getall("APIC")[0].data
    assert [(c.start_time, c.end_time) for c in new.getall("CHAP")] == [(0, 4000), (4000, 8000)]


def test_original_is_kept_and_restored(song, tmp_path):
    before = open(song, "rb").read()
    trim.save(song, [(4, 8)], 12, False)
    original = tmp_path / "Originals" / "001 - song.mp3"
    assert original.read_bytes() == before
    trim.save(song, [(0, 1)], 8, True)  # trimming again keeps the first original
    assert original.read_bytes() == before
    renamed = tmp_path / "renamed.mp3"
    (tmp_path / "001 - song.mp3").rename(renamed)
    trim.restore(str(renamed))
    assert renamed.read_bytes() == before
    assert [path.name for path in tmp_path.iterdir()] == ["renamed.mp3"]
    with pytest.raises(trim.TrimError):
        trim.restore(str(renamed))


def test_another_song_with_the_same_name_gets_its_own_original(song, tmp_path):
    first = open(song, "rb").read()
    trim.save(song, [(4, 8)], 12, False)
    make_song(song, "-b:a", "192k")
    second = open(song, "rb").read()
    trim.save(song, [(4, 8)], 12, False)
    originals = tmp_path / "Originals"
    assert (originals / "001 - song.mp3").read_bytes() == first
    assert (originals / "001 - song (2).mp3").read_bytes() == second
    trim.restore(song)
    assert open(song, "rb").read() == second


@pytest.mark.parametrize("smooth", [False, True])
def test_a_failure_changes_nothing(song, tmp_path, monkeypatch, smooth):
    before = open(song, "rb").read()
    monkeypatch.setattr(trim.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        trim.save(song, [(4, 8)], 12, smooth)
    assert open(song, "rb").read() == before
    assert not [p for p in tmp_path.rglob("*") if p.is_file() and str(p) != song]


def test_damaged_file(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"junk" * 100)
    with pytest.raises(trim.TrimError):
        trim.read_peaks(str(tmp_path / "a.mp3"))
    with pytest.raises(trim.TrimError):
        trim.save(str(tmp_path / "a.mp3"), [(0, 1)], 2, False)
    assert [path.name for path in tmp_path.iterdir()] == ["a.mp3"]


@pytest.fixture
def editor(app, song):
    editor = Editor(song, 0)
    editor.show()
    assert wait_for(lambda: editor.wave.peaks and not editor.thread)
    yield editor
    editor.reject()


def drag(wave, start, end):
    y = wave.height() // 2
    points = [QPoint(round(wave.to_x(seconds)), y) for seconds in (start, end)]
    QTest.mousePress(wave, Qt.MouseButton.LeftButton, pos=points[0])
    QTest.mouseMove(wave, (points[0] + points[1]) / 2)
    QTest.mouseMove(wave, points[1])
    QTest.mouseRelease(wave, Qt.MouseButton.LeftButton, pos=points[1])


def test_mark_adjust_and_save(editor, song):
    wave = editor.wave
    assert wave.duration == pytest.approx(12, abs=0.1)
    assert not editor.save_button.isEnabled()
    drag(wave, 5, 7)
    drag(wave, 5, 4)  # the left edge
    drag(wave, 7, 8)  # the right edge
    drag(wave, 11, 11.99)  # snaps to the end
    assert wave.cuts == [pytest.approx([4, 8], abs=0.05), [pytest.approx(11, abs=0.05), wave.duration]]
    assert editor.save_button.isEnabled()
    QTest.keyClick(editor, Qt.Key.Key_Delete)
    assert len(wave.cuts) == 1
    editor.save()
    assert wait_for(lambda: editor.result() == Editor.DialogCode.Accepted)
    assert MP3(song).info.length == pytest.approx(8, abs=0.15)


def test_overlapping_cuts_join(editor):
    drag(editor.wave, 2, 5)
    drag(editor.wave, 9, 4)
    assert editor.wave.cuts == [pytest.approx([2, 9], abs=0.05)]
    drag(editor.wave, 9, 2.02)  # shrunk to nothing
    assert editor.wave.cuts == []


def test_click_moves_the_playhead(editor):
    wave = editor.wave
    QTest.mouseClick(wave, Qt.MouseButton.LeftButton, pos=QPoint(round(wave.to_x(6)), 90))
    assert wave.playhead == pytest.approx(6, abs=0.05) and wave.cuts == []


def test_zoom(editor):
    drag(editor.wave, 4, 11)
    editor.wave.zoom(4)  # around the nearest edge
    assert editor.wave.span == pytest.approx(3, abs=0.05)
    assert editor.wave.start == pytest.approx(2.5, abs=0.1)
    editor.scroll.setValue(0)
    assert editor.wave.start == 0
    editor.wave.zoom(1 / 100)
    assert editor.wave.span == editor.wave.duration


@pytest.mark.parametrize("smooth", [False, True])
def test_preview_is_the_song_around_the_cut(editor, tmp_path, smooth):
    drag(editor.wave, 4, 8)
    editor.smooth.setChecked(smooth)
    editor.play_preview()
    assert wait_for(lambda: not editor.thread)
    preview = editor.media.source().toLocalFile()
    samples = decode(preview)
    assert len(samples) / RATE == pytest.approx(6, abs=0.1)
    assert pitch(samples, 0.6, 2.5) == pytest.approx(400, abs=3)
    assert pitch(samples, 3.5, 5.3) == pytest.approx(1200, abs=3)
    editor.show_position(1000)
    assert editor.wave.playhead == pytest.approx(2, abs=0.05)
    editor.show_position(4000)
    assert editor.wave.playhead == pytest.approx(9, abs=0.05)


def test_menu(app, song, tmp_path, monkeypatch):
    library = Library()
    library.show_folder(str(tmp_path))
    path = library.paths[0]

    def restore():
        return library.menu_for(path).actions()[3]

    assert not restore().isEnabled()
    trim.save(path, [(4, 8)], 12, False)
    library.refresh()
    assert len(library.paths) == 1  # the Originals folder isn't listed
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    restore().data()()
    assert MP3(path).info.length == pytest.approx(12, abs=0.1)
    assert not (tmp_path / "Originals").exists()
