"""The main window."""

import threading
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices, QImage, QKeySequence, QShortcut, QTextBlockFormat, QTextCharFormat,
    QTextCursor, QTextDocument, QTextImageFormat,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMenu, QMessageBox, QProgressBar, QPushButton, QSplitter, QTextEdit, QVBoxLayout, QWidget,
)

from yt2mp3 import updater
from yt2mp3.downloader import Downloader
from yt2mp3.library import Library
from yt2mp3.metadata import VIDEO_ID, read_track
from yt2mp3.numbering import next_number
from yt2mp3.search import SearchWindow, is_link
from yt2mp3.style import avoid_leaking_controls

COVER_HEIGHT = 54


@dataclass(frozen=True)
class Job:
    """Something to download, with the settings from when it was added."""

    url: str
    title: str
    folder: str
    playlist: bool
    video: bool
    number: bool


class Window(QWidget):
    updated = Signal(list)

    def __init__(self, settings: QSettings):
        super().__init__(windowTitle="yt2mp3")
        self.resize(880, 780)
        self.settings = settings
        self.count = 0
        self.job = None  # being downloaded
        self.queue = []  # the jobs after it
        self.cancelled = self.errors = False
        self.last = str(settings.value("last", ""))

        self.url = QLineEdit(placeholderText="Paste a YouTube link, or type to search", clearButtonEnabled=True)
        music = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation)
        self.folder = QLineEdit(readOnly=True)
        self.folder.setText(str(settings.value("folder", music)))
        self.playlist = QCheckBox("Download whole playlist")
        self.number = QCheckBox("Number files")
        self.number.setChecked(settings.value("number", False, type=bool))
        self.video = QCheckBox("Download as MP4 video")
        self.status = QLabel("Ready", textFormat=Qt.TextFormat.PlainText)
        self.bar = QProgressBar()
        self.queue_button = QPushButton(clicked=lambda: self.show_queue())
        self.cancel_button = QPushButton("Cancel", clicked=lambda: self.cancel())
        self.library = Library(settings.value("volume", 80, type=int))
        player = self.library.player
        player.shuffle.setChecked(settings.value("shuffle", False, type=bool))
        player.set_repeat(str(settings.value("repeat", "off")))
        self.log = QTextEdit(readOnly=True)
        self.undo_button = QPushButton("Undo", clicked=lambda: self.library.undo())
        self.play_button = QPushButton("Play last", clicked=self.play_last)
        self.play_button.setEnabled(Path(self.last).is_file())
        self.dark = QCheckBox("Dark mode")
        self.even = QCheckBox("Even volume")
        self.even.setToolTip("Plays all songs equally loud. The files don't change.")
        self.even.setChecked(settings.value("even", False, type=bool))
        self.library.set_even(self.even.isChecked())
        self.lyrics = QCheckBox("Lyrics")
        self.lyrics.setChecked(settings.value("lyrics", False, type=bool))
        panel = self.library.lyrics
        panel.online.setChecked(settings.value("lyrics-online", False, type=bool))
        self.library.karaoke.voice = settings.value("karaoke-voice", False, type=bool)
        panel.setVisible(self.lyrics.isChecked())
        self.button = QPushButton("Download", default=True, clicked=lambda: self.start())

        self.arrange()
        avoid_leaking_controls(self)
        self.restore_theme()
        self.connect_signals()
        self.library.show_folder(self.folder.text())
        self.show_undo()
        self.update_queue()

    def arrange(self):
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder)
        folder_row.addWidget(QPushButton("Choose…", clicked=self.choose_folder))
        options = QHBoxLayout()
        for option in (self.playlist, self.number, self.video):
            options.addWidget(option)
        options.addStretch()
        self.form = QWidget()
        form = QFormLayout(self.form)
        form.setContentsMargins(0, 0, 0, 6)  # macOS clips the checkboxes without this
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        form.addRow("Link", self.url)
        form.addRow("Save to", folder_row)
        form.addRow("", options)

        splitter = QSplitter(Qt.Orientation.Vertical, childrenCollapsible=False)
        splitter.addWidget(self.library)
        splitter.addWidget(self.log)
        splitter.setSizes([460, 110])

        buttons = QHBoxLayout()
        buttons.addWidget(QPushButton("Open folder", clicked=self.open_folder))
        buttons.addWidget(self.play_button)
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.dark)
        buttons.addWidget(self.even)
        buttons.addWidget(self.lyrics)
        buttons.addStretch()
        buttons.addWidget(self.button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.form)
        layout.addWidget(self.status)
        progress = QHBoxLayout()
        progress.addWidget(self.bar, 1)
        progress.addWidget(self.queue_button)
        progress.addWidget(self.cancel_button)
        layout.addLayout(progress)
        layout.addWidget(splitter, 1)
        layout.addLayout(buttons)

    def restore_theme(self):
        # Follow the system until the user picks a mode.
        if self.settings.contains("dark"):
            self.dark.setChecked(self.settings.value("dark", type=bool))
            self.set_dark(self.dark.isChecked())
        else:
            scheme = QApplication.styleHints().colorScheme()
            self.dark.setChecked(scheme == Qt.ColorScheme.Dark)

    def connect_signals(self):
        self.url.returnPressed.connect(self.start)
        self.url.textChanged.connect(self.detect_playlist)
        self.url.textChanged.connect(self.name_button)
        # Numbers keep a playlist in order, so suggest them.
        self.playlist.toggled.connect(lambda on: on and self.number.setChecked(True))
        self.number.clicked.connect(lambda on: self.settings.setValue("number", on))
        self.dark.toggled.connect(self.set_dark)
        self.even.toggled.connect(self.library.set_even)
        self.even.toggled.connect(lambda on: self.settings.setValue("even", on))
        self.lyrics.toggled.connect(self.library.lyrics.setVisible)
        self.lyrics.toggled.connect(lambda on: self.settings.setValue("lyrics", on))
        self.library.lyrics.lookups_changed.connect(
            lambda on: self.settings.setValue("lyrics-online", on)
        )
        self.library.karaoke.voice_changed.connect(
            lambda on: self.settings.setValue("karaoke-voice", on)
        )
        self.library.refreshed.connect(self.show_next_number)
        self.library.player.failed.connect(self.add_line)
        self.library.message.connect(self.add_line)
        self.library.renamed.connect(self.follow_last)
        self.library.undo_changed.connect(self.show_undo)
        QShortcut(QKeySequence(QKeySequence.StandardKey.Undo), self, self.library.undo)
        self.library.player.order_changed.connect(self.save_order)
        self.library.player.volume.valueChanged.connect(
            lambda volume: self.settings.setValue("volume", volume)
        )
        self.updated.connect(self.show_updated)

        self.downloader = Downloader(self)
        self.downloader.video.connect(self.show_video)
        self.downloader.progress.connect(self.show_progress)
        self.downloader.converting.connect(self.show_busy)
        self.downloader.saved.connect(self.show_saved)
        self.downloader.message.connect(self.add_line)
        self.downloader.finished.connect(self.show_finished)

    # Updates

    def check_for_updates(self):
        """Updates yt-dlp and others in the background; downloads wait for it."""
        def work():
            try:
                lines = updater.update()
            except Exception as error:  # being offline must not stop the app
                lines = [f"Could not update packages: {error}"]
            self.updated.emit(lines)

        self.button.setEnabled(False)
        self.status.setText("Checking for updates…")
        self.show_busy()
        threading.Thread(target=work, daemon=True).start()

    def show_updated(self, lines: list[str]):
        for line in lines:
            self.add_line(line)
        self.status.setText("Ready")
        self.show_progress(0)
        self.button.setEnabled(True)

    # Actions

    def set_dark(self, dark: bool):
        scheme = Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light
        QApplication.styleHints().setColorScheme(scheme)
        self.settings.setValue("dark", dark)

    def detect_playlist(self, url: str):
        if "/playlist?" in url:
            self.playlist.setChecked(True)

    def show_next_number(self):
        self.number.setText(f"Number files (next: {next_number(self.library.folder):03})")

    def choose_folder(self):
        # The system dialogs can create a new folder too.
        if folder := QFileDialog.getExistingDirectory(
            self, "Choose or create a folder", self.folder.text()
        ):
            self.folder.setText(folder)
            self.settings.setValue("folder", folder)
            self.library.show_folder(folder)

    def open_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder.text()))

    def show_undo(self):
        history = self.library.history
        self.undo_button.setText(f"Undo {history[-1][0]}" if history else "Undo")
        self.undo_button.setEnabled(bool(history))

    def save_order(self):
        self.settings.setValue("shuffle", self.library.player.shuffle.isChecked())
        self.settings.setValue("repeat", self.library.player.repeat)

    def follow_last(self, renames: dict):
        self.last = renames.get(self.last, self.last)
        self.settings.setValue("last", self.last)

    def play_last(self):
        if not Path(self.last).is_file():
            self.play_button.setEnabled(False)
            self.add_line(f"{Path(self.last).name} was moved or deleted")
        elif self.last.lower().endswith(".mp4"):
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.last))
        else:
            self.library.play(self.last)

    def name_button(self):
        text = self.url.text().strip()
        self.button.setText("Search" if text and not is_link(text) else "Download")

    def start(self):
        text = self.url.text().strip()
        if not text or not self.button.isEnabled():
            return
        if is_link(text):
            self.add_jobs([(text, text)], playlist=self.playlist.isChecked())
            self.url.clear()  # ready for the next one
        else:
            self.search(text)

    def search(self, text: str):
        folder, media = self.folder.text(), self.library.player.media
        kind = "MP4" if self.video.isChecked() else "MP3"
        jobs = [job for job in (self.job, *self.queue) if job and job.folder == folder]
        queued = {match[1] for job in jobs if (match := VIDEO_ID.match(job.url))}
        results = SearchWindow(
            text, folder, kind, self, queued, self.library.player.chosen_volume()
        )
        # Only one of the two players at a time.
        was_playing = media.isPlaying()
        results.preview.started.connect(media.pause)
        media.playingChanged.connect(results.music_started)
        if results.exec() == QDialog.DialogCode.Accepted:
            self.add_jobs([(result.url, result.title) for result in results.chosen()])
            self.url.clear()
        if was_playing and self.library.player.path and not media.isPlaying():
            media.play()
        results.deleteLater()

    # Queue

    def add_jobs(self, links: list[tuple[str, str]], playlist: bool = False):
        idle = self.job is None and not self.queue
        for url, title in links:
            job = Job(
                url, title, self.folder.text(), playlist,
                self.video.isChecked(), self.number.isChecked(),
            )
            if job in (self.job, *self.queue):
                self.add_line(f"{title} is already in the queue.")
            else:
                self.queue.append(job)
        if idle and self.queue:
            self.count = 0
            self.errors = False
            self.log.clear()
            self.next_job()
        self.update_queue()

    def next_job(self):
        """Starts the first job that is waiting, or shows that all are done."""
        self.job = None
        self.library.downloading = ""
        while self.queue:
            job = self.queue.pop(0)
            # Only now, because the songs before it have their numbers.
            number = next_number(job.folder) if job.number else None
            if number and number > 999:
                self.errors = True
                self.add_line(f"{job.title}: this folder already has a file numbered 999.")
                continue
            self.job, self.cancelled = job, False
            self.library.downloading = job.folder
            self.status.setText("Fetching information…")
            self.show_busy()
            self.update_queue()
            self.downloader.start(
                [job.url], job.folder, playlist=job.playlist, video=job.video, number=number,
            )
            return
        outcome = "Finished with errors" if self.errors else (
            "Cancelled" if self.cancelled else "Done"
        )
        self.status.setText(f"{outcome}, {self.count} saved")
        self.show_progress(100 if outcome == "Done" else 0)
        self.update_queue()

    def cancel(self):
        """Stops the current download; the queue continues."""
        if self.downloader.running:
            self.cancelled = True
            self.cancel_button.setEnabled(False)
            self.status.setText("Cancelling…")
            self.downloader.cancel()

    def update_queue(self):
        self.queue_button.setText(f"Queue: {len(self.queue)}")
        self.queue_button.setVisible(bool(self.queue))
        self.cancel_button.setVisible(self.job is not None)
        self.cancel_button.setEnabled(self.job is not None and not self.cancelled)
        self.cancel_button.setToolTip("Stops this download. The queue continues.")

    def show_queue(self):
        menu = self.queue_menu()
        corner = self.queue_button.rect().bottomLeft()
        chosen = menu.exec(self.queue_button.mapToGlobal(corner))
        menu.deleteLater()
        if chosen:
            chosen.data()()

    def queue_menu(self) -> QMenu:
        """The data of each action is the function to call."""
        menu = QMenu(self)
        for job in self.queue[:25]:
            title = job.title if len(job.title) <= 60 else job.title[:59] + "…"
            action = menu.addAction("Remove " + title.replace("&", "&&"))
            action.setData(lambda job=job: self.remove_job(job))
        if len(self.queue) > 25:
            menu.addAction(f"and {len(self.queue) - 25} more").setEnabled(False)
        menu.addSeparator()
        menu.addAction("Cancel everything").setData(self.cancel_all)
        return menu

    def remove_job(self, job: Job):
        if job in self.queue:  # it may have started while the menu was open
            self.queue.remove(job)
        self.update_queue()

    def cancel_all(self):
        self.queue.clear()
        self.update_queue()
        self.cancel()

    # Download events

    def show_video(self, title: str):
        if not self.cancelled:
            self.status.setText(title)

    def show_progress(self, percent: int):
        self.bar.setRange(0, 100)
        self.bar.setValue(percent)

    def show_busy(self):
        self.bar.setRange(0, 0)

    def show_saved(self, path: str):
        self.count += 1
        self.last = path
        self.settings.setValue("last", path)
        self.play_button.setEnabled(True)
        self.add_line(f"Saved {Path(path).name}", read_track(path).cover)
        self.library.show_folder(self.folder.text())

    def show_finished(self, ok: bool):
        self.errors = self.errors or not (ok or self.cancelled)
        # Not at once, because the process that reports this is still ending. Until then
        # the job stays, so a link that is added now waits for its turn.
        QTimer.singleShot(0, self.next_job)

    def add_line(self, text: str, cover: QImage | None = None):
        """Adds a line to the log, with an optional cover in front of the text."""
        document = self.log.document()
        cursor = QTextCursor(document)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not document.isEmpty():
            cursor.insertBlock()
        spacing = QTextBlockFormat()
        spacing.setBottomMargin(6)
        cursor.setBlockFormat(spacing)
        if cover and not cover.isNull():
            name = f"cover-{cover.cacheKey()}"
            document.addResource(
                QTextDocument.ResourceType.ImageResource, QUrl(name), cover
            )
            image = QTextImageFormat()
            image.setName(name)
            image.setWidth(cover.width() * COVER_HEIGHT / cover.height())
            image.setHeight(COVER_HEIGHT)
            image.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
            cursor.insertImage(image)
            text = "  " + text
        cursor.insertText(text, QTextCharFormat())
        bar = self.log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def closeEvent(self, event):
        if self.job or self.queue:
            waiting = f" and {len(self.queue)} waiting" if self.queue else ""
            answer = QMessageBox.question(
                self, self.windowTitle(),
                f"A download is running{waiting}. Stop and quit?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                return event.ignore()
            self.queue.clear()
            if self.downloader.running:
                self.downloader.stop()
        self.library.karaoke.close()
        self.library.loudness.stop()
        self.library.player.clear()  # this saves its lyrics
        self.library.loudness.save()
        event.accept()
