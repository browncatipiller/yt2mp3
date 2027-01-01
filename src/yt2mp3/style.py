"""Works around a memory leak in the native macOS controls."""

from PySide6.QtWidgets import QLineEdit, QScrollBar, QSlider, QStyleFactory, QWidget

from yt2mp3 import system


def avoid_leaking_controls(widget: QWidget):
    """Lets Qt draw the controls that leak memory in their native macOS form.

    macOS keeps 10 to 200 KB each time Qt draws one of these. The position slider
    moves all the time, so that crashed the app after enough playback.
    """
    if not system.MACOS:
        return
    widget.fusion = QStyleFactory.create("Fusion")  # setStyle keeps no reference
    for kind in (QSlider, QLineEdit, QScrollBar):
        for control in widget.findChildren(kind):
            control.setStyle(widget.fusion)
