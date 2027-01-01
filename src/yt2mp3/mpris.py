"""What yt2mp3 offers to other programs on Linux; see mediakeys.py.

The names are set by https://specifications.freedesktop.org/mpris-spec/latest/
"""

from PySide6.QtCore import ClassInfo, Property, Slot
from PySide6.QtDBus import QDBusAbstractAdaptor, QDBusObjectPath


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2"})
class Root(QDBusAbstractAdaptor):
    @Slot()
    def Raise(self):
        pass

    @Slot()
    def Quit(self):
        pass

    Identity = Property(str, lambda self: "yt2mp3")
    DesktopEntry = Property(str, lambda self: "yt2mp3")
    CanQuit = Property(bool, lambda self: False)
    CanRaise = Property(bool, lambda self: False)
    HasTrackList = Property(bool, lambda self: False)
    SupportedUriSchemes = Property("QStringList", lambda self: [])
    SupportedMimeTypes = Property("QStringList", lambda self: [])


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2.Player"})
class Player(QDBusAbstractAdaptor):
    def __init__(self, service, keys):
        super().__init__(service)
        self.keys = keys

    @Slot()
    def Next(self):
        self.keys.next.emit()

    @Slot()
    def Previous(self):
        self.keys.previous.emit()

    @Slot()
    def Play(self):
        self.keys.play.emit()

    @Slot()
    def Pause(self):
        self.keys.pause.emit()

    @Slot()
    def Stop(self):
        self.keys.pause.emit()

    @Slot()
    def PlayPause(self):
        self.keys.toggle.emit()

    @Slot("qlonglong")
    def Seek(self, offset):
        self.keys.seek.emit(max(self.keys.position() + offset / 1_000_000, 0))

    @Slot(QDBusObjectPath, "qlonglong")
    def SetPosition(self, _song, position):
        self.keys.seek.emit(position / 1_000_000)

    PlaybackStatus = Property(str, lambda self: self.keys.status())
    Metadata = Property("QVariantMap", lambda self: self.keys.metadata())
    Position = Property("qlonglong", lambda self: round(self.keys.position() * 1_000_000))
    Rate = Property(float, lambda self: 1.0)
    MinimumRate = Property(float, lambda self: 1.0)
    MaximumRate = Property(float, lambda self: 1.0)
    Volume = Property(float, lambda self: 1.0)
    CanGoNext = Property(bool, lambda self: self.keys.properties()["CanGoNext"])
    CanGoPrevious = Property(bool, lambda self: self.keys.properties()["CanGoPrevious"])
    CanPlay = Property(bool, lambda self: True)
    CanPause = Property(bool, lambda self: True)
    CanSeek = Property(bool, lambda self: self.keys.properties()["CanSeek"])
    CanControl = Property(bool, lambda self: True)
