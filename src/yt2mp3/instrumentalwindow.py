"""The window that finds an instrumental and makes it fit the song."""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from mutagen.mp3 import MP3
from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDoubleSpinBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from yt2mp3 import instrumental, system, trim
from yt2mp3.downloader import javascript
from yt2mp3.lyrics import song_name
from yt2mp3.metadata import VIDEO_ID, clock, load_tags, read_track
from yt2mp3.preview import Preview
from yt2mp3.search import Result, Search
from yt2mp3.style import avoid_leaking_controls

BATCH = 4  # how many to compare at first, and with each "Try more"
AT_ONCE = 2
LONGER = 90  # seconds that the length may differ
GOOD, FAIR = 80, 50  # percent of the song that lines up
SAME = 0.85  # so alike that the voice must be in it too; without it, 0.74 was the most
WITHOUT_VOICE = re.compile(r"instrumental|karaoke|backing|playback|no vocals|without vocals", re.I)


@dataclass
class Candidate:
    result: Result
    state: str = "Waiting…"
    file: str = ""
    match: dict = field(default_factory=dict)  # see match.line_up
    later: float = 0.0  # seconds that it is moved, which the user can change

    @property
    def has_voice(self) -> bool:
        """Whether it probably still has the singer in it."""
        return (
            self.match.get("alike", 0) >= SAME or not WITHOUT_VOICE.search(self.result.title)
        )

    @property
    def rank(self) -> tuple:
        """The best one is the highest."""
        fit = self.match.get("fit", -1)
        return (fit >= FAIR and not self.has_voice, fit >= GOOD, self.match.get("alike", 0))


