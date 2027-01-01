"""The window that shows a song's waveform and cuts parts out of it."""

import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollBar,
    QVBoxLayout, QWidget,
)

from yt2mp3 import instrumental, trim
from yt2mp3.audio import create_output
from yt2mp3.metadata import clock
from yt2mp3.style import avoid_leaking_controls

RULER = 22  # pixels
GRAB = 6  # how close to an edge the mouse has to be, in pixels
SHORTEST_VIEW = 2.0  # seconds
SHORTEST_CUT = 0.1
LEAD = 3.0  # seconds to hear on each side of a cut
RED = QColor(225, 60, 50)
BLUE = QColor(70, 130, 210)


def precise(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths // 10 % 60:02}.{tenths % 10}"


class Waveform(QWidget):
    """Shows the sound. Dragging marks a part to cut, clicking moves the playhead."""

    changed = Signal()  # the cuts, or which one is selected
    clicked = Signal(float)
    view_changed = Signal()

    def __init__(self):
        super().__init__(mouseTracking=True)
        self.setMinimumSize(500, 200)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.peaks = None
        self.duration = 0.0
        self.start, self.span = 0.0, 1.0  # the visible part
        self.cuts = []  # [start, end] lists, in order and never overlapping
        self.selected = None  # one of the cuts
        self.playhead = 0.0
        self.pressed = None  # where the mouse went down, in seconds
        self.moving = None  # (cut, the end that stays put) while dragging
        self.picture, self.picture_key = None, None

    def show_peaks(self, peaks):
        self.peaks = peaks
        self.duration = self.span = len(peaks) / trim.PEAKS_PER_SECOND
        self.view_changed.emit()
        self.update()

    # Position

    def to_x(self, seconds: float) -> float:
        return (seconds - self.start) / self.span * self.width()

    def to_seconds(self, x: float) -> float:
        return min(max(self.start + x / self.width() * self.span, 0), self.duration)

    def set_view(self, start: float, span: float):
        self.span = min(max(span, SHORTEST_VIEW), self.duration)
        self.start = min(max(start, 0), self.duration - self.span)
        self.view_changed.emit()
        self.update()

    def zoom(self, factor: float, x: float | None = None):
        """Zooms around the mouse, an edge of the selected cut, or the playhead."""
        if not self.peaks:
            return
        if x is None:
            middle = self.start + self.span / 2
            points = self.selected or [self.playhead]
            point = min(points, key=lambda seconds: abs(seconds - middle))
            if not self.start <= point <= self.start + self.span:
                point = middle
            share = 0.5
        else:
            point, share = self.to_seconds(x), x / self.width()
        span = min(max(self.span / factor, SHORTEST_VIEW), self.duration)
        self.set_view(point - span * share, span)

    def move_playhead(self, seconds: float, follow: bool = False):
        self.playhead = seconds
        if follow and not self.start <= seconds <= self.start + self.span:
            self.set_view(seconds - self.span * 0.05, self.span)
        self.update()

    # Cuts

    def edge_at(self, x: float):
        """The cut whose edge is at x, and its other end."""
        near = [
            (abs(self.to_x(cut[i]) - x), cut is not self.selected, n, i)
            for n, cut in enumerate(self.cuts) for i in (0, 1)
        ]
        if near and min(near)[0] <= GRAB:
            _, _, n, i = min(near)
            return self.cuts[n], self.cuts[n][1 - i]
        return None

    def cut_at(self, seconds: float):
        return next((cut for cut in self.cuts if cut[0] <= seconds <= cut[1]), None)

    def add_cut(self, start: float, end: float):
        self.selected = [start, end]
        self.cuts.append(self.selected)
        self.tidy()

    def remove_selected(self):
        if self.selected in self.cuts:
            self.cuts.remove(self.selected)
        self.selected = None
        self.tidy()

    def tidy(self):
        """Joins overlapping cuts and drops tiny ones."""
        middle = sum(self.selected) / 2 if self.selected else -1
        long_enough = [cut for cut in self.cuts if cut[1] - cut[0] >= SHORTEST_CUT]
        self.cuts = [list(cut) for cut in trim.merged(long_enough)]
        self.selected = self.cut_at(middle)
        self.changed.emit()
        self.update()

    # Mouse

    def mousePressEvent(self, event):
        if not self.peaks or event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        self.pressed = self.to_seconds(x)
        self.moving = self.edge_at(x)
        if self.moving:
            self.selected = self.moving[0]
            self.changed.emit()
            self.update()

    def mouseMoveEvent(self, event):
        x = event.position().x()
        if self.pressed is None:
            over = self.peaks and self.edge_at(x)
            shape = Qt.CursorShape.SplitHCursor if over else Qt.CursorShape.IBeamCursor
            return self.setCursor(shape)
        if not self.moving:
            if abs(x - self.to_x(self.pressed)) < 4:
                return
            self.selected = [self.pressed, self.pressed]
            self.cuts.append(self.selected)
            self.moving = (self.selected, self.pressed)
        cut, fixed = self.moving
        # A few pixels from the start or end of the song means all the way.
        point = self.to_seconds(x)
        reach = GRAB / self.width() * self.span
        if point < reach:
            point = 0.0
        elif point > self.duration - reach:
            point = self.duration
        cut[:] = sorted((fixed, point))
        self.changed.emit()
        self.update()

    def mouseReleaseEvent(self, event):
        if self.pressed is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self.moving:
            self.tidy()
        else:
            self.selected = self.cut_at(self.pressed)
            self.changed.emit()
            self.clicked.emit(self.pressed)
        self.pressed = self.moving = None

    def wheelEvent(self, event):
        if not self.peaks:
            return
        pixels, angle = event.pixelDelta(), event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.002 ** (angle.y() or angle.x()), event.position().x())
        else:
            moved = (pixels.x() or pixels.y()) or (angle.x() or angle.y()) / 2
            self.set_view(self.start - moved / self.width() * self.span, self.span)
        event.accept()

    # Drawing

    def paintEvent(self, _event):
        painter = QPainter(self)
        key = (self.start, self.span, self.size(), self.palette().cacheKey(),
               self.devicePixelRatio(), self.peaks is None)
        if key != self.picture_key:
            self.picture, self.picture_key = self.draw_sound(), key
        painter.drawPixmap(0, 0, self.picture)
        height = self.height() - RULER
        for cut in self.cuts:
            left, right = self.to_x(cut[0]), self.to_x(cut[1])
            shade = QColor(RED)
            shade.setAlpha(110 if cut is self.selected else 60)
            painter.fillRect(QRectF(left, RULER, right - left, height), shade)
            for x in (left, right):
                painter.fillRect(QRectF(x - 1, RULER, 2, height), RED)
        if self.peaks:
            painter.fillRect(
                QRectF(self.to_x(self.playhead) - 0.5, 0, 1.5, self.height()),
                self.palette().text().color(),
            )

    def draw_sound(self) -> QPixmap:
        """The part that stays the same while playing and dragging."""
        ratio = self.devicePixelRatio()
        picture = QPixmap(self.size() * ratio)
        picture.setDevicePixelRatio(ratio)
        colors = self.palette()
        picture.fill(colors.base().color())
        painter = QPainter(picture)
        if not self.peaks:
            painter.setPen(colors.placeholderText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Reading the song…")
            painter.end()
            return picture
        middle, half = (self.height() + RULER) / 2, (self.height() - RULER) / 2 - 4
        per_pixel = self.span * trim.PEAKS_PER_SECOND / self.width()
        first = self.start * trim.PEAKS_PER_SECOND
        for x in range(self.width()):
            begin = int(first + x * per_pixel)
            part = self.peaks[begin:max(int(first + (x + 1) * per_pixel), begin + 1)]
            tall = max(max(part, default=0) / 32768 * half, 0.5)
            painter.fillRect(QRectF(x, middle - tall, 1, tall * 2), BLUE)
        painter.setPen(colors.placeholderText().color())
        steps = (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200, 3600)
        step = next((s for s in steps if s / self.span * self.width() >= 70), steps[-1])
        tick = int(self.start / step)
        while (seconds := tick * step) <= self.start + self.span:
            x = self.to_x(seconds)
            painter.drawLine(QPointF(x, RULER - 6), QPointF(x, RULER))
            text = precise(seconds) if step < 1 else clock(seconds)
            painter.drawText(QPointF(x + 4, RULER - 7), text)
            tick += 1
        painter.end()
        return picture


class Editor(QDialog):
    worked = Signal(object, object, object)  # what to call, the result, the error

    def __init__(self, path: str, volume: float = 1.0, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Trim {Path(path).stem}")
        self.resize(900, 420)
        self.path = path
        self.thread = None
        self.saving = False
        self.problem = ""  # what else went wrong, although the song was trimmed
        self.preview = None  # the ranges being previewed
        self.folder = tempfile.TemporaryDirectory(prefix="yt2mp3-", ignore_cleanup_errors=True)
        self.previews = 0

        self.wave = Waveform()
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.hint = QLabel("Drag across the part to cut out. Drag its edges to adjust it.")
        self.length = QLabel()
        self.play_button = self.push("Play", self.toggle)
        self.preview_button = self.push("Preview cut", self.play_preview)
        self.remove_button = self.push("Keep this part", self.wave.remove_selected)
        self.zoom_out = self.push("Zoom out", lambda: self.wave.zoom(1 / 2))
        self.zoom_in = self.push("Zoom in", lambda: self.wave.zoom(2))
        self.smooth = QCheckBox("Smooth join")
        self.smooth.setToolTip(
            "Fades from one side of the cut to the other. The song is encoded again."
        )
        self.cancel_button = self.push("Cancel", self.reject)
        self.save_button = self.push("Save", self.save)
        self.save_button.setDefault(True)

        top = QHBoxLayout()
        top.addWidget(self.hint)
        top.addStretch()
        top.addWidget(self.length)
        tools = QHBoxLayout()
        for button in (self.play_button, self.preview_button, self.remove_button):
            tools.addWidget(button)
        tools.addStretch()
        tools.addWidget(self.zoom_out)
        tools.addWidget(self.zoom_in)
        bottom = QHBoxLayout()
        bottom.addWidget(self.smooth)
        bottom.addStretch()
        bottom.addWidget(self.cancel_button)
        bottom.addWidget(self.save_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.wave, 1)
        layout.addWidget(self.scroll)
        layout.addLayout(tools)
        layout.addLayout(bottom)
        avoid_leaking_controls(self)

        self.media = QMediaPlayer(self)
        self.output = create_output(self)
        self.output.setVolume(volume)
        self.media.setAudioOutput(self.output)
        self.media.positionChanged.connect(self.show_position)
        self.media.playbackStateChanged.connect(self.show_state)

        self.wave.changed.connect(self.update_controls)
        self.wave.clicked.connect(self.seek)
        self.wave.view_changed.connect(self.show_view)
        self.scroll.valueChanged.connect(self.scroll_view)
        self.worked.connect(self.show_result)
        self.finished.connect(self.clean_up)
        QShortcut(Qt.Key.Key_Space, self, self.toggle)
        for key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            QShortcut(key, self, self.wave.remove_selected)
        QShortcut(QKeySequence(QKeySequence.StandardKey.ZoomIn), self, self.zoom_in.click)
        QShortcut(QKeySequence(QKeySequence.StandardKey.ZoomOut), self, self.zoom_out.click)
        self.show_view()
        self.update_controls()
        self.run(lambda: trim.read_peaks(path), self.show_peaks)

    def push(self, text: str, action) -> QPushButton:
        # Without focus, the space bar always means play.
        button = QPushButton(text, autoDefault=False, focusPolicy=Qt.FocusPolicy.NoFocus)
        button.clicked.connect(lambda: action())
        return button

    # Work in the background

    def run(self, work, done):
        def target():
            try:
                result, error = work(), None
            except Exception as problem:  # shown to the user
                result, error = None, problem
            self.worked.emit(done, result, error)

        self.thread = threading.Thread(target=target)
        self.thread.start()
        self.update_controls()

    def show_result(self, done, result, error):
        self.thread.join()
        self.thread = None
        failed_to_open = error and not self.wave.peaks
        self.saving = False
        self.update_controls()
        if error:
            QMessageBox.warning(self, "yt2mp3", f"{error}")
            if failed_to_open:
                self.reject()
        else:
            done(result)

    def show_peaks(self, peaks):
        self.wave.show_peaks(peaks)
        self.update_controls()

    # State

    def ranges(self) -> list[tuple]:
        return trim.kept_ranges(self.wave.cuts, self.wave.duration)

    def update_controls(self):
        ready = bool(self.wave.peaks) and self.thread is None
        removed = sum(end - start for start, end in trim.merged(self.wave.cuts))
        left = self.wave.duration - removed
        self.wave.setEnabled(not self.saving)
        self.play_button.setEnabled(ready)
        self.preview_button.setEnabled(ready and bool(self.wave.cuts) and left >= 1)
        self.remove_button.setEnabled(ready and self.wave.selected is not None)
        self.smooth.setEnabled(not self.saving)
        self.cancel_button.setEnabled(not self.saving)
        self.save_button.setEnabled(ready and bool(self.wave.cuts) and left >= 1)
        if self.saving:
            self.length.setText("Saving…")
        elif not self.wave.peaks:
            self.length.setText("")
        elif not self.wave.cuts:
            self.length.setText(f"Length {precise(self.wave.duration)}")
        else:
            text = f"New length {precise(left)}, was {precise(self.wave.duration)}"
            if self.wave.selected:
                start, end = self.wave.selected
                text = f"Cutting {precise(start)} to {precise(end)}.  {text}"
            self.length.setText(text)

    def show_view(self):
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, round((self.wave.duration - self.wave.span) * 1000))
        self.scroll.setPageStep(round(self.wave.span * 1000))
        self.scroll.setSingleStep(round(self.wave.span * 100))
        self.scroll.setValue(round(self.wave.start * 1000))
        self.scroll.blockSignals(False)
        zoomed = self.wave.span < self.wave.duration
        self.scroll.setEnabled(zoomed)
        self.zoom_out.setEnabled(zoomed)
        self.zoom_in.setEnabled(self.wave.span > SHORTEST_VIEW)

    def scroll_view(self, milliseconds: int):
        self.wave.set_view(milliseconds / 1000, self.wave.span)

    # Playback

    def load(self, path: str, ranges=None):
        self.preview = ranges
        self.media.setSource(QUrl.fromLocalFile(path))

    def toggle(self):
        if not self.play_button.isEnabled():
            return
        if self.media.isPlaying():
            self.media.pause()
            return
        if self.preview or self.media.source().isEmpty():
            position = self.wave.playhead
            self.load(self.path)
            self.media.setPosition(round(position * 1000))
        self.media.play()

    def seek(self, seconds: float):
        playing = self.media.isPlaying()
        if self.preview or self.media.source().isEmpty():
            self.load(self.path)
        self.media.setPosition(round(seconds * 1000))
        self.wave.move_playhead(seconds)
        if playing:
            self.media.play()

    def play_preview(self):
        """Plays the song around the selected cut the way it will be saved."""
        cut = self.wave.selected or min(
            self.wave.cuts, key=lambda cut: abs(cut[0] - self.wave.playhead)
        )
        around = []
        for start, end in self.ranges():
            if end == cut[0]:
                around.append((max(start, end - LEAD), end))
            elif start == cut[1]:
                around.append((start, min(end, start + LEAD, self.wave.duration)))
        self.media.stop()
        self.media.setSource(QUrl())
        self.previews += 1  # a new name, because the player may still hold the last file
        target = str(Path(self.folder.name) / f"preview{self.previews}.mp3")
        smooth = self.smooth.isChecked()

        def play(_):
            self.load(target, around)
            self.media.play()

        self.run(lambda: trim.render(self.path, target, around, smooth), play)

    def show_position(self, milliseconds: int):
        if self.media.source().isEmpty():
            return
        seconds = milliseconds / 1000
        if self.preview:
            for start, end in self.preview:
                if seconds <= end - start or (start, end) == self.preview[-1]:
                    seconds = min(start + seconds, end)
                    break
                seconds -= end - start
        self.wave.move_playhead(seconds, follow=self.media.isPlaying())

    def show_state(self, state):
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        self.play_button.setText("Pause" if playing else "Play")

    # Closing

    def save(self):
        self.media.stop()
        self.media.setSource(QUrl())  # Windows can't replace an open file
        cuts = [tuple(cut) for cut in self.wave.cuts]
        duration, smooth = self.wave.duration, self.smooth.isChecked()
        self.saving = True
        self.run(
            lambda: self.trim_files(cuts, duration, smooth), lambda _: self.accept()
        )

    def trim_files(self, cuts: list, duration: float, smooth: bool):
        trim.save(self.path, cuts, duration, smooth)
        try:
            instrumental.follow_trim(self.path, cuts, duration, smooth)
        except Exception as error:  # the song itself is fine
            self.problem = f"The instrumental could not be trimmed, so it was removed: {error}"

    def reject(self):
        if not self.saving:
            super().reject()

    def clean_up(self):
        self.media.stop()
        self.media.setSource(QUrl())
        if self.thread:
            self.worked.disconnect(self.show_result)
            self.thread.join()
            self.thread = None
        self.folder.cleanup()
