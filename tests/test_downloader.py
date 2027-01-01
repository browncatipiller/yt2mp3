import re

import pytest

from yt2mp3.downloader import CREDIT, GUESS_ARTIST, REPEATED, Downloader, arguments
from yt2mp3.numbering import next_number


@pytest.mark.parametrize("title, artist", [
    ("Willie Nelson - Funny How Time Slips Away", "Willie Nelson"),
    ("[4K] Some Artist - Song (Lyrics)", "Some Artist"),
    ("Neil Young – The Needle", "Neil Young"),
    ("Me at the zoo", None),
    ("Jay-Z interview", None),
    ("\tKnown Artist - Song", None),  # YouTube already gave the artist
])
def test_guess_artist(title, artist):
    match = re.search(GUESS_ARTIST, title)
    assert (match and match["artist"]) == artist


@pytest.mark.parametrize("artist, title, credit", [
    ("Fetty Wap", "Trap Queen", "Fetty Wap"),
    ("The 046, Lisi", "Bring It", "The 046, Lisi"),
    ("Neil Young", "Neil Young – The Needle", None),
    ("Kanye West", "[4K] Kanye West - Song", None),
    ("T.I., Iggy Azalea", "T.I. - No Mediocre", None),
    ("", "Me at the zoo", None),
])
def test_credit(artist, title, credit):
    match = re.search(CREDIT, f"{artist}\n{title}")
    assert (match and match["credit"]) == credit


@pytest.mark.parametrize("artist, result", [
    ("Napalm Death, Napalm Death", "Napalm Death"), ("A, A, A", "A"),
    ("Fetty Wap, Monty", "Fetty Wap, Monty"), ("A, AB", "A, AB"),
])
def test_repeated_artist(artist, result):
    assert re.sub(REPEATED, r"\1", artist) == result


def test_next_number(tmp_path):
    assert next_number(str(tmp_path / "missing")) == 1
    assert next_number(str(tmp_path)) == 1
    for name in ("001 - a.mp3", "046 - b.MP3", "047 - c.mp4", "1999 - d.mp3", "900 - e.txt"):
        (tmp_path / name).touch()
    assert next_number(str(tmp_path)) == 48


def test_arguments():
    audio = arguments(["URL", "URL2"], "out", "tmp")
    assert audio[-3:] == ["--", "URL", "URL2"] and "mp3" in audio and "--no-playlist" in audio
    video = arguments(["URL"], "out", "tmp", video=True, playlist=True, number=7)
    assert "--extract-audio" not in video and "--yes-playlist" in video
    assert video[video.index("--autonumber-start") + 1] == "7"


def test_events(app):
    downloader, seen = Downloader(), []
    downloader.progress.connect(seen.append)
    downloader.saved.connect(seen.append)
    for line in ("progress\t42", "saved\t/a\tb.mp3", "something else"):
        downloader.handle(line)
    assert seen == [42, "/a\tb.mp3"]
