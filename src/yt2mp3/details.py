"""The window for editing a song's title, artist, album and cover."""

from contextlib import nullcontext
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from yt2mp3.metadata import read_cover, read_track, write_details
from yt2mp3.style import avoid_leaking_controls

LARGEST = 1500  # pixels


class Details(QDialog):
    def __init__(self, path: str, parent: QWidget | None = None, closed=nullcontext):
        super().__init__(parent)
        self.closed = closed  # the player lets go of the file within closed()
        self.setWindowTitle(f"Edit {Path(path).stem}")
        self.path = path
        self.before = None  # what save() replaced, for undoing it
        self.track = read_track(path)
        self.new_cover = None  # bytes; empty removes the cover

        self.title = QLineEdit(self.track.title)
        self.artist = QLineEdit(self.track.artist)
        self.album = QLineEdit(self.track.album)
        self.cover = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(240, 150)
        self.choose = QPushButton("Choose picture…", clicked=lambda: self.choose_cover())
        self.remove = QPushButton("Remove picture", clicked=lambda: self.set_cover(b""))
        for button in (self.choose, self.remove):
            button.setAutoDefault(False)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)

        side = QVBoxLayout()
        side.addWidget(self.choose)
        side.addWidget(self.remove)
        side.addStretch()
        picture = QHBoxLayout()
        picture.addWidget(self.cover)
        picture.addLayout(side)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow("Title", self.title)
        form.addRow("Artist", self.artist)
        form.addRow("Album", self.album)
        form.addRow("Cover", picture)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addStretch()
        layout.addWidget(self.buttons)
        self.setMinimumWidth(520)
        avoid_leaking_controls(self)
        self.show_cover(read_cover(path))

    def choose_cover(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose a picture", "", "Pictures (*.jpg *.jpeg *.png *.webp *.gif *.bmp)"
        )
        if path:
            self.load_cover(path)

    def load_cover(self, path: str):
        try:
            data = as_cover(Path(path).read_bytes())
        except OSError:
            data = b""
        if data:
            self.set_cover(data)
        else:
            QMessageBox.warning(self, "yt2mp3", f"{Path(path).name} can't be read.")

    def set_cover(self, data: bytes):
        self.new_cover = data
        self.show_cover(data)

    def show_cover(self, data: bytes):
        image = QImage.fromData(data) if data else QImage()
        self.remove.setEnabled(not image.isNull())
        if image.isNull():
            self.cover.setPixmap(QPixmap())
            return self.cover.setText("No picture")
        pixmap = QPixmap.fromImage(image.scaled(
            self.cover.size() * 2, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        ))
        pixmap.setDevicePixelRatio(2)
        self.cover.setPixmap(pixmap)

    def save(self):
        changes = {}
        for name in ("title", "artist", "album"):
            text = getattr(self, name).text().strip()
            if text != getattr(self.track, name):
                changes[name] = text
        if self.new_cover is not None:
            changes["cover"] = self.new_cover
        if not changes:
            return self.reject()
        try:
            with self.closed():
                self.before = write_details(self.path, **changes)
        except Exception as error:  # shown to the user, who can try again
            return QMessageBox.warning(self, "yt2mp3", f"Could not save: {error}")
        self.accept()


def as_cover(data: bytes) -> bytes:
    """A picture as JPEG or PNG, the kinds that all players show. Empty if damaged."""
    image = QImage.fromData(data)
    if image.isNull():
        return b""
    small = max(image.width(), image.height()) <= LARGEST
    if small and data.startswith((b"\xff\xd8\xff", b"\x89PNG")):
        return data
    if not small:
        image = image.scaled(
            LARGEST, LARGEST, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG" if image.hasAlphaChannel() else "JPEG", 92)
    return buffer.data().data()
