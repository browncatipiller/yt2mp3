"""Searches YouTube, and the window that shows what it found."""

import html
import json
import re
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, QProcess, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from yt2mp3 import system
from yt2mp3.metadata import clock, crop, video_ids
from yt2mp3.preview import Preview
from yt2mp3.style import avoid_leaking_controls

PAGE = 20
PICTURE = QSize(96, 54)
LINK = re.compile(r"(\w+://|[\w-]+(\.[\w-]+)*\.[a-z]{2,}/)\S+$", re.IGNORECASE)
FIELDS = "%(.{id,title,channel,duration,view_count,live_status})j"


def is_link(text: str) -> bool:
    return bool(LINK.match(text.strip()))


@dataclass
class Result:
    id: str
    title: str
    channel: str
    seconds: float
    views: int

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.id}"


def parse(line: str) -> Result | None:
    """Reads a line that yt-dlp printed. Live streams give None."""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    if not data.get("id") or data.get("live_status") in ("is_live", "is_upcoming"):
        return None
    return Result(
        data["id"], data.get("title") or data["id"], data.get("channel") or "",
        data.get("duration") or 0, data.get("view_count") or 0,
    )


def short(count: int) -> str:
    """1234567 as 1.2M."""
    for size, letter in ((10**9, "B"), (10**6, "M"), (10**3, "K")):
        if count >= size:
            value = count / size
            return f"{value:.0f}{letter}" if value >= 10 else f"{value:.1f}{letter}"
    return str(count) if count else ""


class Search(QObject):
    """Runs yt-dlp in its own process, like downloads."""

    found = Signal(object)  # a Result
    finished = Signal(str)  # an error message, or empty

    def __init__(self, parent=None):
        super().__init__(parent)
        self.process = None

    def start(self, text: str, page: int = 0):
        self.stop()
        process = self.process = QProcess(self)
        process.readyReadStandardOutput.connect(lambda: self.read(process))
        process.finished.connect(lambda code, _: self.finish(process, code))
        process.errorOccurred.connect(lambda error: self.fail(process, error))
        program, *prefix = system.worker_command()
        first, last = page * PAGE + 1, (page + 1) * PAGE
        process.start(program, [
            *prefix, "--ignore-config", "--color", "never", "--encoding", "utf-8",
            "--flat-playlist", "--playlist-items", f"{first}-{last}", "--print", FIELDS,
            "--batch-file", "-",
        ])
        # Not as an argument, because Qt splits letters like é in those on macOS.
        process.write(f"ytsearch{last}:{text}\n".encode())
        process.closeWriteChannel()

    def stop(self):
        process, self.process = self.process, None
        if process and process.state() != QProcess.ProcessState.NotRunning:
            process.kill()
            process.waitForFinished(2000)

    # A process that was stopped may still report something, which no longer counts.

    def read(self, process):
        while process is self.process and process.canReadLine():
            line = process.readLine().data().decode("utf-8", "replace")
            if result := parse(line):
                self.found.emit(result)

    def finish(self, process, code: int):
        if process is not self.process:
            return
        self.read(process)
        self.process = None
        lines = process.readAllStandardError().data().decode("utf-8", "replace").splitlines()
        error = "\n".join(line for line in lines if line.startswith("ERROR"))
        self.finished.emit((error or "The search failed.") if code else "")

    def fail(self, process, error):
        if process is self.process and error == QProcess.ProcessError.FailedToStart:
            self.process = None
            self.finished.emit(f"Could not start yt-dlp: {process.errorString()}")


