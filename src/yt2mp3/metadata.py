"""Reads the tags and cover of MP3 and MP4 files, and changes those of MP3s."""

import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field

from mutagen import MutagenError
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, ID3NoHeaderError
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4
from PySide6.QtCore import QBuffer, Qt
from PySide6.QtGui import QImage, QImageReader


@dataclass
class Track:
    title: str = ""
    artist: str = ""
    album: str = ""
    seconds: float = 0
    cover: QImage = field(default_factory=QImage)


def clock(seconds: float) -> str:
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def read_track(path: str, cover_height: int = 108) -> Track:
    """Reads what it can; a damaged file gives an empty Track."""
    video = path.lower().endswith(".mp4")
    try:
        audio = MP4(path) if video else MP3(path)
    except (MutagenError, OSError):
        return Track()
    tags = audio.tags or {}
    keys = ("\xa9nam", "\xa9ART", "\xa9alb") if video else ("TIT2", "TPE1", "TALB")
    values = (tags.get(key, []) for key in keys)
    title, artist, album = (", ".join(map(str, value)) for value in values)
    if video:
        covers = [bytes(cover) for cover in tags.get("covr", [])]
    else:
        covers = [picture.data for picture in tags.getall("APIC")] if tags else []
    cover = decode_cover(covers[0], cover_height) if covers else QImage()
    return Track(title, artist, album, audio.info.length, cover)


def decode_cover(data: bytes, height: int) -> QImage:
    buffer = QBuffer()
    buffer.setData(data)
    reader = QImageReader(buffer)
    size = reader.size()
    if size.isValid():  # decoding straight to a small size is much faster
        reader.setScaledSize(
            size.scaled(10_000, height, Qt.AspectRatioMode.KeepAspectRatio)
        )
    return reader.read()


VIDEO_ID = re.compile(r"https?://(?:www\.youtube\.com/watch\?v=|youtu\.be/)([\w-]{11})")


def video_ids(folder: str) -> set[str]:
    """The YouTube videos that the files in a folder came from; yt-dlp notes the link."""
    found = set()
    try:
        names = os.listdir(folder)
    except OSError:
        return found
    for name in names:
        path = os.path.join(folder, name)
        try:
            if name.lower().endswith(".mp3"):
                tags = load_tags(path)
                texts = [str(tag) for tag in tags.getall("TXXX") + tags.getall("COMM")]
            elif name.lower().endswith(".mp4"):
                texts = map(str, (MP4(path).tags or {}).get("\xa9cmt", []))
            else:
                continue
        except Exception:  # a damaged file can fail in many ways
            continue
        # Only a tag that is a link and nothing else, because descriptions link to
        # other videos.
        found.update(match[1] for match in map(VIDEO_ID.fullmatch, texts) if match)
    return found


# Changing tags

TEXTS = {"title": TIT2, "artist": TPE1, "album": TALB}
DETAILS = ("TIT2", "TPE1", "TALB", "APIC")


def load_tags(path) -> ID3:
    try:
        return ID3(path)
    except ID3NoHeaderError:
        return ID3()


def save_tags(tags: ID3, path):
    """Keeps the version of the tag, because old players can't read the newest."""
    if tags.version[:2] == (2, 3):
        tags.update_to_v23()
        tags.save(path, v2_version=3)
    else:
        tags.save(path)


def read_cover(path: str) -> bytes:
    try:
        pictures = load_tags(path).getall("APIC")
    except (MutagenError, OSError):
        return b""
    return pictures[0].data if pictures else b""


def read_details(path: str) -> dict[str, list]:
    """The parts of the tag that can be edited; put_details writes them back."""
    tags = load_tags(path)
    return {name: tags.getall(name) for name in DETAILS}


def same_details(a: dict[str, list], b: dict[str, list]) -> bool:
    def plain(details):
        return {
            name: [getattr(frame, "data", None) or str(frame) for frame in frames]
            for name, frames in details.items()
        }
    return plain(a) == plain(b)


def put_details(path: str, details: dict[str, list]):
    def change(tags: ID3):
        for name, frames in details.items():
            tags.setall(name, frames)
    change_tags(path, change)


def change_tags(path: str, change):
    """Changes a copy and then swaps it in, so a song that is playing isn't disturbed."""
    tags = load_tags(path)
    change(tags)
    handle, new = tempfile.mkstemp(prefix=".edit-", suffix=".tmp", dir=os.path.dirname(path))
    os.close(handle)
    try:
        shutil.copy2(path, new)
        save_tags(tags, new)
        os.replace(new, path)
    finally:
        if os.path.exists(new):
            os.remove(new)


def write_details(path: str, cover: bytes | None = None, **texts: str) -> dict[str, list]:
    """Changes title, artist, album or cover; empty removes it. Returns the old ones."""
    before, changes = read_details(path), {}
    for name, text in texts.items():
        frame = TEXTS[name]
        changes[frame.__name__] = [frame(encoding=3, text=[text])] if text else []
    if cover is not None:
        mime = "image/png" if cover.startswith(b"\x89PNG") else "image/jpeg"
        changes["APIC"] = [
            APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover)
        ] if cover else []
    put_details(path, changes)
    return before


def crop(image: QImage, width: int, height: int) -> QImage:
    """Fills a width x height box, cutting off what sticks out."""
    image = image.scaled(
        width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    left, top = (image.width() - width) // 2, (image.height() - height) // 2
    return image.copy(left, top, width, height)
