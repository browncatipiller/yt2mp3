"""Media keys, headphone buttons and the system's own playback controls.

Every system has its own way: the Now Playing centre on macOS, the media transport
controls on Windows and MPRIS on Linux.
"""

import datetime
import os
import sys
import tempfile
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal


@dataclass
class Playing:
    """What the system shows."""
    title: str
    artist: str = ""
    album: str = ""
    seconds: float = 0
    position: float = 0
    playing: bool = False
    cover: bytes = b""
    can_go_next: bool = False
    can_go_previous: bool = False


class MediaKeys(QObject):
    """The signals may come from another thread, so connect them to QObject methods."""

    play = Signal()
    pause = Signal()
    toggle = Signal()
    next = Signal()
    previous = Signal()
    seek = Signal(float)  # to this second

    def update(self, playing: Playing | None):
        """Shows a song, or nothing."""


def create(parent: QObject) -> MediaKeys | None:
    """Returns None on systems without media controls."""
    if sys.platform == "darwin":
        return MacKeys(parent)
    if sys.platform == "win32":
        return WindowsKeys(parent)
    from PySide6.QtDBus import QDBusConnection
    return LinuxKeys(parent) if QDBusConnection.sessionBus().isConnected() else None


class MacKeys(MediaKeys):
    def __init__(self, parent=None):
        super().__init__(parent)
        import MediaPlayer

        self.api = MediaPlayer
        self.center = MediaPlayer.MPNowPlayingInfoCenter.defaultCenter()
        self.commands = MediaPlayer.MPRemoteCommandCenter.sharedCommandCenter()
        self.handlers = []  # macOS doesn't keep them alive for us
        for command, signal in (
            (self.commands.playCommand(), self.play),
            (self.commands.pauseCommand(), self.pause),
            (self.commands.togglePlayPauseCommand(), self.toggle),
            (self.commands.nextTrackCommand(), self.next),
            (self.commands.previousTrackCommand(), self.previous),
        ):
            self.handle(command, lambda _event, signal=signal: signal.emit())
        self.handle(
            self.commands.changePlaybackPositionCommand(),
            lambda event: self.seek.emit(event.positionTime()),
        )

    def handle(self, command, action):
        def handler(event):
            action(event)
            return self.api.MPRemoteCommandHandlerStatusSuccess

        command.setEnabled_(True)
        self.handlers.append((command.addTargetWithHandler_(handler), handler))

    def update(self, playing):
        api = self.api
        if playing is None:
            self.center.setNowPlayingInfo_(None)
            self.center.setPlaybackState_(api.MPNowPlayingPlaybackStateStopped)
            return
        info = {
            api.MPMediaItemPropertyTitle: playing.title,
            api.MPMediaItemPropertyArtist: playing.artist,
            api.MPMediaItemPropertyAlbumTitle: playing.album,
            api.MPMediaItemPropertyPlaybackDuration: playing.seconds,
            api.MPNowPlayingInfoPropertyElapsedPlaybackTime: playing.position,
            api.MPNowPlayingInfoPropertyPlaybackRate: 1.0 if playing.playing else 0.0,
        }
        if artwork := self.artwork(playing.cover):
            info[api.MPMediaItemPropertyArtwork] = artwork
        self.center.setNowPlayingInfo_(info)
        self.center.setPlaybackState_(
            api.MPNowPlayingPlaybackStatePlaying if playing.playing
            else api.MPNowPlayingPlaybackStatePaused
        )
        self.commands.nextTrackCommand().setEnabled_(playing.can_go_next)
        self.commands.previousTrackCommand().setEnabled_(playing.can_go_previous)

    def artwork(self, cover: bytes):
        from AppKit import NSImage
        from Foundation import NSData

        if not cover:
            return None
        image = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(cover, len(cover)))
        if image is None:
            return None
        return self.api.MPMediaItemArtwork.alloc().initWithBoundsSize_requestHandler_(
            image.size(), lambda _size: image
        )


