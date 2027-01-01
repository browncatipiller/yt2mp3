"""Starts the app."""

import sys

from PySide6.QtCore import QSettings, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from yt2mp3 import __version__, mediakeys, packages, system


def require_ffmpeg() -> bool:
    """Shows an error until ffmpeg is in the PATH. False means the user gave up."""
    while missing := system.missing_tools():
        box = QMessageBox(
            QMessageBox.Icon.Critical, "yt2mp3",
            f"yt2mp3 needs ffmpeg, but {' and '.join(missing)} could not be found.",
        )
        box.setInformativeText(
            "Download ffmpeg from\n"
            f"{system.FFMPEG_URL}\n"
            "and add it to your PATH. You may need to restart yt2mp3 afterwards."
        )
        download = box.addButton("Open download page", QMessageBox.ButtonRole.ActionRole)
        retry = box.addButton("Try again", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Quit", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is download:
            QDesktopServices.openUrl(QUrl(system.FFMPEG_URL))
        elif box.clickedButton() is not retry:
            return False
    return True


def main():
    system.prepare_environment()
    packages.activate()
    from yt2mp3.window import Window  # after activate, so it uses updated packages

    app = QApplication(sys.argv)
    app.setApplicationName("yt2mp3")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName("yt2mp3")
    if not system.MACOS:  # macOS takes the icon from the app itself
        icon = QIcon(system.asset("icon.png"))
        for size in (16, 32, 48):  # drawn for these sizes
            icon.addFile(system.asset(f"icon-{size}.png"))
        app.setWindowIcon(icon)

    if "--smoke-test" in sys.argv:  # used by the build to check the finished app
        window = Window(QSettings("yt2mp3", "smoke-test"))
        if keys := mediakeys.create(window):
            window.library.use_media_keys(keys)
            keys.update(mediakeys.Playing("Test"))
            keys.update(None)
        window.show()
        QTimer.singleShot(1000, app.quit)
        sys.exit(app.exec())

    if not require_ffmpeg():
        sys.exit(1)
    window = Window(QSettings("yt2mp3", "yt2mp3"))
    try:
        if keys := mediakeys.create(window):
            window.library.use_media_keys(keys)
    except Exception as error:  # the app works without them
        window.add_line(f"Media keys are not available: {error}")
    window.show()
    window.check_for_updates()
    sys.exit(app.exec())
