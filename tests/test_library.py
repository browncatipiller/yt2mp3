import os
import random

import pytest
from mutagen.id3 import APIC, ID3, TIT2, TPE1, TXXX
from PySide6.QtCore import QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QColor, QImage
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from yt2mp3 import library as library_module
from yt2mp3 import numbering, trim
from yt2mp3.details import Details
from yt2mp3.metadata import read_cover, write_details
from yt2mp3.window import Window


@pytest.fixture
def folder(tmp_path):
    for name in ("001 - a.mp3", "002 - b.mp3", "003 - c.mp4", "004 - d.mp3", "e.mp3"):
        (tmp_path / name).write_bytes(name.encode())
    return tmp_path


@pytest.fixture
def window(app, folder, tmp_path_factory, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    trash = tmp_path_factory.mktemp("trash")

    def move_to_trash(path):
        place = trash / f"{len(names(trash))}-{os.path.basename(path)}"
        os.rename(path, place)
        return True, str(place)

    monkeypatch.setattr(library_module, "move_to_trash", move_to_trash)
    file = tmp_path_factory.mktemp("settings") / "settings.ini"
    settings = QSettings(str(file), QSettings.Format.IniFormat)
    settings.setValue("folder", str(folder))
    settings.setValue("last", str(folder / "004 - d.mp3"))
    window = Window(settings)
    window.show()
    yield window
    window.close()


def names(folder):
    return sorted(path.name for path in folder.iterdir())


def click(button: QPushButton):
    assert button.isEnabled()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def test_previous_and_next_buttons(window, folder):
    player = window.library.player
    click(player.next)
    assert player.path == str(folder / "001 - a.mp3")
    click(player.next)
    assert player.path == str(folder / "002 - b.mp3")
    click(player.previous)
    assert player.path == str(folder / "001 - a.mp3")
    assert not player.previous.isEnabled()


def test_delete_renumbers(window, folder):
    library = window.library
    library.player.path = str(folder / "004 - d.mp3")  # playing
    library.menu_for(str(folder / "002 - b.mp3")).actions()[-1].data()()
    assert names(folder) == ["001 - a.mp3", "002 - c.mp4", "003 - d.mp3", "e.mp3"]
    assert (folder / "003 - d.mp3").read_bytes() == b"004 - d.mp3"
    assert "next: 004" in window.number.text()
    assert window.last == str(folder / "003 - d.mp3")
    assert library.player.path == str(folder / "003 - d.mp3")
    assert library.table.currentRow() == 1


def test_delete_from_the_menu(window, folder):
    def choose_delete():
        menu = QApplication.activePopupWidget()
        point = menu.actionGeometry(menu.actions()[-1]).center()
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=point)

    library, table = window.library, window.library.table
    # The action itself must do nothing. show_menu acts once the menu has closed,
    # because macOS closes any question that opens before that.
    library.menu_for(library.paths[1]).actions()[-1].trigger()
    assert "002 - b.mp3" in names(folder)
    QTimer.singleShot(100, choose_delete)
    library.show_menu(table.visualItemRect(table.item(1, 1)).center())
    assert "002 - c.mp4" in names(folder)


def test_delete_the_playing_song(window, folder):
    window.library.play(str(folder / "001 - a.mp3"))
    window.library.delete(str(folder / "001 - a.mp3"))
    assert window.library.player.path == ""
    assert names(folder) == ["001 - b.mp3", "002 - c.mp4", "003 - d.mp3", "e.mp3"]


def test_delete_without_renumbering(window, folder):
    window.library.delete(str(folder / "e.mp3"))
    (folder / "002 - other.mp3").touch()  # 002 is still in use after this
    window.library.delete(str(folder / "002 - b.mp3"))
    assert names(folder) == ["001 - a.mp3", "002 - other.mp3", "003 - c.mp4", "004 - d.mp3"]


