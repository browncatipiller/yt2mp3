"""Full-screen lyrics to sing along with."""

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QImage, QPainter, QPixmap, QTextLayout, QTextOption,
)
from PySide6.QtWidgets import QWidget

from yt2mp3 import system
from yt2mp3.lyrics import Line, song_name
from yt2mp3.lyricspanel import STEP, LyricsPanel
from yt2mp3.metadata import crop
from yt2mp3.player import PlayerBar

SUNG = QColor("#ffd75e")
CURRENT = QColor("white")
OTHER = QColor(255, 255, 255, 95)
LAST_WORD = 1.0  # seconds, because only the start of a word is known
COUNTDOWN = 3  # seconds of dots before the singing starts
JUMP = 5000  # milliseconds
HELP = "Space  pause      ← →  5 seconds      ↑ ↓  lyrics sooner or later      Esc  close"
VOICE = "V  voice on or off      "


def sung(line: Line, following: float, seconds: float) -> float:
    """How many letters of a line have been sung, with a fraction for the current one."""
    if not line.words:
        return len(line.text) if seconds >= line.start else 0
    done = 0.0
    ends = [*line.words[1:], (min(following, line.words[-1][0] + LAST_WORD), len(line.text))]
    for (start, at), (end, until) in zip(line.words, ends):
        if seconds < start:
            break
        part = min(1.0, (seconds - start) / (end - start)) if end > start else 1.0
        done = at + (until - at) * part
    return done


class Clock:
    """The position in the song. The player tells it only a few times per second."""

    def __init__(self, player: PlayerBar):
        self.player = player
        self.position, self.moment = player.place() / 1000, time.monotonic()
        player.moved.connect(self.correct)
        player.media.playingChanged.connect(lambda _: self.set(player.place() / 1000))

    def set(self, seconds: float):
        self.position, self.moment = seconds, time.monotonic()

    def now(self) -> float:
        passed = time.monotonic() - self.moment if self.player.is_playing() else 0
        return self.position + min(passed, 1.0)  # the player may be stuck

    def correct(self, milliseconds: int):
        expected, told = self.now(), milliseconds / 1000
        # Small differences are taken away bit by bit, so the words don't jerk.
        small = self.player.is_playing() and abs(told - expected) < 0.25
        self.set(expected + (told - expected) * 0.1 if small else told)