class InstrumentalWindow(QDialog):
    def __init__(self, path: str, volume: float = 0.6, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Find instrumental")
        self.resize(820, 520)
        self.path = path
        self.seconds = MP3(path).info.length
        self.result_file = ""  # the finished instrumental
        self.candidates = []  # one per row
        self.found = []  # results that weren't tried yet
        self.running = {}  # process -> what to call with its exit code
        self.touched = False  # whether the user picked a row
        self.saving = False
        self.folder = TemporaryDirectory(prefix="yt2mp3-", ignore_cleanup_errors=True)
        tags = load_tags(path)
        texts = [str(tag) for tag in tags.getall("TXXX") + tags.getall("COMM")]
        self.own = {match[1] for match in map(VIDEO_ID.fullmatch, texts) if match}

        track = read_track(path)
        artist, title = song_name(
            track.artist, track.title or re.sub(r"^\d{3} - ", "", Path(path).stem)
        )
        self.text = QLineEdit(f"{artist} {title} instrumental".strip(), clearButtonEnabled=True)
        self.search_button = QPushButton("Search", clicked=lambda: self.new_search())
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Title", "Channel", "Length", "Fit"])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 160), (2, 65), (3, 190)):
            self.table.setColumnWidth(column, width)

        self.listen = QPushButton("Listen", clicked=lambda: self.toggle_listening())
        self.together = QCheckBox("Together with the song")
        self.together.setToolTip("If you hear an echo, it doesn't fit yet")
        self.later = QDoubleSpinBox(
            minimum=-120, maximum=120, singleStep=0.05, decimals=2, suffix=" s",
            keyboardTracking=False,
        )
        self.later.setToolTip("Above zero, the instrumental starts later")
        self.other = QPushButton("Next beat", clicked=lambda: self.next_place())
        self.other.setToolTip("The beat repeats, so it also fits in other places")
        self.preview = Preview(volume)
        self.status = QLabel(textFormat=Qt.TextFormat.PlainText, wordWrap=True)
        self.more = QPushButton("Try more", clicked=lambda: self.try_more())
        self.cancel = QPushButton("Cancel", clicked=lambda: self.reject())
        self.use = QPushButton("Use this one", clicked=lambda: self.save())
        for button in (self.search_button, self.listen, self.other, self.more, self.cancel,
                       self.use):
            button.setAutoDefault(False)  # Enter searches

        top = QHBoxLayout()
        top.addWidget(self.text, 1)
        top.addWidget(self.search_button)
        tools = QHBoxLayout()
        tools.addWidget(self.listen)
        tools.addWidget(self.together)
        tools.addStretch()
        tools.addWidget(QLabel("Move by"))
        tools.addWidget(self.later)
        tools.addWidget(self.other)
        bottom = QHBoxLayout()
        bottom.addWidget(self.more)
        bottom.addStretch()
        bottom.addWidget(self.cancel)
        bottom.addWidget(self.use)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(tools)
        layout.addWidget(self.preview)
        layout.addWidget(self.status)
        layout.addLayout(bottom)
        avoid_leaking_controls(self)

        self.search = Search(self)
        self.search.found.connect(self.found.append)
        self.search.finished.connect(self.show_found)
        self.text.returnPressed.connect(self.new_search)
        self.table.cellClicked.connect(lambda *_: setattr(self, "touched", True))
        self.table.itemSelectionChanged.connect(self.show_row)
        self.later.valueChanged.connect(self.move_by)
        self.together.toggled.connect(lambda _: self.listen_again())
        self.preview.changed.connect(self.update_buttons)
        self.preview.failed.connect(self.status.setText)
        self.finished.connect(lambda _: self.stop())
        self.new_search()

    # Searching

    def new_search(self):
        text = self.text.text().strip()
        if not text or self.saving:
            return
        self.stop()
        self.candidates.clear()
        self.found.clear()
        self.touched = False
        self.table.setRowCount(0)
        self.status.setText("Searching YouTube…")
        self.search.start(text)
        self.update_buttons()

    def show_found(self, error: str):
        fitting = [
            result for result in self.found
            if result.id not in self.own and result.seconds
            and abs(result.seconds - self.seconds) <= LONGER
        ]
        # The search has the best ones first, and sorting keeps that order.
        self.found[:] = sorted(
            fitting, key=lambda result: not WITHOUT_VOICE.search(result.title)
        )
        if error:
            self.status.setText(error[-500:])
        elif not self.found:
            self.status.setText("No video of about the same length was found.")
        else:
            self.try_more()
        self.update_buttons()

    def try_more(self):
        for result in self.found[:BATCH]:
            row = len(self.candidates)
            self.candidates.append(Candidate(result))
            self.table.insertRow(row)
            for column, text in enumerate(
                (result.title, result.channel, clock(result.seconds), "Waiting…")
            ):
                self.table.setItem(row, column, QTableWidgetItem(text))
        del self.found[:BATCH]
        self.continue_trying()

    # Trying them out

    def continue_trying(self):
        waiting = [each for each in self.candidates if each.state == "Waiting…"]
        busy = [each for each in self.candidates if each.state.endswith("ing…")]
        for candidate in waiting[:max(0, AT_ONCE - len(busy) + len(waiting))]:
            self.download(candidate)
        busy = [each for each in self.candidates if each.state.endswith("ing…")]
        if busy:
            self.status.setText("Comparing the sound of each one with your song…")
        elif any(each.rank[0] for each in self.candidates):
            self.status.setText(
                "The best one is selected. Listen to it first: some still have voices in them."
            )
        elif self.candidates:
            self.status.setText("None of these line up well. Try more, or change the search.")
        self.update_buttons()

    def run(self, program: str, arguments: list[str], done):
        """Calls done with the output, or None if it failed."""
        process = QProcess(self)

        def finish(ok: bool):
            if self.running.pop(process, None):
                output = process.readAllStandardOutput().data().decode("utf-8", "replace")
                process.deleteLater()
                done(output.strip() if ok else None)
        self.running[process] = True
        process.finished.connect(lambda code, _: finish(code == 0))
        process.errorOccurred.connect(
            lambda error: error == QProcess.ProcessError.FailedToStart and finish(False)
        )
        process.start(program, arguments)

    def show_state(self, candidate: Candidate, state: str):
        candidate.state = state
        self.table.item(self.candidates.index(candidate), 3).setText(state)

    def download(self, candidate: Candidate):
        def done(output: str | None):
            if not output:
                self.show_state(candidate, "Can't be downloaded")
                return self.continue_trying()
            candidate.file = output.splitlines()[-1]
            self.compare(candidate)

        self.show_state(candidate, "Downloading…")
        program, *prefix = system.worker_command()
        self.run(program, [
            *prefix, "--ignore-config", "--color", "never", "--encoding", "utf-8",
            "--no-playlist", *javascript(), "--format", "bestaudio/best",
            "--max-filesize", "150M", "--paths", self.folder.name,
            "--output", "%(id)s.%(ext)s", "--print", "after_move:%(filepath)s",
            "--", candidate.result.url,
        ], done)

    def compare(self, candidate: Candidate):
        def done(output: str | None):
            try:
                candidate.match = json.loads(output or "")
                fit = candidate.match["fit"]
            except (ValueError, KeyError):
                candidate.match = {}
                self.show_state(candidate, "Can't be compared")
            else:
                candidate.later = -candidate.match["shift"]
                text = "poor" if fit < FAIR else "may have the voice" if candidate.has_voice \
                    else "good" if fit >= GOOD else "check it"
                self.show_state(candidate, f"{fit}% – {text}")
                self.select_best()
            self.continue_trying()

        self.show_state(candidate, "Comparing…")
        program, *prefix = system.worker_command()
        self.run(program, [*prefix, "--match", self.path, candidate.file], done)

    def select_best(self):
        if self.touched or self.preview.video:
            return self.show_row()
        best = max(self.candidates, key=lambda each: each.rank)
        if best.rank[0]:
            self.table.selectRow(self.candidates.index(best))
        self.show_row()

    # The selected one

    def chosen(self) -> Candidate | None:
        rows = self.table.selectionModel().selectedRows()
        candidate = self.candidates[rows[0].row()] if rows else None
        return candidate if candidate and candidate.match else None

    def show_row(self):
        candidate = self.chosen()
        self.later.blockSignals(True)
        self.later.setValue(candidate.later if candidate else 0)
        self.later.blockSignals(False)
        if self.preview.video and (
            not candidate or not self.preview.video.startswith(candidate.result.id)
        ):
            self.preview.stop()
        self.update_buttons()

    def move_by(self, seconds: float):
        if candidate := self.chosen():
            candidate.later = seconds
            self.listen_again()

    def next_place(self):
        candidate = self.chosen()
        places = sorted(-place for place in (
            candidate.match["shift"], *candidate.match["others"]
        ))
        following = [place for place in places if place > candidate.later + 0.1]
        self.later.setValue((following or places)[0])

    def update_buttons(self):
        candidate = self.chosen()
        ready = bool(candidate) and not self.saving
        for widget in (self.listen, self.together, self.later, self.use):
            widget.setEnabled(ready)
        self.other.setEnabled(ready and bool(candidate.match["others"]))
        self.listen.setText("Stop" if self.preview.video else "Listen")
        self.more.setEnabled(bool(self.found) and not self.saving)
        self.table.setEnabled(not self.saving)
        self.search_button.setEnabled(not self.saving)
        self.text.setEnabled(not self.saving)

    def fitted(self, candidate: Candidate) -> str:
        match = candidate.match
        return instrumental.filters(
            -candidate.later, match["speed"], match["volume"], self.seconds
        )

    # Listening

    def toggle_listening(self):
        if self.preview.video:
            self.preview.stop()
        else:
            self.play(0)

    def listen_again(self):
        """After a change, at the same place."""
        if self.preview.video:
            self.play(self.preview.place())

    def play(self, position: int):
        candidate = self.chosen()
        if not candidate:
            return
        song = self.path if self.together.isChecked() else ""
        name = f"{candidate.result.id} {candidate.later:.2f} {bool(song)}"
        self.wanted = name
        if name in self.preview.files:
            return self.preview.play(name, "", candidate.result.title, position)
        file = str(Path(self.folder.name) / f"{name}.wav")

        def done(output: str | None):
            if self.wanted != name or self.saving:
                instrumental.discard(Path(file))
            elif output is None:
                self.status.setText("ffmpeg could not prepare this one.")
            else:
                self.preview.stop()
                for old in self.preview.files.values():  # they are large
                    instrumental.discard(Path(old))
                self.preview.files = {name: file}
                self.preview.play(name, "", candidate.result.title, position)
        self.run(trim.ffmpeg(), instrumental.arguments(
            candidate.file, file, self.fitted(candidate), song), done)

    def music_started(self, playing: bool):
        """The main player was started with a media key."""
        if playing:
            self.preview.stop()

    # Finishing

    def save(self):
        candidate = self.chosen()
        self.saving = True
        self.preview.stop()
        self.stop_processes()
        self.status.setText("Fitting it to your song…")
        self.update_buttons()
        file = str(Path(self.folder.name) / "instrumental.mp3")

        def done(output: str | None):
            self.saving = False
            if output is None:
                self.status.setText("ffmpeg could not save this one.")
                return self.update_buttons()
            self.result_file = file
            self.accept()
        self.run(trim.ffmpeg(), instrumental.arguments(
            candidate.file, file, self.fitted(candidate)), done)

    def stop_processes(self):
        processes = list(self.running)
        self.running.clear()  # what they still report no longer counts
        for process in processes:
            process.kill()
            process.waitForFinished(2000)
            process.deleteLater()
        for candidate in self.candidates:
            if candidate.state.endswith("ing…"):
                self.show_state(candidate, "Stopped")

    def stop(self):
        self.search.stop()
        self.wanted = ""
        self.preview.stop()
        self.stop_processes()

    def clean_up(self):
        """Deletes the downloads. The finished file must have been moved by then."""
        self.preview.close_files()
        self.folder.cleanup()
