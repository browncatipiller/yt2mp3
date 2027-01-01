"""The bar that shows and controls the song being played."""

import os
import time
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtMultimedia import QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSlider, QStyle, QVBoxLayout, QWidget,
)

from yt2mp3 import instrumental
from yt2mp3.audio import create_output
from yt2mp3.metadata import clock, crop, read_track

COVER = 88
REPEATS = ("off", "all", "one")


def wait_until_closed(path: str):
    """Waits until the player has closed a file, which takes longer if it is loading it."""
    end = time.monotonic() + 2
    while time.monotonic() < end:
        try:
            return os.rename(path, path)  # changes nothing; Windows refuses it while open
        except PermissionError:
            # The player closes it in a call that waits for its turn in this thread.
            QCoreApplication.sendPostedEvents(None, QEvent.Type.MetaCall)
            time.sleep(0.005)
        except OSError:
            return  # it is gone


class Slider(QSlider):
    """A slider that jumps to where it is clicked."""

    def mousePressEvent(self, event):
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), round(event.position().x()), self.width()
        )
        self.setValue(value)
        self.sliderMoved.emit(value)
        super().mousePressEvent(event)


class PlayerBar(QWidget):
    previous_clicked = Signal()
    play_clicked = Signal()  # pressed while nothing is loaded
    next_clicked = Signal()
    ended = Signal()  # the song played to its end
    failed = Signal(str)
    changed = Signal()  # the song, its details, playing or paused, or a jump
    unloaded = Signal()  # let go of the file of the song before
    order_changed = Signal()  # shuffle or repeat
    moved = Signal(int)  # the position in milliseconds

    def __init__(self, volume: int = 80):
        super().__init__()
        self.path = ""  # empty when nothing is loaded
        self.gain = 1.0  # evens out the volume of songs
        self.voice = True  # False plays the instrumental of songs that have one
        self.instrumental = ""  # the path of the one that belongs to this song
        self.resume = None  # (position, playing) while switching between the two
        self.switching = False
        self.media = QMediaPlayer(self)
        self.output = create_output(self)
        self.media.setAudioOutput(self.output)
        # Follow the system when headphones are plugged in or removed.
        self.devices = QMediaDevices(self)
        self.devices.audioOutputsChanged.connect(
            lambda: self.output.setDevice(QMediaDevices.defaultAudioOutput())
        )

        self.cover = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(COVER * 16 // 9, COVER)
        self.title = QLabel(textFormat=Qt.TextFormat.PlainText)
        self.details = QLabel(textFormat=Qt.TextFormat.PlainText)
        for label in (self.title, self.details):
            label.setMinimumWidth(1)  # long names must not widen the window
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)

        self.position = Slider(Qt.Orientation.Horizontal, enabled=False)
        self.elapsed, self.total = QLabel("0:00"), QLabel("0:00")
        self.previous = QPushButton("Previous", clicked=lambda: self.previous_clicked.emit())
        self.play_pause = QPushButton("Play", clicked=self.toggle)
        self.next = QPushButton("Next", clicked=lambda: self.next_clicked.emit())
        self.shuffle = QPushButton("Shuffle: off", checkable=True)
        self.shuffle.toggled.connect(self.show_shuffle)
        self.repeat = "off"
        self.repeat_button = QPushButton("Repeat: off", clicked=lambda: self.next_repeat())
        self.volume = Slider(Qt.Orientation.Horizontal, maximum=100)
        self.volume.setFixedWidth(110)
        self.volume.valueChanged.connect(self.set_volume)
        self.volume.setValue(volume)

        seek = QHBoxLayout()
        seek.addWidget(self.elapsed)
        seek.addWidget(self.position, 1)
        seek.addWidget(self.total)
        controls = QHBoxLayout()
        for button in (self.previous, self.play_pause, self.next):
            controls.addWidget(button)
        controls.addStretch()
        controls.addWidget(self.shuffle)
        controls.addWidget(self.repeat_button)
        controls.addStretch()
        controls.addWidget(QLabel("Volume"))
        controls.addWidget(self.volume)
        right = QVBoxLayout()
        right.addWidget(self.title)
        right.addWidget(self.details)
        right.addLayout(seek)
        right.addLayout(controls)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.cover)
        layout.addLayout(right, 1)

        self.position.sliderMoved.connect(self.seek)
        self.media.positionChanged.connect(self.show_position)
        self.media.durationChanged.connect(self.show_duration)
        self.media.playbackStateChanged.connect(self.show_state)
        self.media.mediaStatusChanged.connect(self.check_status)
        self.media.errorOccurred.connect(self.show_error)
        self.clear()

    def play(self, path: str):
        self.path = path
        self.resume = None
        self.instrumental = str(instrumental.of(path) or "")
        self.show_details()
        self.position.setEnabled(True)
        self.media.setSource(QUrl.fromLocalFile(self.source()))
        self.media.play()
        self.unloaded.emit()

    # The instrumental

    def source(self) -> str:
        return self.path if self.voice else self.instrumental or self.path

    def set_voice(self, on: bool):
        if on != self.voice:
            self.voice = on
            if self.instrumental:
                self.switch()

    def find_instrumental(self):
        """Looks again, after one was added or removed."""
        before = self.source()
        self.instrumental = str(instrumental.of(self.path) or "") if self.path else ""
        if self.source() != before:
            self.switch()
        self.changed.emit()

    def switch(self):
        """Goes on in the other file at the same place."""
        resume, self.resume = (self.place(), self.is_playing()), None
        self.switching = True  # Qt still reports about the file from before
        self.resume = resume
        self.media.setSource(QUrl.fromLocalFile(self.source()))
        self.switching = False
        self.check_status(self.media.mediaStatus())

    @contextmanager
    def let_go(self):
        """Closes the file while it is changed or renamed, and then goes on at the same place.

        Windows doesn't allow changes to an open file. If it gets another name, set "path".
        """
        if not self.path:
            yield
            return
        ended = self.media.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
        resume = (0 if ended else self.place(), self.is_playing())
        file = self.source()
        self.switching, self.resume = True, resume
        self.media.stop()
        self.media.setSource(QUrl())
        wait_until_closed(file)
        try:
            yield
        finally:
            self.instrumental = str(instrumental.of(self.path) or "")
            self.media.setSource(QUrl.fromLocalFile(self.source()))
            self.switching = False
            self.check_status(self.media.mediaStatus())

    def place(self) -> int:
        """The position in milliseconds, also while switching."""
        return self.resume[0] if self.resume else self.media.position()

    def is_playing(self) -> bool:
        return self.resume[1] if self.resume else self.media.isPlaying()

    # Playing

    def show_details(self):
        track = read_track(self.path, COVER * 2)
        self.track = track
        self.title.setText(track.title or Path(self.path).stem)
        self.details.setText(" — ".join(filter(None, (track.artist, track.album))))
        pixmap = QPixmap()
        if not track.cover.isNull():
            pixmap = QPixmap.fromImage(crop(track.cover, COVER * 32 // 9, COVER * 2))
            pixmap.setDevicePixelRatio(2)
        self.cover.setPixmap(pixmap)
        self.cover.setVisible(not pixmap.isNull())
        self.changed.emit()

    def replay(self):
        self.media.setPosition(0)
        self.media.play()

    def seek(self, milliseconds: int):
        if self.resume:
            self.resume = (milliseconds, self.resume[1])
        self.media.setPosition(milliseconds)
        self.changed.emit()

    def show_shuffle(self, on: bool):
        self.shuffle.setText(f"Shuffle: {'on' if on else 'off'}")
        self.order_changed.emit()

    def next_repeat(self):
        self.set_repeat(REPEATS[(REPEATS.index(self.repeat) + 1) % len(REPEATS)])

    def set_repeat(self, repeat: str):
        self.repeat = repeat if repeat in REPEATS else "off"
        self.repeat_button.setText(f"Repeat: {self.repeat}")
        self.order_changed.emit()

    def toggle(self):
        if not self.path:
            self.play_clicked.emit()
        elif self.resume:
            self.resume = (self.resume[0], not self.resume[1])
        elif self.media.isPlaying():
            self.media.pause()
        else:
            self.media.play()

    def clear(self):
        """Unloads the song, which also releases the file."""
        self.path = self.instrumental = ""
        self.resume = None
        self.media.stop()
        self.media.setSource(QUrl())
        self.title.setText("Nothing playing")
        self.details.setText("")
        self.cover.hide()
        self.position.setEnabled(False)
        self.show_duration(0)
        self.show_position(0)
        self.changed.emit()
        self.unloaded.emit()

    def chosen_volume(self) -> float:
        # Squared, because hearing isn't linear.
        return (self.volume.value() / 100) ** 2

    def set_volume(self, _percent: int):
        # Never above 1, so a song can't be distorted.
        self.output.setVolume(min(1.0, self.chosen_volume() * self.gain))

    def set_gain(self, gain: float):
        self.gain = gain
        self.set_volume(self.volume.value())

    def show_position(self, milliseconds: int):
        if self.resume:
            return
        self.moved.emit(milliseconds)
        if not self.position.isSliderDown():
            self.position.setValue(milliseconds)
        self.elapsed.setText(clock(milliseconds // 1000))

    def show_duration(self, milliseconds: int):
        if self.resume:
            return
        self.position.setMaximum(milliseconds)
        self.total.setText(clock(milliseconds // 1000))
        self.changed.emit()

    def show_state(self, state):
        if self.resume:
            return
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_pause.setText("Pause" if playing else "Play")
        self.changed.emit()

    def check_status(self, status):
        if self.resume:
            if status == QMediaPlayer.MediaStatus.LoadedMedia and not self.switching:
                (position, playing), self.resume = self.resume, None
                self.media.setPosition(position)
                if playing:
                    self.media.play()
                self.show_duration(self.media.duration())
                self.show_state(self.media.playbackState())
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.ended.emit()

    def show_error(self, _error, text: str):
        self.resume = None
        if self.path:
            self.failed.emit(f"Could not play {Path(self.path).name}: {text}")
