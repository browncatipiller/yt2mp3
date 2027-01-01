"""The panel that shows the lyrics of the song being played."""

import os
import re
import threading
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from yt2mp3 import lyrics, trim
from yt2mp3.loudness import key_of
from yt2mp3.lyrics import Lyrics, LyricsError, Version
from yt2mp3.metadata import clock
from yt2mp3.player import PlayerBar

STEP = 0.5  # seconds per press of Earlier or Later
PATIENCE = 4000  # milliseconds before it follows the song again after scrolling
ABOUT = (
    "Lyrics come from lrclib.net, a free public database.\n\n"
    "Turn on “Look up lyrics online” to use it. While this panel is open, yt2mp3 then sends "
    "the artist and title of each song you play that has no lyrics yet. Lyrics it finds are "
    "saved in the MP3."
)


class ActiveSelection(QStyledItemDelegate):
    """Shows the current line equally clearly when another window is in front."""

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if option.state & QStyle.StateFlag.State_Selected:
            option.state |= QStyle.StateFlag.State_Active


class LyricsPanel(QWidget):
    message = Signal(str)
    changed = Signal()  # what is shown
    karaoke_clicked = Signal()
    saved = Signal(str, str)  # the path, and the key_of it from before
    lookups_changed = Signal(bool)
    found = Signal(object, object)  # the request, and the versions or an error

    def __init__(self, player: PlayerBar):
        super().__init__()
        self.player = player
        self.path = ""
        self.lyrics = None
        self.versions = []
        self.choosing = False  # whether the list shows versions
        self.request = None  # (path, artist, title, whether to choose), if one is running
        self.missing = set()  # (artist, title) of songs without results
        self.unsaved = {}  # path -> Lyrics

        self.earlier = QPushButton("Earlier", clicked=lambda: self.shift(-STEP))
        self.later = QPushButton("Later", clicked=lambda: self.shift(STEP))
        self.earlier.setToolTip("Shows the lines sooner")
        self.later.setToolTip("Shows the lines later")
        self.timing = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.versions_button = QPushButton("Versions", clicked=lambda: self.toggle_versions())
        self.versions_button.setMinimumWidth(self.versions_button.sizeHint().width())
        self.note = QLabel(
            wordWrap=True, alignment=Qt.AlignmentFlag.AlignCenter,
            textFormat=Qt.TextFormat.PlainText,
        )
        self.note.setMargin(16)
        self.retry = QPushButton("Try again", clicked=lambda: self.look_up())
        page = QWidget()
        column = QVBoxLayout(page)
        column.addStretch()
        column.addWidget(self.note)
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()
        self.list = QListWidget(wordWrap=True, spacing=3)
        self.list.setItemDelegate(ActiveSelection(self.list))
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stack = QStackedWidget()
        self.stack.addWidget(page)
        self.stack.addWidget(self.list)
        self.online = QCheckBox("Look up lyrics online")
        self.karaoke = QPushButton("Karaoke", clicked=lambda: self.karaoke_clicked.emit())
        self.karaoke.setToolTip("Shows the lyrics on the whole screen")

        top = QHBoxLayout()
        top.addWidget(self.earlier)
        top.addWidget(self.timing, 1)
        top.addWidget(self.later)
        top.addWidget(self.versions_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addWidget(self.stack, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.online, 1)
        bottom.addWidget(self.karaoke)
        layout.addLayout(bottom)
        self.setMinimumWidth(300)

        self.reading = QTimer(self, singleShot=True, interval=PATIENCE)  # the user scrolled
        self.list.viewport().installEventFilter(self)
        self.list.verticalScrollBar().sliderMoved.connect(lambda _: self.reading.start())
        self.list.itemClicked.connect(self.click)
        # Songs that are only skipped past aren't looked up.
        self.delay = QTimer(self, singleShot=True, interval=700)
        self.delay.timeout.connect(self.look_up)
        self.online.toggled.connect(self.set_online)
        self.found.connect(self.show_found)
        player.changed.connect(self.follow_player)
        player.unloaded.connect(self.save)
        player.moved.connect(self.show_position)
        self.show_lyrics()

    def eventFilter(self, _watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            self.reading.start()
        return False

    def showEvent(self, event):
        super().showEvent(event)
        self.show_lyrics()
        self.want()

    # The song

    def name(self) -> tuple[str, str]:
        """The artist and title to search for."""
        track = self.player.track
        stem = re.sub(r"^\d{3} - ", "", Path(self.path).stem)
        return track.artist, track.title or stem

    def follow_player(self):
        """The player reports many changes; only another song or name matters."""
        song = (self.player.path, self.player.track) if self.player.path else ("", None)
        if song == getattr(self, "song", None):
            return
        self.song = song
        if song[0] != self.path:
            self.path = song[0]
            self.lyrics = self.unsaved.get(self.path) or (
                lyrics.load(self.path) if self.path else None
            )
            self.versions = []
            self.choosing = False
            self.reading.stop()
        self.request = None
        self.show_lyrics()
        self.want()

    def follow_renames(self, renames: dict[str, str]):
        self.unsaved = {renames.get(path, path): words for path, words in self.unsaved.items()}
        if self.path in renames:
            self.path = renames[self.path]
            self.song = (self.path, self.player.track)
            if self.request:
                self.request = None
                self.want()

    # Looking up

    def set_online(self, on: bool):
        self.lookups_changed.emit(on)
        if not on:
            self.request = None
            self.delay.stop()
        self.show_lyrics()
        self.want()

    def want(self):
        """Looks the song up soon, if it should be."""
        self.delay.stop()
        if (
            self.online.isChecked() and self.isVisible() and self.path
            and self.lyrics is None and self.name() not in self.missing
        ):
            self.note.setText("Looking for lyrics…")
            self.delay.start()

    def look_up(self, choose: bool = False):
        if not self.path or not self.online.isChecked():
            return
        self.delay.stop()
        path, (artist, title) = self.path, self.name()
        request = self.request = (path, artist, title, choose)
        self.show_note("Looking for lyrics…")
        seconds, trims = self.player.track.seconds, trim.cuts_of(path)

        def work():
            try:
                result = lyrics.search(artist, title, seconds, trims)
            except LyricsError as error:
                result = str(error)
            except Exception as error:  # an answer that makes no sense
                result = f"The lyrics can't be read: {error}"
            try:
                self.found.emit(request, result)
            except RuntimeError:
                pass  # the app was closed

        threading.Thread(target=work, daemon=True).start()

    def show_found(self, request, result: list[Version] | str):
        if request is not self.request:
            return  # another song is playing by now
        self.request = None
        choose = request[3]
        if isinstance(result, str):
            if choose and self.lyrics is not None:
                self.message.emit(result)
                return self.show_lyrics()
            return self.show_note(result, retry=True)
        self.versions = result
        if choose:
            self.choosing = True
        elif self.versions:
            self.use(self.versions[0].lyrics)
        else:
            self.missing.add(self.name())
        self.show_lyrics()

    def use(self, words: Lyrics):
        self.lyrics = self.unsaved[self.path] = words

    # Showing

    def show_note(self, text: str, retry: bool = False):
        self.note.setText(text)
        self.retry.setVisible(retry)
        self.stack.setCurrentIndex(0)
        self.update_buttons()

    def show_lyrics(self):
        self.list.clear()
        if self.choosing:
            self.list_versions()
        elif not self.path:
            self.show_note(
                "Play a song to see its lyrics." if self.online.isChecked() else ABOUT
            )
        elif self.lyrics is None:
            if not self.online.isChecked():
                self.show_note(ABOUT)
            else:
                self.show_note(
                    "No lyrics found.\n\nIf the artist or title is wrong, right-click the song "
                    "and choose “Edit details…”." if self.name() in self.missing
                    else "Looking for lyrics…"
                )
        elif not self.lyrics.lines:
            self.show_note("You chose to show no lyrics for this song.")
        else:
            for line in self.lyrics.lines:
                self.add(line.text or ("♪" if self.lyrics.timed else ""))
            self.stack.setCurrentIndex(1)
            self.update_buttons()
            self.list.scrollToTop()
            self.show_position(self.player.place())

    def add(self, text: str):
        item = QListWidgetItem(text)
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
        self.list.addItem(item)

    def show_position(self, milliseconds: int):
        if self.choosing or not self.lyrics or not self.lyrics.timed or not self.list.count():
            return
        row = self.lyrics.line_at(milliseconds / 1000)
        if row == self.list.currentRow():
            return
        self.list.setAutoScroll(False)  # it is placed below, or not at all
        self.list.setCurrentRow(row)
        if row < 0:
            self.list.clearSelection()
        if not self.reading.isActive():
            if row >= 0:
                self.list.scrollToItem(
                    self.list.item(row), QAbstractItemView.ScrollHint.PositionAtCenter
                )
            else:
                self.list.scrollToTop()

    def update_buttons(self):
        shown = self.stack.currentIndex() == 1 and not self.choosing
        timed = shown and self.lyrics.timed
        self.earlier.setEnabled(timed)
        self.later.setEnabled(timed)
        self.timing.setText(
            f"{self.lyrics.offset:+.1f} s" if timed and self.lyrics.offset
            else "Not timed" if shown and not timed else ""
        )
        self.versions_button.setText("Back" if self.choosing else "Versions")
        self.versions_button.setEnabled(self.choosing or bool(
            self.path and self.online.isChecked() and not self.request
        ))
        self.karaoke.setEnabled(bool(self.lyrics and self.lyrics.lines and self.lyrics.timed))
        self.changed.emit()

    def shift(self, seconds: float):
        if self.lyrics and self.lyrics.timed:
            self.use(replace(self.lyrics, offset=round(self.lyrics.offset + seconds, 1)))
            self.update_buttons()
            self.show_position(self.player.place())

    def click(self, item: QListWidgetItem):
        row = self.list.row(item)
        if self.choosing:
            self.choosing = False
            self.use(self.versions[row].lyrics if row < len(self.versions) else Lyrics())
            self.show_lyrics()
        elif self.lyrics and self.lyrics.timed:
            self.reading.stop()
            seconds = self.lyrics.lines[row].start + self.lyrics.offset
            # Rounded up, or it could land just before the line.
            self.player.seek(max(0, int(seconds * 1000) + 1))
        else:
            self.list.clearSelection()

    # Versions

    def toggle_versions(self):
        if self.choosing:
            self.choosing = False
            self.show_lyrics()
        elif self.versions:
            self.choosing = True
            self.show_lyrics()
        else:
            self.look_up(choose=True)

    def list_versions(self):
        for version in self.versions:
            kind = "word by word" if version.by_word else (
                "line by line" if version.lyrics.timed else "not timed"
            )
            first = next(line.text for line in version.lyrics.lines if line.text)
            self.add(
                f"{version.artist} – {version.title}\n"
                f"{version.album or 'Unknown album'}, {clock(version.seconds)}, {kind}\n“{first}”"
            )
        self.add("Show no lyrics for this song")
        self.stack.setCurrentIndex(1)
        self.list.scrollToTop()
        self.update_buttons()

    # Saving

    def save(self):
        """Saves the lyrics of songs that aren't open, because Windows can't change those."""
        for path, words in list(self.unsaved.items()):
            if path == self.player.path:
                continue
            key = key_of(path)
            try:
                if key:  # otherwise the song is gone
                    lyrics.save(path, words)
                    self.saved.emit(path, key)
            except PermissionError as error:
                if os.name == "nt":
                    continue  # still being closed; the next song tries again
                self.message.emit(f"Could not save lyrics in {Path(path).name}: {error}")
            except Exception as error:  # the song still plays
                self.message.emit(f"Could not save lyrics in {Path(path).name}: {error}")
            del self.unsaved[path]
