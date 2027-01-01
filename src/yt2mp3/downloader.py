"""Turns a yt-dlp run into Qt signals."""

import os
import shutil
import signal
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from yt2mp3 import system

# A title may open with tags such as "[4K]" before the artist.
TAGS = r"(\[[^]]*\]\s*|\([^)]*\)\s*)*"
# Without music details from YouTube (marked by a leading tab when present), take
# the artist from an "Artist - Song" title. Otherwise yt-dlp uses the channel name.
GUESS_ARTIST = rf"^(?!\t){TAGS}(?P<artist>[^][()|:\t]{{1,60}}?)\s+[-–—]\s"
# YouTube sometimes lists the same artist twice.
REPEATED = r"^([^,]+)(, \1)+$"
# Matched against "artist<newline>title": sets the artist to put in the filename,
# unless the title already starts with the (first) artist. Channel names are left out.
CREDIT = rf"(?i)^(?P<credit>(?P<lead>[^\n,]+)(,[^\n]*)?)\n(?!{TAGS}(?P=lead)(?!\w))"

# With --print, yt-dlp is silent except for these tab-separated events on stdout
# and any warnings or errors on stderr.
OPTIONS = [
    "--ignore-config", "--color", "never", "--encoding", "utf-8",
    "--replace-in-metadata", "artist", REPEATED, r"\1",
    "--parse-metadata", "%(artist&\t|)s%(title)s:" + GUESS_ARTIST,
    "--parse-metadata", "%(artist|)s\n%(title)s:" + CREDIT,
    "--embed-metadata", "--embed-thumbnail", "--convert-thumbnails", "jpg",
    "--progress", "--newline",
    "--progress-template", "download:progress\t%(progress._percent|0)d",
    "--print", "before_dl:video\t%(playlist_index&{} of |)s%(n_entries&{}: |)s%(title)s",
    "--print", "post_process:converting\t%(id)s",
    "--print", "after_move:saved\t%(filepath)s",
]
AUDIO = [
    "--format", "bestaudio/best",
    "--extract-audio", "--audio-format", "mp3", "--audio-quality", "320K",
]
# The best resolution, frame rate and HDR always win. Between equals, "vext" and
# "proto" favour AV1 and H.264 over VP9, which many players can't handle in an MP4.
# Streams are only repackaged, never re-encoded.
VIDEO = [
    "--format", "bestvideo*+bestaudio/best",
    "--format-sort", "res,fps,hdr:12,vext,proto",
    "--merge-output-format", "mp4", "--remux-video", "mp4",
]
SINGLE = ["--no-playlist", "--playlist-items", "1"]
PLAYLIST = ["--yes-playlist"]
NAME = "%(credit&{} - |).90B%(title).140B.%(ext)s"


def deno_path() -> str | None:
    """The JavaScript engine yt-dlp needs for YouTube, bundled or from the venv."""
    name = "deno.exe" if system.WINDOWS else "deno"
    folder = sys._MEIPASS if system.FROZEN else Path(sys.executable).parent
    own = Path(folder) / name
    return str(own) if own.is_file() else shutil.which("deno")


def javascript() -> list[str]:
    deno = deno_path()
    return ["--js-runtimes", f"deno:{deno}"] if deno else []


def arguments(urls: list[str], folder: str, workspace: str, *, playlist=False, video=False,
              number: int | None = None) -> list[str]:
    name, extra = NAME, []
    if number is not None:
        name = "%(autonumber)03d - " + NAME
        extra += ["--autonumber-start", str(number)]
    return [
        *OPTIONS, *(VIDEO if video else AUDIO), *(PLAYLIST if playlist else SINGLE),
        *extra, *javascript(), "--output", name,
        "--paths", folder, "--paths", f"temp:{workspace}",
        "--", *urls,
    ]


class Downloader(QObject):
    video = Signal(str)
    progress = Signal(int)
    converting = Signal()
    saved = Signal(str)
    message = Signal(str)
    finished = Signal(bool)  # True if everything succeeded

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = QProcess(self)
        if not system.WINDOWS:
            # Otherwise yt-dlp could inherit "ignore Ctrl+C", which cancel() uses.
            self.process.setUnixProcessParameters(
                QProcess.UnixProcessFlag.ResetSignalHandlers
            )
        self.process.readyReadStandardOutput.connect(self._read_events)
        self.process.readyReadStandardError.connect(self._read_messages)
        self.process.finished.connect(lambda code, _: self._finish(code == 0))
        self.process.errorOccurred.connect(self._on_error)
        self.kill_timer = QTimer(self, singleShot=True, interval=5000)
        self.kill_timer.timeout.connect(self.process.kill)

    @property
    def running(self) -> bool:
        return self.process.state() != QProcess.ProcessState.NotRunning

    def start(self, urls: list[str], folder: str, **options):
        # Work in a temporary folder so only finished files reach the user's.
        self.workspace = TemporaryDirectory(prefix="yt2mp3-", ignore_cleanup_errors=True)
        program, *prefix = system.worker_command()
        self.process.start(
            program, [*prefix, *arguments(urls, folder, self.workspace.name, **options)]
        )

    def cancel(self):
        """Stops yt-dlp together with any ffmpeg it started."""
        if pid := self.process.processId():
            if system.WINDOWS:
                system.run_hidden(["taskkill", "/T", "/F", "/PID", str(pid)])
            else:
                os.kill(pid, signal.SIGINT)
            self.kill_timer.start()

    def stop(self):
        """Cancels and waits, for when the app closes."""
        self.cancel()
        if not self.process.waitForFinished(5000):
            self.process.kill()
            self.process.waitForFinished(1000)

    def _read_events(self):
        while self.process.canReadLine():
            line = self.process.readLine().data().decode("utf-8", "replace")
            self.handle(line.rstrip("\r\n"))

    def handle(self, line: str):
        match line.split("\t", 1):
            case ["progress", percent]:
                self.progress.emit(int(percent))
            case ["video", title]:
                self.video.emit(title)
            case ["converting", _]:
                self.converting.emit()
            case ["saved", path]:
                self.saved.emit(path)

    def _read_messages(self):
        text = self.process.readAllStandardError().data().decode("utf-8", "replace")
        if text.strip():
            self.message.emit(text.strip())

    def _on_error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.message.emit(f"Could not start yt-dlp: {self.process.errorString()}")
            self._finish(False)

    def _finish(self, ok: bool):
        self.kill_timer.stop()
        self.workspace.cleanup()
        self.finished.emit(ok)
