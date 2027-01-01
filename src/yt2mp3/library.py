"""Lists the MP3s in a folder, plays them and changes them."""

import os
import random
import shutil
import unicodedata
from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QFile, QFileSystemWatcher, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QSplitter,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from yt2mp3 import instrumental, loudness, mediakeys, numbering, system, trim
from yt2mp3.details import Details
from yt2mp3.editor import Editor
from yt2mp3.instrumentalwindow import InstrumentalWindow
from yt2mp3.karaoke import Karaoke
from yt2mp3.lyricspanel import LyricsPanel
from yt2mp3.metadata import Track, clock, crop, put_details, read_cover, read_track
from yt2mp3.player import PlayerBar
from yt2mp3.songtable import SongTable

TRASH = "Recycle Bin" if system.WINDOWS else "Trash"


def plain(text: str) -> str:
    """Without accents and capitals, so "beyonce" finds "Beyoncé"."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    return "".join(letter for letter in letters if not unicodedata.combining(letter))


class Library(QWidget):
    refreshed = Signal()
    message = Signal(str)
    renamed = Signal(dict)  # old path -> new path
    undo_changed = Signal()

    def __init__(self, volume: int = 80):
        super().__init__()
        self.folder = ""
        self.paths = []  # one per table row
        self.cache = {}  # path -> ((modified, size), Track)
        self.pending = []
        self.order = []  # the paths in the order of shuffled playback
        self.history = []  # (what, function that undoes it), the latest last
        self.downloading = ""  # the folder, where files keep their numbers meanwhile
        self.even = False  # play all songs equally loud
        self.keys = None  # see use_media_keys
        self.shown = None  # what the system was told
        self.cover = ("", None, b"")  # of the song being played

        self.filter = QLineEdit(placeholderText="Filter songs", clearButtonEnabled=True)
        self.found = QLabel()
        filter_row = QHBoxLayout()
        filter_row.addWidget(self.filter, 1)
        filter_row.addWidget(self.found)
        self.table = SongTable()
        self.player = PlayerBar(volume)
        self.lyrics = LyricsPanel(self.player)
        self.lyrics.hide()
        self.karaoke = Karaoke(self.lyrics, self)
        self.lyrics.karaoke_clicked.connect(self.karaoke.open)
        songs = QWidget()
        column = QVBoxLayout(songs)
        column.setContentsMargins(0, 0, 0, 0)
        column.addLayout(filter_row)
        column.addWidget(self.table, 1)
        self.splitter = QSplitter(Qt.Orientation.Horizontal, childrenCollapsible=False)
        self.splitter.addWidget(songs)
        self.splitter.addWidget(self.lyrics)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([540, 320])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.player)

        self.filter.textChanged.connect(self.apply_filter)
        self.filter.returnPressed.connect(self.play_found)
        find = QShortcut(QKeySequence(QKeySequence.StandardKey.Find), self, self.show_filter)
        find.setContext(Qt.ShortcutContext.WindowShortcut)
        QShortcut(
            QKeySequence(Qt.Key.Key_Escape), self.filter, self.filter.clear,
            context=Qt.ShortcutContext.WidgetShortcut,
        )
        self.table.cellDoubleClicked.connect(lambda row, _: self.play(self.paths[row]))
        self.table.itemSelectionChanged.connect(self.update_buttons)
        self.table.customContextMenuRequested.connect(self.show_menu)
        self.table.dropped.connect(self.move_row)
        self.player.order_changed.connect(self.change_order)
        self.player.play_clicked.connect(self.play_selected)
        self.player.previous_clicked.connect(lambda: self.step(-1))
        self.player.next_clicked.connect(lambda: self.step(1))
        self.player.ended.connect(self.play_following)

        # Tags are read one file per event loop pass, which keeps the window
        # responsive in large folders.
        self.loader = QTimer(self, interval=0)
        self.loader.timeout.connect(self.load_next)
        # Notice files added, renamed or removed by other programs too.
        self.delay = QTimer(self, singleShot=True, interval=300)
        self.delay.timeout.connect(self.refresh)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self.delay.start())
        self.loudness = loudness.Loudness(system.data_dir() / "loudness.json", self)
        self.loudness.measured.connect(self.use_level)
        self.lyrics.message.connect(self.message)
        self.lyrics.saved.connect(lambda path, key: self.loudness.keep(key, path))
        self.renamed.connect(self.lyrics.follow_renames)
        self.update_buttons()

    @property
    def locked(self) -> bool:
        """Whether a download is numbering files in this folder."""
        return bool(self.downloading) and self.downloading == self.folder

    # Files

    def show_folder(self, folder: str):
        if watched := self.watcher.directories():
            self.watcher.removePaths(watched)
        if folder != self.folder:
            self.forget()
            self.filter.clear()
        self.folder = folder
        if Path(folder).is_dir():
            self.watcher.addPath(folder)
        self.refresh()

    def refresh(self):
        files = {}
        try:
            for entry in os.scandir(self.folder):
                if entry.name.lower().endswith(".mp3") and not entry.name.startswith("."):
                    info = entry.stat()
                    files[entry.path] = (info.st_mtime_ns, info.st_size)
        except OSError:
            pass  # a missing folder simply shows as empty
        self.table.cancel_drag()
        row = self.table.currentRow()
        selected = self.paths[row] if 0 <= row < len(self.paths) else ""
        self.paths = sorted(files, key=lambda path: Path(path).name.casefold())
        self.order = [path for path in self.order if path in files]
        added = [path for path in self.paths if path not in set(self.order)]
        self.order += random.sample(added, len(added))
        unread = set(self.pending)
        self.pending = [
            path for path in self.paths
            if path in unread or path not in self.cache or self.cache[path][0] != files[path]
        ]
        self.cache = {path: self.cache[path] for path in files if path in self.cache}
        self.cache |= {path: (files[path], Track()) for path in self.pending}
        self.table.setRowCount(len(self.paths))
        for row in range(len(self.paths)):
            self.fill_row(row)
        self.apply_filter()
        if selected in self.paths:
            self.table.selectRow(self.paths.index(selected))
        else:
            self.table.setCurrentCell(-1, -1)
        self.loader.start()
        if self.even:
            self.loudness.measure(self.paths)
        self.update_buttons()
        self.refreshed.emit()

    def load_next(self):
        if not self.pending:
            return self.loader.stop()
        path = self.pending.pop(0)
        self.cache[path] = (self.cache[path][0], read_track(path, 72))
        row = self.paths.index(path)
        self.fill_row(row)
        if self.filter.text():
            self.apply_filter()  # its details may match

    def fill_row(self, row: int):
        path = self.paths[row]
        track = self.cache[path][1]
        length = clock(track.seconds) if track.seconds else ""
        texts = (Path(path).stem, track.title, track.artist, track.album, length)
        for column, text in enumerate(texts):
            item = QTableWidgetItem(text)
            item.setToolTip(text)
            self.table.setItem(row, column, item)
        if not track.cover.isNull():
            # Cropped to one shape so the file names line up.
            cover = QPixmap.fromImage(crop(track.cover, 128, 72))
            self.table.item(row, 0).setIcon(QIcon(cover))

    # Filter

    def show_filter(self):
        self.filter.setFocus()
        self.filter.selectAll()

    def matches(self, row: int) -> bool:
        """Whether every word is somewhere in the file name, title, artist or album."""
        text = plain(" ".join(self.table.item(row, column).text() for column in range(4)))
        return all(word in text for word in plain(self.filter.text()).split())

    def apply_filter(self):
        """Only hides rows: the player still goes through the whole folder."""
        self.table.cancel_drag()
        shown = 0
        for row in range(len(self.paths)):
            match = self.matches(row)
            self.table.setRowHidden(row, not match)
            shown += match
        filtered = bool(self.filter.text().strip())
        self.found.setText(f"{shown} of {len(self.paths)}" if filtered else "")
        if not filtered and self.table.currentRow() >= 0:
            self.table.scrollToItem(self.table.item(self.table.currentRow(), 0))

    def play_found(self):
        if self.filter.text().strip():
            for row, path in enumerate(self.paths):
                if not self.table.isRowHidden(row):
                    return self.play(path)

    # Right-click menu

    def show_menu(self, point):
        row = self.table.rowAt(point.y())
        if row < 0:
            return
        menu = self.menu_for(self.paths[row])
        chosen = menu.exec(self.table.viewport().mapToGlobal(point))
        menu.deleteLater()
        # Only now, because macOS closes any question that opens while a menu closes.
        if chosen:
            chosen.data()()

    def menu_for(self, path: str) -> QMenu:
        """The menu of a song. The data of each action is the function to call."""
        menu = QMenu(self)
        menu.addAction("Play").setData(lambda: self.play(path))
        menu.addAction("Edit details…").setData(lambda: self.edit(path))
        menu.addAction("Trim…").setData(lambda: self.trim(path))
        restore = menu.addAction("Restore original")
        restore.setData(lambda: self.restore(path))
        restore.setEnabled(trim.original_of(path) is not None)
        menu.addAction("Find instrumental…").setData(lambda: self.find_instrumental(path))
        remove = menu.addAction("Remove instrumental")
        remove.setData(lambda: self.remove_instrumental(path))
        remove.setEnabled(instrumental.of(path) is not None)
        menu.addSeparator()
        delete = menu.addAction("Delete…")
        delete.setData(lambda: self.delete(path))
        delete.setEnabled(not self.locked)
        return menu

    def trim(self, path: str):
        self.loudness.stop()
        if self.player.path == path:
            self.player.clear()  # Windows can't replace an open file
        else:
            self.player.media.pause()
        editor = Editor(path, self.player.chosen_volume(), self)
        if editor.exec() == QDialog.DialogCode.Accepted:
            self.message.emit(
                f"Trimmed {Path(path).name}. The original is in the {trim.ORIGINALS} folder."
            )
        if editor.problem:
            self.message.emit(editor.problem)
        editor.deleteLater()
        self.refresh()

    def restore(self, path: str):
        answer = QMessageBox.question(
            self, "yt2mp3", f"Replace the trimmed {Path(path).name} by its original?"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.loudness.stop()
        if self.player.path == path:
            self.player.clear()
        try:
            before = instrumental.files_of(path)
            trim.restore(path)
            instrumental.follow_restore(before, path)
        except (trim.TrimError, OSError) as error:
            self.message.emit(f"Could not restore {Path(path).name}: {error}")
        else:
            self.message.emit(f"Restored {Path(path).name}")
        self.refresh()

    def find_instrumental(self, path: str):
        self.loudness.stop()
        media = self.player.media
        was_playing = media.isPlaying()
        window = InstrumentalWindow(path, self.player.chosen_volume(), self)
        window.preview.started.connect(media.pause)
        media.playingChanged.connect(window.music_started)
        if window.exec() == QDialog.DialogCode.Accepted:
            self.change_instrumental(
                path, lambda: instrumental.add(path, window.result_file),
                f"Added an instrumental to {Path(path).name}. Karaoke plays it.",
            )
        window.clean_up()
        window.deleteLater()
        if was_playing and self.player.path and not self.player.is_playing():
            self.player.toggle()

    def remove_instrumental(self, path: str):
        name = Path(path).name
        answer = QMessageBox.question(
            self, "yt2mp3", f"Move the instrumental of {name} to the {TRASH}?"
        )
        file = instrumental.of(path)
        if answer != QMessageBox.StandardButton.Yes or not file:
            return

        def remove():
            instrumental.link(path, "")
            if file not in instrumental.files_of(path):  # the original may have it too
                move_to_trash(str(file))
                trim.remove_if_empty(file.parent)
        self.change_instrumental(path, remove, f"Removed the instrumental of {name}")

    def change_instrumental(self, path: str, change, message: str):
        self.loudness.stop()
        key = loudness.key_of(path)
        try:
            with self.closed([path]):
                change()
        except Exception as error:
            message = f"Could not change the instrumental of {Path(path).name}: {error}"
        else:
            self.loudness.keep(key, path)  # the sound is the same
        self.message.emit(message)
        self.player.find_instrumental()
        self.refresh()

    def edit(self, path: str):
        self.loudness.stop()

        def put_back():
            with self.closed([path]):
                put_details(path, before)

        dialog = Details(path, self, lambda: self.closed([path]))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            before = dialog.before
            self.message.emit(f"Edited {Path(path).name}")
            self.remember("edit", put_back)
            self.show_edited(path)
        dialog.deleteLater()

    def show_edited(self, path: str):
        if self.player.path == path:
            self.player.show_details()
        self.refresh()

    def delete(self, path: str):
        """Moves a song to the trash and renumbers the ones after it."""
        name = Path(path).name
        original = trim.original_of(path)
        backings = instrumental.files_of(path)
        what = f"{name} and its original" if original else name
        if backings:
            what += " and instrumental" if original else " and its instrumental"
        answer = QMessageBox.question(self, "yt2mp3", f"Move {what} to the {TRASH}?")
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.locked:  # it started while the question was open
            return self.message.emit("Files can't be deleted during a download.")
        self.loudness.stop()
        row = self.paths.index(path) if path in self.paths else -1
        if self.player.path == path:
            self.player.clear()
        trashed, place = move_to_trash(path)
        if not trashed:
            return self.message.emit(f"Could not move {name} to the {TRASH}.")
        self.message.emit(f"Moved {what} to the {TRASH}")
        places = {path: place}
        for file in backings:
            trashed, place = move_to_trash(str(file))
            if trashed:
                places[str(file)] = place
                trim.remove_if_empty(file.parent)
            else:
                self.message.emit(f"Could not move {file.name} to the {TRASH}.")
        if original:
            trashed, place = move_to_trash(str(original))
            if trashed:
                places[str(original)] = place
                trim.remove_if_empty(original.parent)
            else:
                self.message.emit(f"Could not move the original of {name} to the {TRASH}.")
        closed = numbering.is_unused(path)
        if closed:
            try:
                self.rename(numbering.close_gap(os.path.dirname(path), numbering.number_of(path)))
            except OSError as error:
                closed = False
                self.message.emit(f"Could not renumber the other files: {error}")
        if all(places.values()):
            self.remember("delete", lambda: self.undelete(path, places, closed))
        else:  # the system didn't say where the file went
            self.forget()
        self.refresh()
        if self.paths and row >= 0:
            self.table.selectRow(min(row, len(self.paths) - 1))

    def undelete(self, path: str, places: dict[str, str], closed: bool):
        for target, place in places.items():
            if not os.path.exists(place):
                raise OSError(f"{Path(target).name} is no longer in the {TRASH}")
        renames = {}
        if closed:
            renames = numbering.open_gap(os.path.dirname(path), numbering.number_of(path))
        if any(os.path.exists(target) and target not in renames for target in places):
            raise OSError("a file with the same name exists")
        self.rename(renames)
        try:
            for target, place in places.items():
                Path(target).parent.mkdir(exist_ok=True)
                shutil.move(place, target)
        except OSError:
            if not os.path.exists(path):
                self.rename({new: old for old, new in renames.items()})
            raise
        self.show_row(path)

    # Order of the files

    def move_row(self, row: int, target: int):
        """Puts a song in front of the one in the target row, by changing the numbers."""
        path = self.paths[row]
        if self.filter.text().strip():
            return self.message.emit("Clear the filter to move songs.")
        if self.locked:
            return self.message.emit("Songs can't be moved during a download.")
        if numbering.number_of(path) is None:
            return self.message.emit("Only songs with a number in front can be moved.")
        numbered = (p for p in self.paths[target:] if numbering.number_of(p) is not None)
        try:
            renames = numbering.move(path, next(numbered, None))
            self.rename(renames)
        except OSError as error:
            return self.message.emit(f"Could not move {Path(path).name}: {error}")
        if not renames:
            return
        new = renames.get(path, path)
        self.message.emit(f"Moved to {Path(new).name}")
        self.remember("move", lambda: self.unmove(renames, path))
        self.show_row(new)

    def unmove(self, renames: dict[str, str], path: str):
        if missing := [new for new in renames.values() if not os.path.exists(new)]:
            raise OSError(f"{Path(missing[0]).name} was moved or deleted")
        self.rename({new: old for old, new in renames.items()})
        self.show_row(path)

    def rename(self, renames: dict[str, str]):
        """Renames files, and keeps track of the songs in them."""
        if not renames:
            return
        self.loudness.stop()
        with self.closed(renames):
            numbering.apply_renames(renames)
            self.cache = {renames.get(old, old): info for old, info in self.cache.items()}
            self.order = [renames.get(old, old) for old in self.order]
            self.pending = [renames.get(old, old) for old in self.pending]
            self.player.path = renames.get(self.player.path, self.player.path)
            self.renamed.emit(renames)

    def closed(self, paths):
        """Lets go of the playing song if it is one of these, where that is needed."""
        needed = system.WINDOWS and self.player.path in paths
        return self.player.let_go() if needed else nullcontext()

    def show_row(self, path: str):
        self.refresh()
        if path in self.paths:
            self.table.selectRow(self.paths.index(path))

    # Undo

    def remember(self, what: str, undo):
        self.history.append((what, undo))
        self.undo_changed.emit()

    def forget(self):
        self.history.clear()
        self.undo_changed.emit()

    def undo(self):
        if not self.history:
            return
        if self.locked:
            return self.message.emit("This can't be undone during a download.")
        self.loudness.stop()
        what, undo = self.history.pop()
        try:
            undo()
        except Exception as error:  # the files were changed by something else
            self.message.emit(f"Could not undo the {what}: {error}")
            self.history.clear()  # these depend on the one that failed
        else:
            self.message.emit(f"Undid the {what}")
        self.undo_changed.emit()
        if self.player.path:
            self.player.show_details()
        self.refresh()

    # Playback

    def queue(self) -> list[str]:
        return self.order if self.player.shuffle.isChecked() else self.paths

    def shuffle(self, first: str = "", not_first: str = ""):
        self.order = random.sample(self.paths, len(self.paths))
        if first in self.order:
            self.order.remove(first)
            self.order.insert(0, first)
        elif len(self.order) > 1 and self.order[0] == not_first:
            self.order.append(self.order.pop(0))

    def change_order(self):
        if self.player.shuffle.isChecked():
            self.shuffle(first=self.player.path)
        self.update_buttons()

    def play(self, path: str):
        """Plays a song that the user picked."""
        if self.player.shuffle.isChecked() and path in self.order and path != self.player.path:
            # Continue with the songs that weren't played yet.
            self.order.remove(path)
            playing = self.player.path in self.order
            self.order.insert(self.order.index(self.player.path) + 1 if playing else 0, path)
        self.start(path)

    def start(self, path: str):
        self.use_level(path, start=True)
        self.player.play(path)
        if path in self.paths:
            self.table.selectRow(self.paths.index(path))
        self.update_buttons()

    def set_even(self, on: bool):
        self.even = on
        if on:
            self.loudness.measure(self.paths)
        else:
            self.loudness.stop()
        self.use_level(self.player.path)

    def use_level(self, path: str, start: bool = False):
        """Sets the volume for a song that starts, or that was measured just now."""
        if not start and path != self.player.path:
            return
        level = self.loudness.level(path) if self.even else None
        self.player.set_gain(loudness.gain(level) if self.even else 1.0)
        if self.even and level is None and path:
            self.loudness.measure_first(path)

    def play_selected(self):
        if not self.paths:
            return
        row = self.table.currentRow()
        if row >= 0:
            self.play(self.paths[row])
        else:
            self.start(self.queue()[0])

    def position(self) -> int:
        """The place in the queue that Previous and Next count from."""
        queue, row = self.queue(), self.table.currentRow()
        if self.player.path in queue:
            return queue.index(self.player.path)
        return queue.index(self.paths[row]) if 0 <= row < len(self.paths) else -1

    def can_step(self, offset: int) -> bool:
        repeat = self.player.repeat == "all" and bool(self.paths)
        return repeat or 0 <= self.position() + offset < len(self.paths)

    def step(self, offset: int) -> bool:
        if not self.can_step(offset):
            return False
        place = self.position() + offset
        if place >= len(self.paths) and self.player.shuffle.isChecked():
            self.shuffle(not_first=self.player.path)
        self.start(self.queue()[place % len(self.paths)])
        return True

    def play_following(self):
        if self.player.repeat == "one":
            self.player.replay()
        elif not self.step(1):
            self.player.clear()
            self.update_buttons()

    def update_buttons(self):
        self.player.play_pause.setEnabled(bool(self.player.path or self.paths))
        self.player.previous.setEnabled(self.can_step(-1))
        self.player.next.setEnabled(self.can_step(1))
        self.update_keys()

    # Media keys

    def use_media_keys(self, keys: mediakeys.MediaKeys):
        self.keys = keys
        keys.position = lambda: self.player.place() / 1000
        keys.toggle.connect(self.player.toggle)
        keys.play.connect(self.key_play)
        keys.pause.connect(self.player.media.pause)
        keys.next.connect(self.key_next)
        keys.previous.connect(self.key_previous)
        keys.seek.connect(self.key_seek)
        self.player.changed.connect(self.update_keys)
        self.update_keys()

    def key_play(self):
        if not self.player.media.isPlaying():
            self.player.toggle()

    def key_next(self):
        self.step(1)

    def key_previous(self):
        self.step(-1)

    def key_seek(self, seconds: float):
        if self.player.path:
            self.player.seek(round(seconds * 1000))

    def update_keys(self):
        """Tells the system what is playing."""
        if not self.keys:
            return
        player, playing = self.player, None
        if player.path:
            if player.path != self.cover[0] or player.track is not self.cover[1]:
                self.cover = (player.path, player.track, read_cover(player.path))
            playing = mediakeys.Playing(
                title=player.title.text(), artist=player.track.artist,
                album=player.track.album, cover=self.cover[2],
                seconds=player.media.duration() / 1000,
                position=player.place() / 1000, playing=player.is_playing(),
                can_go_next=self.can_step(1), can_go_previous=self.can_step(-1),
            )
        if playing != self.shown:
            self.shown = playing
            self.keys.update(playing)


def move_to_trash(path: str) -> tuple[bool, str]:
    """Returns whether it worked, and where the file is now if the system tells."""
    file = QFile(path)
    if not file.moveToTrash():
        return False, ""
    place = file.fileName()
    return True, place if place != path and os.path.exists(place) else ""
