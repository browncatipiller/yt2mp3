"""Differences between operating systems, and between source and installed runs."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)  # True in the installed app

# Keeps Windows from opening a console window for a program.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if WINDOWS else 0

FFMPEG_URL = "https://www.ffmpeg.org/download.html"


def data_dir() -> Path:
    """Where this app keeps its own files."""
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
    elif MACOS:
        base = Path.home() / "Library/Application Support"
    else:
        base = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
    return Path(base) / "yt2mp3"


def asset(name: str) -> str:
    return str(Path(__file__).parent / "assets" / name)


def prepare_environment():
    """Adjusts the variables that child processes inherit."""
    if FROZEN:  # the installed app brings its own ffmpeg
        own = str(Path(sys._MEIPASS) / "ffmpeg")
        os.environ["PATH"] = os.pathsep.join([own, os.environ.get("PATH", "")])
    if MACOS:
        # Apps opened from Finder don't get the shell's PATH.
        extra = ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"]
        os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", ""), *extra])
    if FROZEN and sys.platform == "linux":
        # Programs we start must use the system's libraries, not the bundled ones.
        original = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if original:
            os.environ["LD_LIBRARY_PATH"] = original


def missing_tools() -> list[str]:
    """The ffmpeg programs that aren't in the PATH."""
    return [tool for tool in ("ffmpeg", "ffprobe") if not shutil.which(tool)]


def worker_command() -> list[str]:
    """The command that runs yt-dlp; see worker.py."""
    if FROZEN:
        name = "yt2mp3-worker.exe" if WINDOWS else "yt2mp3-worker"
        return [str(Path(sys.executable).with_name(name))]
    return [sys.executable, "-m", "yt2mp3.worker"]


def run_hidden(command: list[str], **options) -> subprocess.CompletedProcess:
    """subprocess.run for text output, without a console window on Windows."""
    return subprocess.run(
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", creationflags=NO_WINDOW, **options,
    )


class KeepAwake:
    """Keeps the screen on. Linux desktops keep their own settings."""

    def __init__(self):
        self.process = None

    def start(self):
        if MACOS and not self.process:
            # Ends by itself if this app does.
            self.process = subprocess.Popen(
                ["/usr/bin/caffeinate", "-d", "-w", str(os.getpid())]
            )
        elif WINDOWS:
            self.tell_windows(0x80000003)  # the system and the screen, until told otherwise

    def stop(self):
        if self.process:
            self.process.terminate()
            self.process.wait()
            self.process = None
        elif WINDOWS:
            self.tell_windows(0x80000000)

    @staticmethod
    def tell_windows(state: int):
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(state))