def test_delete_takes_the_original_along(window, folder):
    originals = folder / "Originals"
    originals.mkdir()
    for name in ("b.mp3", "d.mp3"):
        (originals / name).touch()
    for song, original in (("002 - b.mp3", "b.mp3"), ("004 - d.mp3", "d.mp3")):
        tags = ID3()
        tags.add(TXXX(encoding=3, desc=trim.MARK, text=[original]))
        tags.save(folder / song)
    window.library.delete(str(folder / "002 - b.mp3"))
    assert names(originals) == ["d.mp3"]
    # A renumbered song still finds its original.
    assert trim.original_of(str(folder / "003 - d.mp3")) == originals / "d.mp3"


def test_nothing_changes_if_not_confirmed_or_trashed(window, folder, monkeypatch):
    before = names(folder)
    monkeypatch.setattr(library_module, "move_to_trash", lambda path: (False, ""))
    window.library.delete(str(folder / "001 - a.mp3"))
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    window.library.delete(str(folder / "001 - a.mp3"))
    assert names(folder) == before


def test_no_delete_during_a_download(window, folder, monkeypatch):
    monkeypatch.setattr(window.downloader, "start", lambda *_, **__: None)
    window.url.setText("https://youtu.be/x")
    window.start()
    path = str(folder / "001 - a.mp3")
    assert not window.library.menu_for(path).actions()[-1].isEnabled()
    window.show_finished(True)
    QTest.qWait(1)
    assert window.library.menu_for(path).actions()[-1].isEnabled()


# Filter

def shown(window):
    table = window.library.table
    return [table.item(row, 0).text() for row in range(table.rowCount())
            if not table.isRowHidden(row)]


def make_song(path, **details):
    made = library_module.system.run_hidden([
        trim.ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "sine=440:duration=1", str(path),
    ])
    assert made.returncode == 0, made.stderr
    write_details(str(path), **details)