class Karaoke(QWidget):
    voice_changed = Signal(bool)

    def __init__(self, panel: LyricsPanel, parent: QWidget):
        super().__init__(parent, Qt.WindowType.Window)
        self.setWindowTitle("Karaoke")
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMouseTracking(True)
        self.setMinimumSize(480, 320)
        self.resize(960, 600)
        self.panel, self.player = panel, panel.player
        self.clock = Clock(self.player)
        self.voice = False  # sing along with the singer if there is an instrumental too
        self.layouts = []  # one per line
        self.tops = []  # where each is, from the top of the first
        self.scroll = None  # what is in the middle of the screen; None moves there at once
        self.pictures = {}  # (line, colour) -> the drawn text, for the lines around this one
        self.drawn = 0.0  # when the last frame was
        self.back = QPixmap()
        self.frames = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self.frames.timeout.connect(self.next_frame)
        self.idle = QTimer(self, singleShot=True, interval=2500)
        self.idle.timeout.connect(self.hide_help)
        self.awake = system.KeepAwake()
        panel.changed.connect(self.show_song)
        self.player.media.playingChanged.connect(lambda _: self.run())
        self.player.moved.connect(
            lambda _: self.isVisible() and self.frames.start()  # it stops when all is still
        )

    def open(self):
        self.setScreen(self.parentWidget().screen())
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        self.player.set_voice(self.voice)
        self.clock.set(self.player.place() / 1000)
        self.show_song()
        self.show_help()
        self.run()

    def hideEvent(self, event):
        self.frames.stop()
        self.idle.stop()
        self.unsetCursor()
        self.awake.stop()
        self.player.set_voice(True)
        super().hideEvent(event)

    def run(self):
        """Only draws all the time while something moves."""
        if self.isVisible() and self.player.is_playing():
            self.frames.start()
            self.awake.start()
        else:
            self.awake.stop()
            self.update()

    def next_frame(self):
        """Redraws only what changes, because a whole screen is a lot of work."""
        still = self.settled()
        if still and not self.player.is_playing():
            self.frames.stop()
            self.update()
        elif not still:
            self.update()
        elif self.layouts:
            now, lyrics = self.clock.now(), self.panel.lyrics
            row = lyrics.line_at(now)
            if row >= 0 and lyrics.lines[row].text:
                height = self.layouts[row].boundingRect().height()
                self.update(0, round(self.height() * 0.47 - height / 2) - 2,
                            self.width(), round(height) + 4)
            elif lyrics.lines[row + 1:] and (
                lyrics.lines[row + 1].start + lyrics.offset - now <= COUNTDOWN + 0.1
            ):
                self.update()

    # Contents

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_song()

    def show_song(self):
        """Prepares the text and the background."""
        if not self.isVisible():
            return
        self.layouts, self.tops, self.scroll = [], [], None
        self.pictures.clear()
        lyrics = self.panel.lyrics
        if lyrics and lyrics.timed:
            top = 0.0
            for line in lyrics.lines:
                layout = self.lay_out(line.text or "♪", self.height() / 13, bold=True)
                self.layouts.append(layout)
                self.tops.append(top)
                top += layout.boundingRect().height() + self.height() / 28
        self.back = self.background()
        self.update()

    def lay_out(self, text: str, size: float, bold: bool = False) -> QTextLayout:
        font = QFont(self.font())
        font.setPixelSize(max(12, round(size)))
        font.setBold(bold)
        layout = QTextLayout(text, font)
        layout.setTextOption(QTextOption(Qt.AlignmentFlag.AlignHCenter))
        layout.setCacheEnabled(True)
        layout.beginLayout()
        height = 0.0
        while (row := layout.createLine()).isValid():
            row.setLineWidth(self.width() * 0.88)
            row.setPosition(QPointF(0, height))
            height += row.height()
        layout.endLayout()
        return layout

    def background(self) -> QPixmap:
        """The cover, very blurred and dark."""
        ratio = self.devicePixelRatio()
        size = self.size() * ratio
        image = QImage(size, QImage.Format.Format_RGB32)
        image.fill(QColor("#101014"))
        cover = self.player.track.cover if self.player.path else QImage()
        if not cover.isNull():
            smooth = Qt.TransformationMode.SmoothTransformation
            tiny = crop(cover, 16, 9).scaled(8, 5, mode=smooth)
            soft = tiny.scaled(64, 40, mode=smooth)
            painter = QPainter(image)
            painter.setOpacity(0.32)
            painter.drawImage(image.rect(), soft.scaled(size, mode=smooth))
            painter.end()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        return pixmap

    # Drawing

    def middle(self, row: int) -> float:
        row = max(row, 0)
        return self.tops[row] + self.layouts[row].boundingRect().height() / 2

    def settled(self) -> bool:
        if not self.layouts or self.scroll is None:
            return True
        row = self.panel.lyrics.line_at(self.clock.now())
        return abs(self.scroll - self.middle(row)) < 1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self.back)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = self.height() / 34
        name = " – ".join(filter(None, song_name(*self.panel.name()))) if self.player.path else ""
        if self.player.instrumental and not self.player.voice:
            name += " (instrumental)"
        if self.layouts:
            self.draw_lyrics(painter, self.clock.now(), event.rect())
        else:
            untimed = self.panel.lyrics and self.panel.lyrics.lines
            text = "These lyrics have no timing." if untimed else self.panel.note.text()
            self.draw_text(painter, text, small * 1.4, self.height() * 0.42, CURRENT)
        if event.rect().top() < self.height() * 0.09:
            self.draw_text(painter, name, small, self.height() * 0.035, OTHER)
        if self.idle.isActive() and event.rect().bottom() > self.height() * 0.92:
            help = VOICE + HELP if self.player.instrumental else HELP
            self.draw_text(painter, help, small * 0.8, self.height() * 0.94, CURRENT)

    def draw_text(self, painter, text: str, size: float, top: float, color: QColor):
        for part in text.split("\n"):
            layout = self.lay_out(part, size)
            painter.setPen(color)
            layout.draw(painter, QPointF(self.width() * 0.06, top))
            top += layout.boundingRect().height()

    def draw_lyrics(self, painter, now: float, area):
        lyrics = self.panel.lyrics
        lines, row = lyrics.lines, lyrics.line_at(now)
        now -= lyrics.offset
        goal = self.middle(row)
        moment = time.monotonic()
        passed, self.drawn = moment - self.drawn, moment
        if self.scroll is None or abs(goal - self.scroll) < 1:
            self.scroll = goal
        else:
            self.scroll += (goal - self.scroll) * (1 - math.exp(-9 * min(passed, 0.05)))
        left, shift = self.width() * 0.06, self.height() * 0.47 - self.scroll
        painter.save()
        # Not over the name of the song and the help.
        painter.setClipRect(QRectF(
            0, self.height() * 0.09, self.width(), self.height() * 0.83
        ))
        following = lines[row + 1].start if row + 1 < len(lines) else math.inf
        waiting = row < 0 or not lines[row].text
        for i, (layout, top) in enumerate(zip(self.layouts, self.tops)):
            top += shift
            if top > area.bottom() or top + layout.boundingRect().height() < area.top():
                continue
            if i == row and waiting and following - now <= COUNTDOWN:
                continue  # the dots go here
            place = QPointF(left, top)
            # Lines fade out before they reach the name of the song or the help.
            edge = min(top - self.height() * 0.09,
                       self.height() * 0.92 - top - layout.boundingRect().height())
            painter.setOpacity(1 if i == row else max(0.0, min(1.0, edge / self.height() * 12)))
            painter.drawPixmap(place, self.picture(i, CURRENT if i == row else OTHER))
            if i == row and lines[row].text:
                self.draw_sung(painter, i, place, sung(lines[row], following, now))
        painter.setOpacity(1)
        if waiting and following - now <= COUNTDOWN:
            size = self.height() / 60
            center = self.middle(row) + shift - (self.height() / 9 if row < 0 else 0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(SUNG)
            count = math.ceil(following - now)
            for i in range(count):
                x = self.width() / 2 + (i - (count - 1) / 2) * size * 4
                painter.drawEllipse(QPointF(x, center), size, size)
        painter.restore()
        for key in [key for key in self.pictures if abs(key[0] - row) > 15]:
            del self.pictures[key]

    def picture(self, i: int, color: QColor) -> QPixmap:
        """A line drawn in one colour. Drawing text again for each frame is slow."""
        key = i, color.rgba()
        if key not in self.pictures:
            ratio, layout = self.devicePixelRatio(), self.layouts[i]
            pixmap = QPixmap(
                math.ceil(self.width() * 0.88 * ratio),
                math.ceil(layout.boundingRect().height() * ratio),
            )
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setPen(color)
            layout.draw(painter, QPointF(0, 0))
            painter.end()
            self.pictures[key] = pixmap
        return self.pictures[key]

    def draw_sung(self, painter, i: int, place: QPointF, letters: float):
        """Draws the line again in another colour, as far as it was sung."""
        layout, picture = self.layouts[i], self.picture(i, SUNG)
        ratio = picture.devicePixelRatio()
        for number in range(layout.lineCount()):
            row = layout.lineAt(number)
            start, end = row.textStart(), row.textStart() + row.textLength()
            if letters <= start:
                break
            upto = min(letters, end)
            whole = int(upto)
            edge = position_of(row, whole)
            if upto > whole:
                edge += (position_of(row, whole + 1) - edge) * (upto - whole)
            begin = position_of(row, start)  # on the right in Arabic or Hebrew
            area = QRectF(min(begin, edge), row.y(), abs(edge - begin), row.height())
            source = QRectF(area.topLeft() * ratio, area.size() * ratio)
            painter.drawPixmap(area.translated(place), picture, source)

    # Mouse and keys

    def show_help(self):
        self.idle.start()
        self.unsetCursor()
        self.update()

    def hide_help(self):
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.update()

    def mouseMoveEvent(self, event):
        self.show_help()

    def keyPressEvent(self, event):
        key, media = event.key(), self.player.media
        if key == Qt.Key.Key_Escape:
            self.close()
        elif key == Qt.Key.Key_Space:
            self.player.toggle()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.player.path:
            jump = JUMP if key == Qt.Key.Key_Right else -JUMP
            self.player.seek(max(0, min(media.duration() - 1000, self.player.place() + jump)))
        elif key == Qt.Key.Key_V and self.player.instrumental:
            self.voice = not self.voice
            self.player.set_voice(self.voice)
            self.voice_changed.emit(self.voice)
            self.update()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.panel.shift(-STEP if key == Qt.Key.Key_Up else STEP)
        else:
            super().keyPressEvent(event)


def position_of(row, letter: int) -> float:
    x = row.cursorToX(letter)
    return x[0] if isinstance(x, tuple) else x
