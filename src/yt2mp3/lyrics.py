"""Finds lyrics on lrclib.net, and keeps them inside the MP3s.

Times are in seconds. The lyrics are in a tag of our own, because the standard ones have
no place for the time of each word. A standard tag gets the bare text for other players.
"""

import json
import os
import re
import ssl
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_right
from dataclasses import dataclass, field, replace

import certifi
import yaml
from mutagen.id3 import TXXX, USLT

from yt2mp3 import __version__
from yt2mp3.metadata import change_tags, load_tags

SITE = "lrclib.net"
MARK = "yt2mp3 lyrics"  # the name of our tag
PAUSE = 5.0  # a silence this long gets an empty line
CLOSE = 2.0  # versions of a song differ this much in length without being different


class LyricsError(Exception):
    """Has a message for the user."""


@dataclass
class Line:
    start: float
    text: str
    words: list = field(default_factory=list)  # (start, where it begins in the text)


@dataclass
class Lyrics:
    lines: list[Line] = field(default_factory=list)  # none if the user wants no lyrics
    timed: bool = True
    offset: float = 0.0  # added to every time
    seconds: float = 0.0  # how long the song is that they were made for, if known

    def line_at(self, seconds: float) -> int:
        """The line that is being sung, or -1 before the first one."""
        if not self.timed:
            return -1
        return bisect_right([line.start for line in self.lines], seconds - self.offset) - 1


@dataclass
class Version:
    """One of the results of a search."""

    artist: str
    title: str
    album: str
    seconds: float
    lyrics: Lyrics

    @property
    def by_word(self) -> bool:
        return any(line.words for line in self.lyrics.lines)


# In the file

def load(path: str) -> Lyrics | None:
    try:
        frames = load_tags(path).getall(f"TXXX:{MARK}")
        data = json.loads(str(frames[0].text[0]))
        return Lyrics(
            [Line(start, text, [tuple(word) for word in words])
             for start, text, words in data["lines"]],
            bool(data["timed"]), float(data["offset"]), float(data["seconds"]),
        )
    except Exception:  # none, or damaged
        return None


def put(tags, lyrics: Lyrics):
    data = {
        "timed": lyrics.timed, "offset": lyrics.offset, "seconds": lyrics.seconds,
        "lines": [[line.start, line.text, line.words] for line in lyrics.lines],
    }
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    tags.delall(f"TXXX:{MARK}")
    tags.add(TXXX(encoding=3, desc=MARK, text=[text]))
    # Leaves lyrics from another program alone.
    others = [frame for frame in tags.getall("USLT") if frame.desc != MARK]
    bare = "\n".join(line.text for line in lyrics.lines)
    tags.setall("USLT", others or (
        [USLT(encoding=3, lang="XXX", desc=MARK, text=bare)] if bare else []
    ))


def save(path: str, lyrics: Lyrics):
    """Keeps the date of the file, because the song itself didn't change."""
    info = os.stat(path)
    change_tags(path, lambda tags: put(tags, lyrics))
    os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))


# Trimmed songs. The cuts are (start, end) in order, without overlap.

def moved(seconds: float, cuts: list[tuple]) -> float:
    """Where a moment of the song is after the cuts."""
    return seconds - sum(min(end, seconds) - start for start, end in cuts if start < seconds)


def cut(lyrics: Lyrics, cuts: list[tuple]) -> Lyrics:
    """The lyrics for a song after parts were cut out of it."""
    if not lyrics.timed:
        return lyrics
    lines = [
        Line(line.start + lyrics.offset, line.text,
             [(start + lyrics.offset, at) for start, at in line.words])
        for line in lyrics.lines
    ]
    kept = []
    for line, following in zip(lines, [*lines[1:], None]):
        end = next((end for start, end in cuts if start <= line.start < end), None)
        # A line that started in the cut can still be going on after it.
        if end is None or (following and following.start > end + 1 and line.text):
            words = [(moved(start, cuts), at) for start, at in line.words]
            kept.append(Line(moved(line.start, cuts), line.text, words))
    return replace(lyrics, lines=kept, offset=0.0, seconds=moved(lyrics.seconds, cuts))


def trimmed(lyrics: Lyrics, cuts: list[tuple], before: float) -> Lyrics:
    """The lyrics after trimming a song that was this long before.

    Trimming a music video often makes it the same as the song on the album. If the lyrics
    were made for that one, they are right without a change.
    """
    after = moved(before, cuts)
    if lyrics.seconds and not lyrics.offset and (
        abs(lyrics.seconds - after) < abs(lyrics.seconds - before)
    ):
        return lyrics
    return cut(lyrics, cuts)


# Searching

EXTRA = re.compile(
    r"\s*[(\[【][^)\]】]*\b(official|video|audio|lyrics?|letra|visuali[sz]er|remaster(ed)?|hd|hq"
    r"|4k|feat|ft|featuring|prod|original version|explicit|clean)\b[^)\]】]*[)\]】]",
    re.IGNORECASE,
)
GUESTS = re.compile(r"\s+(ft|feat|featuring|prod)\b\.?\s.*$", re.IGNORECASE)


