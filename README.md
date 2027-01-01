# yt2mp3

Download YouTube videos and playlists as MP3 or MP4, and play your music. Runs on
Windows, macOS and Linux.

**[Website and downloads](https://browncatipiller.github.io/yt2mp3/)**

![A song is downloaded, played with lyrics, shown as karaoke and trimmed](docs/demo.gif)

*The songs in the demo are made up.*

- **MP3** at 320 kbps, or **MP4** in the best quality YouTube has, without re-encoding
- Cover art, title, artist and album embedded in every file
- Search YouTube in the app, and listen to a result before you download it
- A queue, so you can add songs while others download
- Whole playlists, and optional numbering (`001 - `…) that continues where the folder left off
- A player for the folder you save to, with covers, seeking, shuffle and repeat
- Optional even volume, so quiet and loud songs sound alike
- Lyrics that follow the song, and full-screen karaoke
- Finds instrumentals to sing along with, and makes them fit your songs
- A filter to find songs in a long list
- Media keys, headphone buttons and the system's own playback controls
- Drag songs to reorder them, and edit their title, artist, album and cover
- Undo for moving, editing and deleting
- Deleting a song renumbers the ones after it
- A waveform editor that cuts long intros and interludes out of an MP3, and keeps the original
- Light and dark mode
- Keeps yt-dlp up to date by itself

## Install

Download the installer for your system from the Releases page. Everything it needs is
included.

| System | File | Install |
|---|---|---|
| Windows 10/11 (x64) | `…-windows-x64-setup.exe` | Run it |
| macOS 14+ | `…-macos-arm64.pkg` (Apple silicon) or `…-macos-x64.pkg` (Intel) | Open it |
| Ubuntu 22.04+, Debian 12+ (x64) | `…_amd64.deb` | `sudo apt install ./yt2mp3_*.deb` |

The installers are not signed. On Windows, choose **More info → Run anyway**. On macOS,
try to open it once, then use **System Settings → Privacy & Security → Open Anyway**.

## Search YouTube

Type anything that isn't a link in the **Link** box and press Enter. Click the songs you
want, then **Download**. Ticked songs stay in the list when you search again, so you can
collect songs from several searches. **In this folder** marks videos you already have.

**Listen** plays a result after a few seconds of loading, and the slider skips ahead. It
fetches a small version of the sound, so the download sounds better.

## Queue

You can keep adding links and songs during a download. Each one uses the folder, numbering
and MP4 settings from when you added it. **Cancel** stops the current download and goes on
with the next. The **Queue** button removes songs that are waiting, or cancels everything.

## Even volume

Plays all songs equally loud. It measures each song once and only adjusts the player, so
your files don't change. Songs can sound quieter than before; turn up the volume to make up
for it. At full volume, very quiet songs stay a little quieter than the rest.

## Lyrics

Turn on **Lyrics** for a panel that follows the song. Click a line to jump to it.

Lyrics come from [LRCLIB](https://lrclib.net), a free public database, and only after you
turn on **Look up lyrics online**. yt2mp3 then sends the artist and title of each song you
play while the panel is open, unless the song already has lyrics. What it finds is saved in
the MP3 when the next song starts, so it works offline from then on.

- **Earlier** and **Later** shift the lines by half a second, for each song separately.
- **Versions** lists the other lyrics for the song, or shows none.
- If nothing is found, check the artist and title with **Edit details**.

**Karaoke** shows the lyrics on the whole screen. Words fill in as they are sung if the
lyrics have the time of each word; otherwise the whole line lights up. Space pauses, the
left and right arrows skip 5 seconds, up and down shift the lyrics, and Esc closes it.

### Instrumentals

Right-click a song and choose **Find instrumental…**. yt2mp3 searches YouTube, downloads the
most promising results and compares their sound with your song, to find out how well each one
fits and how far it has to be moved. The best one is selected.

- **Listen** first: some "instrumentals" still have voices in them.
- **Together with the song** plays both at once. If you hear an echo, change **Move by**
  until it is gone. If the beat repeats, **Next beat** jumps to the next place that fits.
- **Use this one** saves it in a folder named `Instrumentals` next to your song.

Karaoke then plays the instrumental. Press V there to turn the voice on or off. Outside
karaoke you always hear the song itself. Trimming, renaming, deleting and restoring a song
take its instrumental along. **Remove instrumental** in the same menu moves it to the Trash.

### Trimmed songs

Trimming a song adjusts its lyrics. Songs trimmed with a version before 1.0.0rc13 can have
the wrong timing after a cut; **Restore original** and trim them again to correct that.

## Organise songs

- **Filter:** press Ctrl+F (⌘F on macOS) and type part of a file name, title, artist or
  album. Enter plays the first match, Esc shows all songs again. The player still goes
  through the whole folder, and songs can't be reordered while the list is filtered.
- **Reorder:** drag a song up or down. The numbers in the file names change to match, so
  this needs songs with a number in front.
- **Edit details:** right-click a song to change its title, artist, album or cover. The
  file name stays the same.
- **Undo:** the button, or Ctrl+Z (⌘Z on macOS), reverses the last move, edit or delete.
  It goes back as far as when you opened the app or chose another folder.

Moving, deleting and undoing aren't possible in a folder while songs download to it.

## Trim a song

Right-click an MP3 in the list and choose **Trim…**. Drag across the part you don't want,
listen with **Preview cut**, and save. You can mark several parts.

Cuts are accurate to about 0.03 seconds and don't encode the sound again. If you can hear
the cut, turn on **Smooth join**, which crossfades and encodes the song again at 320 kbps.

The untouched song moves to a folder named `Originals` next to it. **Restore original** in
the same menu puts it back.

## Delete a song

Right-click it and choose **Delete…**. The song moves to the Trash, together with its
original if it was trimmed. If its name starts with a number, the numbers after it go down
by one.

## Run from source

Needs Python 3.11 or newer, and [ffmpeg](https://www.ffmpeg.org/download.html) in your
`PATH`. yt2mp3 tells you if it can't find it.

```sh
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -e ".[test,build]"
yt2mp3
```

On macOS, if Qt "could not find the platform plugin", the virtual environment is in a
folder that iCloud syncs, such as Documents. Create it somewhere else, for example with
`python3 -m venv ~/venvs/yt2mp3`.

The tests need ffmpeg too. Run them with `python -m pytest`.

## Updates

Every start, the app asks PyPI for new versions before allowing a download:

- **Installed app:** newer versions of yt-dlp and mutagen are downloaded to your user data
  folder, checked against PyPI's checksum, tested, and only then used. Everything else
  is updated by installing a new release of yt2mp3.
- **From source:** yt-dlp, mutagen and deno are updated with pip, only inside a virtual
  environment.

Without an internet connection, the app starts with the versions it has.

## Build the installers

Each installer has to be built on its own system:

```sh
pip install -e ".[build]"
python packaging/build.py       # the result is in dist/
```

The first build also compiles ffmpeg from source, which takes a few minutes and needs:

| System | Needs |
|---|---|
| Windows | [Inno Setup 6](https://jrsoftware.org/isdl.php) and [MSYS2](https://www.msys2.org) in `C:\msys64` |
| macOS | Xcode command line tools, and `nasm` on Intel Macs |
| Linux | `build-essential nasm zlib1g-dev libssl-dev` |

GitHub tests every push to `main` on Linux (see `.github/workflows/build.yml`). To publish
a release, set `__version__` in `src/yt2mp3/__init__.py`, commit, push, and run:

```sh
gh workflow run build.yml -f publish=true
```

This builds, installs and tests the installers for all systems, and publishes them with a
matching tag if everything passes. Without `-f publish=true` it only builds and tests.
Versions containing `rc` are published as pre-releases.

## How it is organised

| File | Purpose |
|---|---|
| `app.py` | Starts the app and checks for ffmpeg |
| `window.py` | Main window |
| `downloader.py` | yt-dlp options, file naming, progress |
| `numbering.py` | The numbers in front of file names |
| `search.py`, `preview.py` | YouTube search, its window, listening to results |
| `lyrics.py`, `lyricspanel.py`, `karaoke.py` | Finding and saving lyrics, the panel and full screen that show them |
| `instrumental.py`, `instrumentalwindow.py`, `match.py` | Finding instrumentals, comparing them with a song and making them fit |
| `loudness.py` | Measures songs for even volume |
| `worker.py` | Runs yt-dlp and the comparison of songs in their own process |
| `library.py`, `songtable.py` | Song list, its order, deleting and undo |
| `player.py`, `mediakeys.py`, `mpris.py` | Playback, media keys on each system |
| `metadata.py`, `details.py` | Tags and covers, and the window that edits them |
| `editor.py`, `trim.py` | Waveform editor, cutting MP3s and keeping originals |
| `style.py` | Works around a macOS memory leak |
| `updater.py`, `packages.py` | Package updates |
| `system.py` | Operating system differences |
| `packaging/` | Installers |
| `docs/` | The website, which GitHub publishes after every push |

Only download what you have the right to.

## Licence

Copyright © 2026 the yt2mp3 authors

This program is free software: you can redistribute it and/or modify it under the terms
of the GNU General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. It comes without any
warranty. See [LICENSE](LICENSE) for the details.

The installers include other free software. Its licences are installed with the app:

| System | Folder |
|---|---|
| Windows | `%LOCALAPPDATA%\Programs\yt2mp3\_internal\licenses` |
| macOS | `/Applications/yt2mp3.app/Contents/Resources/licenses` |
| Linux | `/usr/lib/yt2mp3/_internal/licenses` |
