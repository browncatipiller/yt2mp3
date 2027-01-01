"""The instrumental of a song, a file in the Instrumentals folder next to the songs.

It is made to fit the song exactly, so both have the same length and every moment is at the
same time in both. A tag in the song names the file.
"""

import re
import shutil
from pathlib import Path

from mutagen.id3 import TXXX

from yt2mp3 import trim
from yt2mp3.metadata import change_tags, load_tags

FOLDER = "Instrumentals"
MARK = "yt2mp3 instrumental"  # the tag


def folder_of(path) -> Path:
    parent = Path(path).parent
    return (parent.parent if parent.name == trim.ORIGINALS else parent) / FOLDER


def of(path) -> Path | None:
    """The instrumental of a song, if it is still there."""
    try:
        marks = load_tags(path).getall(f"TXXX:{MARK}")
        file = folder_of(path) / Path(str(marks[0].text[0])).name
    except Exception:  # none, or a damaged tag, which can fail in many ways
        return None
    return file if file.is_file() else None


def link(path: str, name: str):
    """Notes the instrumental in the song; an empty name removes the note."""
    def change(tags):
        tags.delall(f"TXXX:{MARK}")
        if name:
            tags.add(TXXX(encoding=3, desc=MARK, text=[name]))
    change_tags(path, change)


def filters(shift: float, speed: float, volume: float, seconds: float) -> str:
    """Makes second t of the result come from second (t + shift) / speed."""
    steps = ["aresample=44100", "asetpts=N/SR/TB"]
    if speed != 1:
        steps += [f"asetrate={round(44100 / speed)}", "aresample=44100"]
    if shift > 0:
        steps += [f"atrim=start={shift:.3f}", "asetpts=PTS-STARTPTS"]
    elif shift < 0:
        steps.append(f"adelay={round(-shift * 1000)}:all=1")
    return ",".join([
        *steps, f"volume={volume:.3f}", "alimiter=limit=0.97:level=disabled:latency=1",
        "apad", f"atrim=end={seconds:.3f}",
    ])


def arguments(source: str, target: str, fit: str, song: str = "") -> list[str]:
    """What ffmpeg needs to make the result, or a mix of it with the song to compare them."""
    command = ["-nostdin", "-v", "error", "-y", "-i", source]
    if song:
        command += ["-i", song]
        fit = (f"[0:a:0]{fit}[a];[1:a:0]aresample=44100,asetpts=N/SR/TB[b];"
               "[a][b]amix=normalize=0:duration=shortest,volume=0.6[mix]")
    else:
        fit = f"[0:a:0]{fit}[mix]"
    return [
        *command, "-filter_complex", fit, "-map", "[mix]", "-map_metadata", "-1",
        "-ar", "44100", "-ac", "2",
        *(["-c:a", "libmp3lame", "-b:a", "320k"] if target.endswith(".mp3") else []), target,
    ]


def add(path: str, file: str):
    """Moves a finished instrumental to its place, instead of the one from before."""
    old = of(path)
    folder = folder_of(path)
    folder.mkdir(exist_ok=True)
    target = trim.free_name(folder / (re.sub(r"^\d{3} - ", "", Path(path).stem) + ".mp3"))
    shutil.move(file, target)
    replace(path, old, target)


def replace(path: str, old: Path | None, new: Path):
    try:
        link(path, new.name)
    except Exception:
        new.unlink(missing_ok=True)
        raise
    if old and old not in files_of(path):
        discard(old)


def discard(file: Path):
    """Deletes a file that is no longer needed. Windows can't if it is still open."""
    try:
        file.unlink(missing_ok=True)
    except OSError:
        pass


def files_of(path: str) -> list[Path]:
    """The instrumentals of a song and of its original from before trimming."""
    found = [of(path)]
    if original := trim.original_of(path):
        found.append(of(original))
    return list(dict.fromkeys(file for file in found if file))


def follow_trim(path: str, cuts: list, duration: float, smooth: bool):
    """Cuts the same parts out of the instrumental after its song was trimmed."""
    if (old := of(path)) is None:
        return
    new = trim.free_name(old)
    try:
        trim.render(str(old), str(new), trim.kept_ranges(cuts, duration), smooth)
    except Exception:
        new.unlink(missing_ok=True)
        link(path, "")  # it no longer fits
        raise
    replace(path, old, new)


def follow_restore(before: list[Path], path: str):
    """Deletes what belonged to the trimmed song only."""
    for file in before:
        if file not in files_of(path):
            discard(file)
            trim.remove_if_empty(file.parent)