def song_name(artist: str, title: str) -> tuple[str, str]:
    """What the song is called without what YouTube titles add to it."""
    artist = artist.split(",")[0].strip()
    title = EXTRA.sub("", re.sub(r"\s+[|｜]\s.*$", "", title))
    title = GUESTS.sub("", title).strip()
    before, dash, after = title.partition(" - ")
    if dash and after.strip() and (not artist or bare(artist) in bare(before)):
        artist, title = artist or before.strip(), after
    elif artist:
        title = re.sub(rf"^{re.escape(artist)}\s*[-–—:：]\s*(?=\S)", "", title, flags=re.I)
    return artist, title.strip()


def bare(text: str) -> str:
    """Only letters and digits, without accents."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    return "".join(letter for letter in letters if letter.isalnum())


def fetch(**query) -> list[dict]:
    request = urllib.request.Request(
        f"https://{SITE}/api/search?{urllib.parse.urlencode(query)}",
        headers={"User-Agent": f"yt2mp3/{__version__}"},
    )
    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib.request.urlopen(request, timeout=20, context=context) as response:
            found = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code in (429, 503):
            raise LyricsError(f"{SITE} is busy. Try again in a minute.") from None
        raise LyricsError(f"{SITE} has a problem (error {error.code}).") from None
    except (OSError, ValueError):
        raise LyricsError(f"{SITE} can't be reached.") from None
    return [record for record in found if isinstance(record, dict)]


def search(artist: str, title: str, seconds: float, trims=()) -> list[Version]:
    """Versions of a song's lyrics, the best one first. Only sends the artist and title.

    The seconds are the length now, and trims has the cuts of each time it was trimmed.
    """
    artist, title = song_name(artist, title)
    if not bare(title):
        return []
    wanted_title, wanted_artist = bare(title), bare(artist)

    def fits(record: dict) -> bool:
        name, singer = (bare(str(record.get(key) or "")) for key in ("trackName", "artistName"))
        return wanted_title in name and (
            wanted_artist in singer or bool(singer) and singer in wanted_artist
        )

    query = {"track_name": title} | ({"artist_name": artist} if artist else {})
    records = [record for record in fetch(**query) if fits(record)]
    if not records:
        records = [record for record in fetch(q=f"{artist} {title}".strip()) if fits(record)]
    versions, seen = [], set()
    for record in records:
        lyrics = read_record(record)
        length = lyrics.seconds = float(record.get("duration") or 0)
        same = json.dumps([[line.start, line.text] for line in lyrics.lines])
        if lyrics.lines and (same, round(length)) not in seen:
            seen.add((same, round(length)))
            versions.append(Version(
                str(record["artistName"]), str(record["trackName"]),
                str(record.get("albumName") or ""), length, lyrics,
            ))

    lengths = [seconds]  # before each trim, and now
    for cuts in reversed(trims):
        lengths.insert(0, lengths[0] + sum(end - start for start, end in cuts))
    for version in versions:
        for before, cuts in zip(lengths, trims):
            version.lyrics = trimmed(version.lyrics, cuts, before)
    versions = [version for version in versions if version.lyrics.lines]

    def rank(version: Version):
        difference = abs(version.lyrics.seconds - seconds)
        too_long = version.lyrics.lines[-1].start > seconds + 1
        return (
            not version.lyrics.timed, version.lyrics.timed and too_long,
            difference if difference > CLOSE else 0,
            bare(EXTRA.sub("", version.title)) != wanted_title, not version.by_word, difference,
        )

    return sorted(versions, key=rank)


def read_record(record: dict) -> Lyrics:
    if record.get("hasWordSync"):
        try:
            if lines := read_words(record["lyricsfile"]):
                return Lyrics(lines)
        except (yaml.YAMLError, KeyError, TypeError, ValueError, AttributeError):
            pass  # the times of the lines are enough
    if lines := read_lrc(str(record.get("syncedLyrics") or "")):
        return Lyrics(lines)
    text = str(record.get("plainLyrics") or "").strip()
    return Lyrics([Line(0, line.strip()) for line in text.splitlines()], timed=False)


def read_lrc(text: str) -> list[Line]:
    lines = []
    for row in text.splitlines():
        times = re.match(r"(?:\s*\[\d+:\d+(?:[.:]\d+)?\])+", row)
        if times:
            for minutes, seconds in re.findall(r"\[(\d+):(\d+(?:[.:]\d+)?)\]", times[0]):
                start = int(minutes) * 60 + float(seconds.replace(":", "."))
                lines.append(Line(start, row[times.end():].strip()))
    return tidy(lines)


def read_words(text: str) -> list[Line]:
    # The base loader leaves everything as text, so a line that says "No" stays that way.
    loader = getattr(yaml, "CBaseLoader", yaml.BaseLoader)
    lines, last = [], None
    for item in yaml.load(text, Loader=loader)["lines"]:
        start, line = int(item["start_ms"]) / 1000, item["text"].strip()
        if last is not None and start - last > PAUSE:
            lines.append(Line(last, ""))
        words, at = [], 0
        for word in item.get("words") or []:
            place = line.find(word["text"].strip(), at)
            if place < 0:
                words = []  # they don't belong to this text
                break
            words.append((int(word["start_ms"]) / 1000, place))
            at = place + len(word["text"].strip())
        lines.append(Line(start, line, words))
        last = int(item["end_ms"]) / 1000 if item.get("end_ms") else None
    return tidy(lines)


def tidy(lines: list[Line]) -> list[Line]:
    lines = sorted(lines, key=lambda line: line.start)
    while lines and not lines[-1].text:  # the end of the song says enough
        lines.pop()
    return lines
