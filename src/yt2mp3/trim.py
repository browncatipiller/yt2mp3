"""Cuts parts out of an MP3, and keeps the original.

A straight cut copies the MP3's frames (about 0.03 seconds each), so the sound that
stays is not encoded again. A smooth one crossfades, which does need encoding.
Times are in seconds. A range is a (start, end) tuple.
"""

import array
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from mutagen.id3 import TXXX
from mutagen.mp3 import MP3

from yt2mp3 import lyrics, system
from yt2mp3.metadata import (
    load_tags, put_details, read_details, same_details, save_tags,
)

ORIGINALS = "Originals"  # the folder, next to the songs
MARK = "yt2mp3 original"  # the tag that names a trimmed song's original
CUTS = "yt2mp3 cuts"  # the tag that lists the cuts of each time it was trimmed
CROSSFADE = 0.5
PEAKS_PER_SECOND = 200
RATE = 8000  # enough to draw a waveform


class TrimError(Exception):
    """Has a message for the user."""


# Waveform

def read_peaks(path: str) -> array.array:
    """The loudest sample, 0 to 32768, of every 1/200 second."""
    process = subprocess.Popen(
        [ffmpeg(), "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1",
         "-ar", str(RATE), "-f", "s16le", "-"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        creationflags=system.NO_WINDOW,
    )
    peaks = array.array("H")
    step = RATE // PEAKS_PER_SECOND
    with process:
        while data := process.stdout.read(step * 2 * 10_000):
            samples = array.array("h", data[:len(data) // 2 * 2])
            if sys.byteorder == "big":
                samples.byteswap()
            for start in range(0, len(samples), step):
                part = samples[start:start + step]
                peaks.append(max(max(part), -min(part)))
    if not peaks:
        raise TrimError("This file has no sound that can be read.")
    return peaks


# Cutting

def kept_ranges(cuts: list, duration: float) -> list[tuple]:
    """What remains of a song after the cuts. The last range may end at infinity."""
    ranges, position = [], 0.0
    for start, end in sorted(cuts):
        if start > position:
            ranges.append((position, start))
        position = max(position, end)
    if position < duration:
        ranges.append((position, math.inf))
    return ranges


def render(source: str, target: str, ranges: list[tuple], smooth: bool):
    """Writes the ranges of the source to a new MP3 without tags."""
    if not ranges:
        raise TrimError("Nothing would be left of this song.")
    if smooth:
        crossfade(source, target, ranges)
    else:
        Path(target).write_bytes(copy_frames(Path(source).read_bytes(), ranges))


def crossfade(source: str, target: str, ranges: list[tuple]):
    def fade(length: float) -> float:
        return min(CROSSFADE, length / 2)

    lengths = [end - start for start, end in ranges]
    fades = [min(fade(a), fade(b)) for a, b in zip(lengths, lengths[1:])]
    count = len(ranges)
    # Counting samples, because MP3 timestamps don't start at exactly zero.
    graph = [f"[0:a:0]asetpts=N/SR/TB,asplit={count}" + "".join(
        f"[in{i}]" for i in range(count)
    )]
    for i, (start, end) in enumerate(ranges):
        # Each fade is centred on the cut, so the length is the same as without it.
        begin = max(start - fades[i - 1] / 2, 0) if i else start
        stop = end + fades[i] / 2 if i < count - 1 else end
        until = "" if math.isinf(stop) else f":end={stop:.6f}"
        steps = [f"atrim=start={begin:.6f}{until}", "asetpts=PTS-STARTPTS"]
        if i == 0 and start > 0:
            steps.append(f"afade=t=in:d={fade(lengths[0]):.6f}")
        if i == count - 1 and not math.isinf(end):
            length = fade(lengths[-1])
            steps.append(f"afade=t=out:st={stop - begin - length:.6f}:d={length:.6f}")
        graph.append(f"[in{i}]{','.join(steps)}[part{i}]")
    last = "part0"
    for i, length in enumerate(fades, 1):
        graph.append(f"[{last}][part{i}]acrossfade=d={length:.6f}:c1=qsin:c2=qsin[mix{i}]")
        last = f"mix{i}"
    result = system.run_hidden([
        ffmpeg(), "-v", "error", "-y", "-i", source, "-filter_complex", ";".join(graph),
        "-map", f"[{last}]", "-map_metadata", "-1", "-c:a", "libmp3lame", "-b:a", "320k",
        "-id3v2_version", "0", "-write_id3v1", "0", "-f", "mp3", target,
    ])
    if result.returncode:
        raise TrimError(f"ffmpeg could not trim this song: {result.stderr.strip()[-300:]}")


def ffmpeg() -> str:
    return shutil.which("ffmpeg") or "ffmpeg"


# MP3 frames

BITRATES = {  # kbps, by whether the file is MPEG 1
    True: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
    False: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160),
}
RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


@dataclass
class Frame:
    size: int
    rate: int
    samples: int
    side: int  # bytes of side information after the header


def read_header(data: bytes, at: int) -> Frame | None:
    if at + 4 > len(data) or data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
        return None
    version, layer = data[at + 1] >> 3 & 3, data[at + 1] >> 1 & 3
    bitrate, rate = data[at + 2] >> 4, data[at + 2] >> 2 & 3
    if version == 1 or layer != 1 or bitrate in (0, 15) or rate == 3:
        return None
    first = version == 3
    mono = data[at + 3] >> 6 == 3
    rate = RATES[version][rate]
    samples = 1152 if first else 576
    padding = data[at + 2] >> 1 & 1
    size = samples // 8 * BITRATES[first][bitrate] * 1000 // rate + padding
    side = (17 if mono else 32) if first else (9 if mono else 17)
    return Frame(size, rate, samples, side)


def tag_size(data: bytes) -> int:
    """The length of the ID3 tag at the start."""
    if data[:3] != b"ID3" or len(data) < 10:
        return 0
    size = 0
    for byte in data[6:10]:
        size = size << 7 | byte & 0x7F
    return size + (20 if data[5] & 0x10 else 10)


def find_frames(data: bytes) -> tuple[Frame, list[tuple[int, int]]]:
    """Returns the first header, and the start and end of every frame."""
    at, first, found = tag_size(data), None, []
    while at < len(data) - 4:
        frame = read_header(data, at)
        # Sound can look like a header by chance, so while searching, a second
        # header has to follow.
        if frame and first and frame.rate != first.rate:
            frame = None
        if frame and (not found or found[-1][1] != at):
            following = at + frame.size
            if following < len(data) - 4 and not read_header(data, following):
                frame = None
        if frame is None:
            at = data.find(b"\xff", at + 1)
            if at < 0:
                break
            continue
        if at + frame.size > len(data):
            break  # the file was cut short
        first = first or frame
        found.append((at, at + frame.size))
        at += frame.size
    if not found:
        raise TrimError("This is not an MP3 that can be cut without encoding it again.")
    return first, found


def copy_frames(data: bytes, ranges: list[tuple]) -> bytes:
    first, frames = find_frames(data)
    start, end = frames[0]
    info = bytearray(data[start:end])
    at = next(
        (at for at in (info.find(b"Xing", 0, 64), info.find(b"Info", 0, 64)) if at > 0), 0
    )
    lame = 0
    skipped = 0  # samples at the start that players leave out
    if at:
        frames = frames[1:]
        flags = int.from_bytes(info[at + 4:at + 8], "big")
        lame = at + 8 + 4 * (flags & 1) + 2 * (flags & 2) + 25 * (flags & 4) + (flags & 8) // 2
        if info[lame:lame + 4] in (b"LAME", b"Lavf", b"Lavc") and lame + 36 <= len(info):
            skipped = (info[lame + 21] << 4 | info[lame + 22] >> 4) + 529
        else:
            lame = 0

    def index(seconds: float) -> int:
        if math.isinf(seconds):
            return len(frames)
        return min(round((seconds * first.rate + skipped) / first.samples), len(frames))

    kept = []
    for begin, stop in ranges:
        kept += frames[index(begin) if begin > 0 else 0:index(stop)]
    if not kept:
        raise TrimError("Nothing would be left of this song.")
    sound = b"".join(data[a:b] for a, b in kept)
    if not at:
        return sound
    cut_start, cut_end = kept[0] != frames[0], kept[-1] != frames[-1]
    update_info(info, at, lame, [b - a for a, b in kept], cut_start, cut_end)
    return bytes(info) + sound


def update_info(info: bytearray, at: int, lame: int, sizes: list[int],
                cut_start: bool, cut_end: bool):
    """Corrects the first frame, which tells players the length and how to seek."""
    flags = int.from_bytes(info[at + 4:at + 8], "big")
    total = len(info) + sum(sizes)
    field = at + 8
    if flags & 1:
        info[field:field + 4] = len(sizes).to_bytes(4, "big")
        field += 4
    if flags & 2:
        info[field:field + 4] = total.to_bytes(4, "big")
        field += 4
    if flags & 4:
        position, starts = len(info), []
        for size in sizes:
            starts.append(position)
            position += size
        info[field:field + 100] = bytes(
            min(starts[len(sizes) * i // 100] * 256 // total, 255) for i in range(100)
        )
    if lame:
        # The silence that encoders add is gone where the song was cut.
        if cut_start:
            info[lame + 21], info[lame + 22] = 0, info[lame + 22] & 0x0F
        if cut_end:
            info[lame + 22], info[lame + 23] = info[lame + 22] & 0xF0, 0
        info[lame + 28:lame + 32] = total.to_bytes(4, "big")
        info[lame + 32:lame + 34] = bytes(2)  # checksum of the sound, which nothing reads
        info[lame + 34:lame + 36] = crc16(info[:lame + 34]).to_bytes(2, "big")


def crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return crc


# Saving

def save(path: str, cuts: list, duration: float, smooth: bool):
    """Replaces the song by a trimmed one, after moving the original to Originals."""
    song = Path(path)
    ranges = kept_ranges(cuts, duration)
    handle, name = tempfile.mkstemp(prefix=".trim-", suffix=".tmp", dir=song.parent)
    os.close(handle)
    new = Path(name)
    try:
        render(path, name, ranges, smooth)
        backup = original_of(path)
        first_time = backup is None
        if first_time:
            backup = free_name(song.parent / ORIGINALS / song.name)
        write_tags(song, new, cuts, backup.name)
        shutil.copymode(song, new)
        if first_time:
            backup.parent.mkdir(exist_ok=True)
            os.rename(song, backup)
        try:
            os.replace(new, song)
        except OSError:
            if first_time:
                os.rename(backup, song)
            raise
    finally:
        new.unlink(missing_ok=True)


def free_name(path: Path) -> Path:
    result, number = path, 2
    while result.exists():
        result = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return result


def write_tags(source: Path, target: Path, cuts: list, original: str):
    tags, cuts = load_tags(source), merged(cuts)
    first_time = not tags.getall(f"TXXX:{MARK}")

    def moved(milliseconds: int) -> int:
        return round(lyrics.moved(milliseconds / 1000, cuts) * 1000)

    tags.delall("TLEN")
    for chapter in tags.getall("CHAP"):
        chapter.start_time = moved(chapter.start_time)
        chapter.end_time = moved(chapter.end_time)
        if chapter.end_time <= chapter.start_time:  # it was cut out completely
            del tags[chapter.HashKey]
            for contents in tags.getall("CTOC"):
                contents.child_element_ids = [
                    name for name in contents.child_element_ids if name != chapter.element_id
                ]
    tags.delall(f"TXXX:{MARK}")
    tags.add(TXXX(encoding=3, desc=MARK, text=[original]))
    # Without the earlier cuts, a list of only these would be wrong.
    earlier = cuts_of(source)
    if earlier or first_time:
        tags.delall(f"TXXX:{CUTS}")
        tags.add(TXXX(encoding=3, desc=CUTS, text=[json.dumps([*earlier, cuts])]))
    if words := lyrics.load(source):
        lyrics.put(tags, lyrics.trimmed(words, cuts, MP3(source).info.length))
    save_tags(tags, target)


def cuts_of(path: str) -> list[list[tuple]]:
    """What was cut out of a song, for each time it was trimmed."""
    try:
        texts = load_tags(path).getall(f"TXXX:{CUTS}")[0].text
        return [[(float(a), float(b)) for a, b in cuts] for cuts in json.loads(texts[0])]
    except Exception:  # none, or damaged
        return []


def merged(cuts: list) -> list[tuple]:
    """The cuts in order, with overlapping ones joined."""
    result = []
    for start, end in sorted(map(tuple, cuts)):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], end))
        else:
            result.append((start, end))
    return result


def original_of(path: str) -> Path | None:
    """The original of a trimmed song, if it is still there."""
    try:
        marks = load_tags(path).getall(f"TXXX:{MARK}")
    except Exception:  # a damaged tag can fail in many ways
        return None
    if not marks or not marks[0].text:
        return None
    original = Path(path).parent / ORIGINALS / Path(str(marks[0].text[0])).name
    return original if original.is_file() else None


def restore(path: str):
    """Puts the original back in place of the trimmed song, with any edited details."""
    original = original_of(path)
    if original is None:
        raise TrimError("The original of this song was moved or deleted.")
    details = read_details(path)
    os.replace(original, path)
    if not same_details(details, read_details(path)):
        put_details(path, details)
    remove_if_empty(original.parent)


def remove_if_empty(originals: Path):
    try:
        originals.rmdir()
    except OSError:
        pass  # it still has other originals