class SearchWindow(QDialog):
    known_ids = Signal(set)

    def __init__(self, text: str, folder: str, kind: str = "MP3", parent: QWidget | None = None,
                 queued: set[str] = frozenset(), volume: float = 0.6):
        super().__init__(parent)
        self.setWindowTitle("Search YouTube")
        self.resize(920, 640)
        self.results = []  # one per row
        self.known = set()  # the videos that are in the folder already
        self.queued = queued  # and those that will be
        self.page = 0
        self.searched = ""

        self.text = QLineEdit(text, clearButtonEnabled=True)
        self.search_button = QPushButton("Search", clicked=lambda: self.new_search())
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Title", "Channel", "Length", "Views", "", ""])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setIconSize(PICTURE)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(PICTURE.height() + 8)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 170), (2, 70), (3, 70), (4, 110), (5, 100)):
            self.table.setColumnWidth(column, width)
        self.preview = Preview(volume)
        self.status = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        self.more = QPushButton("More results", clicked=lambda: self.next_page())
        self.cancel = QPushButton("Cancel", clicked=lambda: self.reject())
        self.download = QPushButton("Download", clicked=lambda: self.accept())
        for button in (self.search_button, self.more, self.cancel, self.download):
            button.setAutoDefault(False)  # Enter searches
        self.download.setToolTip(f"Saves as {kind} in {folder}")

        top = QHBoxLayout()
        top.addWidget(self.text, 1)
        top.addWidget(self.search_button)
        bottom = QHBoxLayout()
        for widget in (self.more, self.cancel, self.download):
            bottom.addWidget(widget)
        bottom.insertStretch(1)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.preview)
        layout.addWidget(self.status)
        layout.addLayout(bottom)
        avoid_leaking_controls(self)

        self.network = QNetworkAccessManager(self)
        self.network.finished.connect(self.show_picture)
        self.search = Search(self)
        self.search.found.connect(self.add)
        self.search.finished.connect(self.show_finished)
        self.text.returnPressed.connect(self.new_search)
        self.table.cellClicked.connect(self.toggle)
        self.known_ids.connect(self.show_known)
        self.preview.changed.connect(self.show_preview)
        self.preview.failed.connect(self.status.setText)
        self.finished.connect(lambda _: self.close_down())
        # Reading every file can take a moment in a large folder.
        self.reader = threading.Thread(target=self.read_known, args=(folder,), daemon=True)
        self.reader.start()
        self.new_search()

    def close_down(self):
        self.search.stop()
        self.preview.close_files()

    def read_known(self, folder: str):
        ids = video_ids(folder)
        try:
            self.known_ids.emit(ids)
        except RuntimeError:
            pass  # the window is gone

    # Searching

    def new_search(self):
        text = self.text.text().strip()
        if not text:
            return
        # Ticked results stay, so songs from several searches can be downloaded together.
        for row in reversed(range(len(self.results))):
            if not self.is_ticked(row) and self.results[row].id != self.preview.video:
                self.table.removeRow(row)
                del self.results[row]
        self.searched = text
        self.start(0)

    def next_page(self):
        self.start(self.page + 1)

    def start(self, page: int):
        self.page = page
        self.before = len(self.results)
        self.status.setText("Searching…")
        self.more.setEnabled(False)
        self.search.start(self.searched, page)
        self.update_button()

    def show_finished(self, error: str):
        found = len(self.results) - self.before
        self.more.setEnabled(not error and found > 0)
        if error:
            self.status.setText(error[-500:])
        elif found:
            self.status.setText("Click the songs you want.")
        else:
            self.status.setText("Nothing more was found." if self.page else "Nothing was found.")

    def add(self, result: Result):
        if any(result.id == other.id for other in self.results):
            return
        row = len(self.results)
        self.results.append(result)
        self.table.insertRow(row)
        length = clock(result.seconds) if result.seconds else ""
        for column, text in enumerate(
            (result.title, result.channel, length, short(result.views), "")
        ):
            item = QTableWidgetItem(text)
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            # Marked up here, or Qt would read markup in the title itself.
            item.setToolTip(f"<span>{html.escape(text)}</span>" if text else "")
            self.table.setItem(row, column, item)
        self.table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
        listen = QPushButton("Listen", clicked=lambda: self.listen(result))
        listen.setAutoDefault(False)
        listen.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        cell = QWidget()  # keeps the button from filling the row
        centered = QHBoxLayout(cell)
        centered.setContentsMargins(4, 0, 4, 0)
        centered.addWidget(listen)
        self.table.setCellWidget(row, 5, cell)
        self.mark(row)
        self.load_picture(result.id)

    # Listening

    def listen(self, result: Result):
        if self.preview.video == result.id:
            self.preview.stop()
        else:
            self.preview.play(result.id, result.url, result.title)

    def music_started(self, playing: bool):
        """The main player was started with a media key."""
        if playing:
            self.preview.stop()

    def listen_button(self, row: int) -> QPushButton:
        return self.table.cellWidget(row, 5).findChild(QPushButton)

    def show_preview(self):
        for row, result in enumerate(self.results):
            text = "Listen"
            if result.id == self.preview.video:
                text = "Loading…" if self.preview.loading else "Stop"
            self.listen_button(row).setText(text)

    # Pictures

    def load_picture(self, video: str):
        request = QNetworkRequest(QUrl(f"https://i.ytimg.com/vi/{video}/mqdefault.jpg"))
        request.setTransferTimeout(15_000)
        self.network.get(request).setProperty("video", video)

    def show_picture(self, reply: QNetworkReply):
        video = reply.property("video")
        image = QImage.fromData(reply.readAll())
        reply.deleteLater()
        row = next((n for n, result in enumerate(self.results) if result.id == video), None)
        if row is None or image.isNull():
            return
        picture = crop(image, PICTURE.width() * 2, PICTURE.height() * 2)
        self.table.item(row, 0).setIcon(QIcon(QPixmap.fromImage(picture)))

    # Choosing

    def is_ticked(self, row: int) -> bool:
        return self.table.item(row, 0).checkState() == Qt.CheckState.Checked

    def toggle(self, row: int, _column: int):
        state = Qt.CheckState.Unchecked if self.is_ticked(row) else Qt.CheckState.Checked
        self.table.item(row, 0).setCheckState(state)
        self.update_button()

    def chosen(self) -> list[Result]:
        return [result for row, result in enumerate(self.results) if self.is_ticked(row)]

    def update_button(self):
        count = len(self.chosen())
        self.download.setText(f"Download {count}" if count else "Download")
        self.download.setEnabled(count > 0)

    def show_known(self, ids: set):
        self.known = ids
        for row in range(len(self.results)):
            self.mark(row)

    def mark(self, row: int):
        video = self.results[row].id
        text = "In this folder" if video in self.known else "In the queue"
        known = video in self.known or video in self.queued
        self.table.item(row, 4).setText(text if known else "")