class WindowsKeys(MediaKeys):
    def __init__(self, parent=None):
        super().__init__(parent)
        from winrt.windows import media
        from winrt.windows.media.playback import MediaPlayer

        self.api = media
        # This player never plays; it is how a desktop program gets the controls.
        self.player = MediaPlayer()
        self.player.command_manager.is_enabled = False
        self.controls = self.player.system_media_transport_controls
        self.controls.is_play_enabled = self.controls.is_pause_enabled = True
        self.controls.add_button_pressed(self.pressed)
        self.controls.add_playback_position_change_requested(self.moved)

    def pressed(self, _sender, event):
        button = self.api.SystemMediaTransportControlsButton
        signal = {
            button.PLAY: self.play, button.PAUSE: self.pause,
            button.NEXT: self.next, button.PREVIOUS: self.previous,
        }.get(event.button)
        if signal:
            signal.emit()

    def moved(self, _sender, event):
        self.seek.emit(event.requested_playback_position.total_seconds())

    def update(self, playing):
        status = self.api.MediaPlaybackStatus
        shown = self.controls.display_updater
        if playing is None:
            shown.clear_all()
            shown.update()
            self.controls.playback_status = status.CLOSED
            self.controls.is_enabled = False
            return
        self.controls.is_enabled = True
        self.controls.is_next_enabled = playing.can_go_next
        self.controls.is_previous_enabled = playing.can_go_previous
        self.controls.playback_status = status.PLAYING if playing.playing else status.PAUSED
        shown.type = self.api.MediaPlaybackType.MUSIC
        shown.music_properties.title = playing.title
        shown.music_properties.artist = playing.artist
        shown.music_properties.album_title = playing.album
        if playing.cover:
            shown.thumbnail = self.picture(playing.cover)
        shown.update()
        times = self.api.SystemMediaTransportControlsTimelineProperties()
        times.start_time = times.min_seek_time = datetime.timedelta()
        times.end_time = times.max_seek_time = datetime.timedelta(seconds=playing.seconds)
        times.position = datetime.timedelta(seconds=playing.position)
        self.controls.update_timeline_properties(times)

    def picture(self, cover: bytes):
        from winrt.windows.storage import streams

        stream = streams.InMemoryRandomAccessStream()
        writer = streams.DataWriter(stream.get_output_stream_at(0))
        writer.write_bytes(cover)
        # In memory, so this is done right away; the reference keeps it going.
        self.storing = writer.store_async()
        self.writer = writer
        return streams.RandomAccessStreamReference.create_from_stream(stream)


class LinuxKeys(MediaKeys):
    PATH = "/org/mpris/MediaPlayer2"
    PLAYER = "org.mpris.MediaPlayer2.Player"

    def __init__(self, parent=None):
        super().__init__(parent)
        from PySide6.QtDBus import QDBusConnection

        from yt2mp3 import mpris

        self.playing = None
        self.number = 0  # of the song, because each needs its own id
        self.position = lambda: 0.0  # the current second; set by the library
        self.folder = tempfile.TemporaryDirectory(prefix="yt2mp3-", ignore_cleanup_errors=True)
        self.service = QObject(self)
        self.adaptors = mpris.Root(self.service), mpris.Player(self.service, self)
        self.bus = QDBusConnection.sessionBus()
        self.bus.registerObject(self.PATH, self.service)
        name = "org.mpris.MediaPlayer2.yt2mp3"
        if not self.bus.registerService(name):  # another copy is running
            self.bus.registerService(f"{name}.instance{os.getpid()}")

    def update(self, playing):
        from PySide6.QtDBus import QDBusMessage

        old, self.playing = self.playing, playing
        if playing and (not old or (old.title, old.cover) != (playing.title, playing.cover)):
            self.number += 1
            with open(self.cover_file(), "wb") as file:
                file.write(playing.cover)
        message = QDBusMessage.createSignal(
            self.PATH, "org.freedesktop.DBus.Properties", "PropertiesChanged"
        )
        # A list with text in it, because an empty one would get the wrong type.
        message.setArguments([self.PLAYER, self.properties(), ["MinimumRate"]])
        self.bus.send(message)

    def cover_file(self) -> str:
        return os.path.join(self.folder.name, f"cover{self.number}")

    def properties(self) -> dict:
        song = self.playing
        return {
            "PlaybackStatus": self.status(), "Metadata": self.metadata(),
            "CanGoNext": bool(song and song.can_go_next),
            "CanGoPrevious": bool(song and song.can_go_previous),
            "CanSeek": bool(song),
        }

    def status(self) -> str:
        if not self.playing:
            return "Stopped"
        return "Playing" if self.playing.playing else "Paused"

    def metadata(self) -> dict:
        from PySide6.QtDBus import QDBusObjectPath

        song = self.playing
        if not song:
            return {}
        data = {
            "mpris:trackid": QDBusObjectPath(f"/yt2mp3/song{self.number}"),
            "mpris:length": round(song.seconds * 1_000_000),
            "xesam:title": song.title,
        }
        if song.artist:
            data["xesam:artist"] = [song.artist]
        if song.album:
            data["xesam:album"] = song.album
        if song.cover:
            data["mpris:artUrl"] = f"file://{self.cover_file()}"
        return data