def test_filter(window, folder):
    library = window.library
    make_song(folder / "004 - d.mp3", title="Déjà Vu", artist="Beyoncé")
    library.refresh()
    while library.pending:
        library.load_next()
    window.activateWindow()
    library.table.setFocus()
    QTest.qWait(50)
    QTest.keyClick(library.table, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
    assert library.filter.hasFocus()
    QTest.keyClicks(library.filter, "beyonce DEJA")  # any order, accents don't matter
    assert shown(window) == ["004 - d"] and library.found.text() == "1 of 4"
    library.refresh()
    assert shown(window) == ["004 - d"]
    QTest.keyClick(library.filter, Qt.Key.Key_Return)
    assert library.player.path == str(folder / "004 - d.mp3")
    assert not (window.job or window.queue)
    click(library.player.next)  # goes on with the folder
    assert library.player.path == str(folder / "e.mp3")
    QTest.keyClicks(library.filter, " nothing")
    assert shown(window) == []
    QTest.keyClick(library.filter, Qt.Key.Key_Return)
    QTest.keyClick(library.filter, Qt.Key.Key_Escape)
    assert len(shown(window)) == 4 and library.found.text() == ""


def test_filter_finds_details_that_load_later(window, folder):
    make_song(folder / "002 - b.mp3", artist="Adele")
    window.library.refresh()
    window.library.filter.setText("adele")
    assert shown(window) == []
    while window.library.pending:
        window.library.load_next()
    assert shown(window) == ["002 - b"]


def test_filtered_list(window, songs, folder):
    library = window.library
    library.filter.setText("mp3")
    assert shown(window) == []  # the ending isn't shown, so it doesn't count
    library.filter.setText("00")
    drag(library.table, 0, 3)
    assert songs() == "abcde" and "Clear the filter" in window.log.toPlainText()
    library.filter.setText("c")
    library.delete(str(folder / "003 - c.mp3"))
    assert shown(window) == []
    library.show_folder(str(folder.parent))
    assert library.filter.text() == ""


# Renaming

def test_renaming_is_all_or_nothing(folder, monkeypatch):
    (folder / "001 - a.mp3").unlink()
    before, rename = names(folder), os.rename

    def fail_once(old, new):
        if old.endswith("004 - d.mp3"):
            raise OSError("in use")
        rename(old, new)

    monkeypatch.setattr(numbering.os, "rename", fail_once)
    with pytest.raises(OSError):
        numbering.apply_renames(numbering.close_gap(str(folder), 1))
    assert names(folder) == before


def test_renames_in_every_order(tmp_path):
    """Any reordering works, also of files that differ only in their number."""
    files = [str(tmp_path / f"{n:03} - x.mp3") for n in range(1, 7)]
    for seed in range(50):
        for file in files:
            with open(file, "w") as target:
                target.write(file)
        new = random.Random(seed).sample(files, len(files))
        numbering.apply_renames({a: b for a, b in zip(files, new) if a != b})
        assert all(open(b).read() == a for a, b in zip(files, new))
        assert len(names(tmp_path)) == 6


def test_renaming_never_overwrites(folder):
    renames = {str(folder / "001 - a.mp3"): str(folder / "e.mp3")}
    with pytest.raises(FileExistsError):
        numbering.apply_renames(renames)
    assert (folder / "e.mp3").read_bytes() == b"e.mp3"


# Reordering

def drag(table, row, target):
    """Drags a row in front of the target row with the mouse."""
    def edge(row):
        last = min(row, table.rowCount() - 1)
        return table.rowViewportPosition(last) + (table.rowHeight(last) if row > last else 0)

    start = QPoint(200, edge(row) + table.rowHeight(row) // 2)
    end = QPoint(200, edge(target) - 5 if target > row else edge(target) + 5)
    view = table.viewport()
    QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(view, (start + end) / 2)
    QTest.mouseMove(view, end)
    assert table.line.isVisible()
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=end)
    assert not table.line.isVisible()


@pytest.fixture
def songs(window, folder):
    """Five numbered MP3s with the contents a to e."""
    for path in folder.iterdir():
        path.unlink()
    for number, name in enumerate("abcde", 1):
        (folder / f"{number:03} - {name}.mp3").write_bytes(name.encode())
    window.library.refresh()
    window.resize(900, 900)

    def order():
        text = "".join(name[6] for name in names(folder))
        assert [name[:3] for name in names(folder)] == ["001", "002", "003", "004", "005"]
        assert text == "".join((folder / name).read_text() for name in names(folder))
        return text
    return order


@pytest.mark.parametrize("row, target, result", [
    (4, 0, "eabcd"), (0, 5, "bcdea"), (1, 3, "acbde"), (3, 1, "adbce"), (2, 2, "abcde"),
])
def test_drag_to_reorder(window, songs, row, target, result):
    table = window.library.table
    window.library.player.path = playing = window.library.paths[3]
    drag(table, row, target)
    assert songs() == result
    if result != "abcde":
        assert window.library.paths[table.currentRow()].endswith(f"{'abcde'[row]}.mp3")
        click(window.undo_button)
        assert songs() == "abcde"
        assert window.library.player.path == playing
    assert not window.undo_button.isEnabled()


def test_drag_can_be_cancelled(window, songs):
    table = window.library.table
    QTest.mousePress(table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(200, 20))
    QTest.mouseMove(table.viewport(), QPoint(200, 60))
    QTest.mouseMove(table.viewport(), QPoint(200, 150))
    QTest.keyClick(table, Qt.Key.Key_Escape)
    QTest.mouseRelease(table.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(200, 150))
    assert songs() == "abcde"


def test_videos_and_songs_without_a_number_stay_in_place(window, folder):
    library = window.library  # a, b, (c is a video), d, e without a number
    library.move_row(2, 0)
    assert names(folder) == ["001 - d.mp3", "002 - a.mp3", "003 - b.mp3", "004 - c.mp4", "e.mp3"]
    library.move_row(3, 0)
    assert "Only songs with a number" in window.log.toPlainText()
    library.downloading = library.folder
    library.move_row(0, 2)
    assert names(folder)[0] == "001 - d.mp3"


# Undo

def test_undo_delete(window, folder):
    before = {name: (folder / name).read_bytes() for name in names(folder)}
    library = window.library
    library.delete(str(folder / "002 - b.mp3"))
    library.delete(str(folder / "001 - a.mp3"))
    assert window.undo_button.text() == "Undo delete"
    (folder / "003 - new.mp3").write_bytes(b"new")  # downloaded afterwards
    click(window.undo_button)
    window.activateWindow()
    library.table.setFocus()
    QTest.qWait(50)
    QTest.keyClick(library.table, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    after = {name: (folder / name).read_bytes() for name in names(folder)}
    assert after == before | {"005 - new.mp3": b"new"}
    assert not window.undo_button.isEnabled()


def test_undo_delete_of_a_trimmed_song(window, folder):
    originals = folder / "Originals"
    originals.mkdir()
    (originals / "b.mp3").write_bytes(b"original")
    tags = ID3()
    tags.add(TXXX(encoding=3, desc=trim.MARK, text=["b.mp3"]))
    tags.save(folder / "002 - b.mp3")
    before = names(folder)
    window.library.delete(str(folder / "002 - b.mp3"))
    assert not originals.exists()
    window.library.undo()
    assert names(folder) == before and (originals / "b.mp3").read_bytes() == b"original"


def test_undo_that_is_no_longer_possible(window, folder, tmp_path_factory):
    window.library.delete(str(folder / "001 - a.mp3"))
    window.library.delete(str(folder / "001 - b.mp3"))
    before = names(folder)
    for file in tmp_path_factory.getbasetemp().glob("trash*/*"):
        file.unlink()  # the trash was emptied
    window.library.undo()
    assert names(folder) == before and "no longer in" in window.log.toPlainText()
    assert not window.undo_button.isEnabled()


# Shuffle and repeat

def finish(window):
    """What happens when a song has played to its end."""
    window.library.player.check_status(QMediaPlayer.MediaStatus.EndOfMedia)
    return window.library.player.path[-5:-4]


def test_shuffle_plays_everything_once(window, songs):
    library = window.library
    click(library.player.shuffle)
    library.play(library.paths[2])
    played = "c" + "".join(finish(window) for _ in range(4))
    assert sorted(played) == list("abcde")
    click(library.player.previous)
    assert library.player.path[-5] == played[3]
    click(library.player.next)
    assert not library.player.next.isEnabled()
    assert finish(window) == ""  # stops
    assert window.settings.value("shuffle", type=bool)
    assert library.player.shuffle.text() == "Shuffle: on"


def test_picking_a_song_while_shuffling_skips_nothing(window, songs):
    library = window.library
    library.player.shuffle.setChecked(True)
    library.play(library.paths[0])
    library.play(library.paths[3])
    assert sorted(finish(window) for _ in range(3)) == ["b", "c", "e"]


def test_shuffle_follows_renamed_files(window, songs):
    library = window.library
    library.player.shuffle.setChecked(True)
    order = [path[-5] for path in library.order]
    library.move_row(4, 0)
    assert [path[-5] for path in library.order] == order
    assert sorted(library.order) == library.paths


def test_repeat(window, songs, monkeypatch):
    library, button = window.library, window.library.player.repeat_button
    library.play(library.paths[4])
    assert not library.player.next.isEnabled()
    click(button)
    assert button.text() == "Repeat: all" and library.player.next.isEnabled()
    assert finish(window) == "a"
    click(library.player.previous)
    assert library.player.path[-5] == "e"
    click(button)
    assert button.text() == "Repeat: one"
    assert finish(window) == "e"
    assert window.settings.value("repeat") == "one"
    click(button)
    assert button.text() == "Repeat: off" and finish(window) == ""


def test_shuffle_and_repeat_all_starts_over(window, songs):
    library = window.library
    library.player.shuffle.setChecked(True)
    library.player.set_repeat("all")
    library.play(library.paths[0])
    played = "a" + "".join(finish(window) for _ in range(9))
    assert sorted(played[:5]) == sorted(played[5:]) == list("abcde")
    assert played[4] != played[5]


# Details

def picture(width=40, height=30, kind="PNG") -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, kind)
    return buffer.data().data()


@pytest.mark.parametrize("version", [3, 4])
def test_write_details(folder, version):
    path = str(folder / "001 - a.mp3")
    tags = ID3()
    tags.add(TIT2(encoding=3, text="Old"))
    tags.add(TPE1(encoding=3, text=["One", "Two"]))
    tags.add(TXXX(encoding=3, desc="other", text="kept"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="", data=b"old"))
    tags.save(path, v2_version=version)
    write_details(path, title="Näme", cover=picture())
    new = ID3(path)
    assert new.version[1] == version and str(new["TIT2"]) == "Näme"
    assert str(new["TXXX:other"]) == "kept" and "Two" in str(new["TPE1"])
    assert [cover.mime for cover in new.getall("APIC")] == ["image/png"]
    write_details(path, title="", cover=b"")
    assert "TIT2" not in ID3(path) and read_cover(path) == b""
    assert open(path, "rb").read().endswith(b"001 - a.mp3")
    assert names(folder)[0] == "001 - a.mp3"  # no files left behind


def test_details_window(app, folder, tmp_path):
    path = str(folder / "001 - a.mp3")
    write_details(path, title="Old", artist="Artist")
    dialog = Details(path)
    dialog.show()
    dialog.title.selectAll()
    QTest.keyClicks(dialog.title, "New title")
    large = tmp_path / "large.bmp"
    large.write_bytes(picture(3000, 1500, "BMP"))
    dialog.load_cover(str(large))
    QTest.mouseClick(dialog.buttons.button(dialog.buttons.StandardButton.Save),
                     Qt.MouseButton.LeftButton)
    assert dialog.result() == Details.DialogCode.Accepted
    tags = ID3(path)
    assert str(tags["TIT2"]) == "New title" and str(tags["TPE1"]) == "Artist"
    cover = QImage.fromData(read_cover(path))
    assert (cover.width(), cover.height()) == (1500, 750)
    assert tags.getall("APIC")[0].mime == "image/jpeg"


def test_edit_and_undo(window, folder, monkeypatch):
    path = str(folder / "001 - a.mp3")
    write_details(path, title="Old", cover=picture())
    before = ID3(path)

    def edit(dialog):
        dialog.title.setText("New")
        dialog.set_cover(b"")
        dialog.save()
        return dialog.result()

    monkeypatch.setattr(Details, "exec", edit)
    window.library.menu_for(path).actions()[1].data()()
    assert str(ID3(path)["TIT2"]) == "New" and read_cover(path) == b""
    assert window.undo_button.text() == "Undo edit"
    click(window.undo_button)
    assert str(ID3(path)["TIT2"]) == "Old"
    assert read_cover(path) == before.getall("APIC")[0].data


def test_restoring_the_original_keeps_edited_details(folder):
    originals = folder / "Originals"
    originals.mkdir()
    write_details(str(folder / "001 - a.mp3"), title="Old")
    (originals / "a.mp3").write_bytes((folder / "001 - a.mp3").read_bytes())
    path = str(folder / "001 - a.mp3")
    tags = ID3(path)
    tags.add(TXXX(encoding=3, desc=trim.MARK, text=["a.mp3"]))
    tags.save(path)
    write_details(path, title="Better")
    trim.restore(path)
    assert str(ID3(path)["TIT2"]) == "Better" and trim.original_of(path) is None


def test_refreshing_twice_still_reads_every_song(window, folder):
    write_details(str(folder / "004 - d.mp3"), title="Title")
    library = window.library
    library.pending.clear()
    library.cache.clear()
    library.refresh()
    library.move_row(library.paths.index(str(folder / "004 - d.mp3")), 0)
    library.refresh()
    assert str(folder / "001 - d.mp3") in library.pending
