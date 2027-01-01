"""Finds the newest copy of each package that updates itself.

The installed app can't change its own files. Updates go to a folder in the user's
data directory instead, one per package and version ("yt-dlp-2026.12.12"), and take
priority over the bundled copy when they are newer. Running from source uses the
virtual environment only.
"""

import os
import re
import sys
from importlib import metadata
from pathlib import Path

from yt2mp3.system import FROZEN, data_dir

UPDATABLE = ("yt-dlp", "mutagen")
TRIAL = "YT2MP3_TRIAL_PACKAGE"  # a folder to test before it is put in place


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version))


def folder() -> Path:
    return data_dir() / "packages"


def downloaded(name: str) -> tuple[str, Path] | None:
    """The newest downloaded version of a package and its folder."""
    found = [
        (path.name.removeprefix(f"{name}-"), path)
        for path in folder().glob(f"{name}-[0-9]*") if path.is_dir()
    ]
    return max(found, key=lambda item: version_key(item[0]), default=None)


def bundled(name: str) -> str:
    """The version that came with the app or the virtual environment."""
    own = [entry for entry in sys.path if not Path(entry).is_relative_to(folder())]
    for package in metadata.distributions(name=name, path=own):
        return package.version
    return "0"


def installed(name: str) -> str:
    """The version in use."""
    update = downloaded(name) if FROZEN else None
    return max(bundled(name), update[0] if update else "0", key=version_key)


def activate():
    """Puts newer downloaded packages first. Call before importing any of them."""
    if FROZEN:
        for name in UPDATABLE:
            update = downloaded(name)
            if update and version_key(update[0]) > version_key(bundled(name)):
                sys.path.insert(0, str(update[1]))
    if trial := os.environ.get(TRIAL):
        sys.path.insert(0, trial)
