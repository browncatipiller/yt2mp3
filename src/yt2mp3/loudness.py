"""Measures how loud songs are, so they can be played equally loud."""

import json
import os
import re
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal

TARGET = -14.0  # LUFS, what streaming services use
TYPICAL = -10.0  # assumed until a song is measured
LEVEL = re.compile(r"^\s+I:\s+(-?[\d.]+) LUFS", re.MULTILINE)


def key_of(path: str) -> str:
    """Stays the same when a song is renamed; empty if there is no such file."""
    try:
        info = os.stat(path)
    except OSError:
        return ""
    return f"{info.st_size}-{info.st_mtime_ns}"


def gain(level: float | None) -> float:
    """What to multiply the volume by."""
    decibels = TARGET - (TYPICAL if level is None else level)
    return 10 ** (max(-15.0, min(15.0, decibels)) / 20)


class Loudness(QObject):
    """Runs ffmpeg on one song at a time and remembers the results in a file."""

    measured = Signal(str)  # the path

    def __init__(self, file: Path, parent=None):
        super().__init__(parent)
        self.file = file
        self.waiting = []
        self.path = self.key = ""  # being measured
        self.failed = set()
        self.unsaved = False
        try:
            self.levels = {key: float(level) for key, level in json.loads(
                file.read_text("utf-8")).items()}
        except (OSError, ValueError, TypeError, AttributeError):
            self.levels = {}
        self.process = QProcess(self)
        self.process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self.process.finished.connect(lambda code, _: self.finish(code == 0))
        self.process.errorOccurred.connect(
            lambda error: error == QProcess.ProcessError.FailedToStart and self.finish(False)
        )

    def level(self, path: str) -> float | None:
        return self.levels.get(key_of(path))

    def keep(self, old_key: str, path: str):
        """Remembers the level of a song of which only the tags changed."""
        if old_key in self.levels:
            self.levels[key_of(path)] = self.levels[old_key]
            self.unsaved = True

    def measure(self, paths: list[str]):
        """Replaces the songs that are waiting."""
        self.waiting = list(paths)
        self.next()

    def measure_first(self, path: str):
        self.waiting.insert(0, path)
        self.next()

    def next(self):
        while self.waiting and not self.path:
            path = self.waiting.pop(0)
            key = key_of(path)
            if key and key not in self.levels and key not in self.failed:
                self.path, self.key = path, key
                self.process.start(shutil.which("ffmpeg") or "ffmpeg", [
                    "-nostdin", "-hide_banner", "-nostats", "-threads", "1", "-i", path,
                    "-map", "0:a:0", "-af", "ebur128=framelog=quiet", "-f", "null", "-",
                ])
        if not self.path:
            self.save()

    def finish(self, ok: bool):
        if not self.path:
            return  # it was stopped
        output = self.process.readAll().data().decode("utf-8", "replace")
        path, key, self.path = self.path, self.key, ""
        found = LEVEL.findall(output) if ok else []
        if found and float(found[-1]) > -60:  # not silence
            self.levels[key] = float(found[-1])
            self.unsaved = True
            self.measured.emit(path)
        else:
            self.failed.add(key)
        self.next()

    def stop(self):
        """Lets go of the file, because Windows can't change an open one."""
        self.waiting, self.path = [], ""
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self.process.kill()
            self.process.waitForFinished(2000)
        self.save()

    def save(self):
        if not self.unsaved:
            return
        self.unsaved = False
        new = self.file.with_suffix(".tmp")
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(json.dumps(self.levels), "utf-8")
            os.replace(new, self.file)
        except OSError:
            pass  # they are measured again next time
