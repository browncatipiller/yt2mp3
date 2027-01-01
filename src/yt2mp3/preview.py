"""Plays a search result without saving it."""

from tempfile import TemporaryDirectory

from PySide6.QtCore import QProcess, Qt, QUrl, Signal
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from yt2mp3 import system
from yt2mp3.audio import create_output
from yt2mp3.downloader import javascript
from yt2mp3.metadata import clock
from yt2mp3.player import Slider

# A small version is enough to recognise a song, and arrives quickly. Not "worstaudio",
# which could pick a translated soundtrack.
FORMAT = "bestaudio[protocol=https][abr<80]/bestaudio[protocol=https]/bestaudio/best"


class Preview(QWidget):
    """The bar below the results. YouTube refuses Qt's player, so yt-dlp fetches the sound."""

    started = Signal()
    changed = Signal()  # self.video or self.loading
    failed = Signal(str)

    def __init__(self, volume: float):
        super().__init__()
        self.video = ""  # the id of the one that is loading or playing
        self.loading = False
        self.begin = 0  # where to start, in milliseconds
        self.files = {}  # id -> path
        self.process = None
        self.folder = TemporaryDirectory(prefix="yt2mp3-", ignore_cleanup_errors=True)
        self.media = QMediaPlayer(self)
        self.output = create_output(self)
        self.output.setVolume(volume)
        self.media.setAudioOutput(self.output)

        self.title = QLabel(textFormat=Qt.TextFormat.PlainText)
        self.title.setMinimumWidth(1)  # long titles must not widen the window
        self.position = Slider(Qt.Orientation.Horizontal, enabled=False)
        self.time = QLabel()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.title, 1)
        layout.addWidget(self.position, 1)
        layout.addWidget(self.time)

        self.position.sliderMoved.connect(self.media.setPosition)
        self.media.positionChanged.connect(self.show_position)
        self.media.durationChanged.connect(self.position.setMaximum)
        self.media.mediaStatusChanged.connect(self.check_status)
        self.media.errorOccurred.connect(lambda _, text: self.fail(text))
        self.hide()

    def play(self, video: str, url: str, title: str, position: int = 0):
        self.stop()
        self.begin = position
        self.video = video
        self.title.setText(title)
        self.time.setText("Loading…")
        self.show()
        self.started.emit()
        if video in self.files:
            return self.start(self.files[video])
        self.loading = True
        self.changed.emit()
        process = self.process = QProcess(self)
        process.finished.connect(lambda code, _: self.finish(process, code))
        process.errorOccurred.connect(lambda error: self.not_started(process, error))
        program, *prefix = system.worker_command()
        process.start(program, [
            *prefix, "--ignore-config", "--color", "never", "--encoding", "utf-8",
            "--no-playlist", *javascript(), "--format", FORMAT, "--max-filesize", "150M",
            "--paths", self.folder.name, "--output", "%(id)s.%(ext)s",
            "--print", "after_move:%(filepath)s", "--", url,
        ])

    # A process that was stopped may still report something, which no longer counts.

    def finish(self, process, code: int):
        if process is not self.process:
            return
        self.process = None
        output = process.readAllStandardOutput().data().decode("utf-8", "replace").strip()
        errors = process.readAllStandardError().data().decode("utf-8", "replace")
        if output and not code:
            self.files[self.video] = output.splitlines()[-1]
            self.start(self.files[self.video])
        else:
            lines = [line for line in errors.splitlines() if line.startswith("ERROR")]
            self.fail("\n".join(lines) if code else "It is too long.")

    def not_started(self, process, error):
        if process is self.process and error == QProcess.ProcessError.FailedToStart:
            self.process = None
            self.fail(process.errorString())

    def start(self, path: str):
        self.loading = False
        self.position.setEnabled(True)
        self.media.setSource(QUrl.fromLocalFile(path))
        self.media.play()
        self.changed.emit()

    def fail(self, text: str):
        if self.video:
            title = self.title.text()
            self.stop()
            self.failed.emit(f"Could not play {title}: {text}"[:500])

    def stop(self):
        process, self.process = self.process, None
        if process and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(2000)
        self.video, self.loading = "", False
        self.media.stop()
        self.media.setSource(QUrl())
        self.position.setEnabled(False)
        self.hide()
        self.changed.emit()

    def close_files(self):
        self.stop()
        self.files.clear()
        self.folder.cleanup()

    def show_position(self, milliseconds: int):
        if not self.position.isSliderDown():
            self.position.setValue(milliseconds)
        if self.video and not self.loading:
            total = self.media.duration() // 1000
            self.time.setText(f"{clock(milliseconds // 1000)} / {clock(total)}")

    def place(self) -> int:
        return self.begin or self.media.position()

    def check_status(self, status):
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.begin:
            self.media.setPosition(self.begin)
            self.begin = 0
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.stop()
