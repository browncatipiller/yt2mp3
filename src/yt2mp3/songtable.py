"""The song list, whose rows can be dragged to another place."""

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFrame, QHeaderView, QTableWidget,
)

EDGE = 28  # dragging this close to the top or bottom scrolls, in pixels


class SongTable(QTableWidget):
    dropped = Signal(int, int)  # the row, and the row it was put in front of

    def __init__(self):
        super().__init__(0, 5)
        self.setHorizontalHeaderLabels(["File", "Title", "Artist", "Album", "Length"])
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setIconSize(QSize(64, 36))
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(42)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for column, width in ((1, 170), (2, 140), (3, 130), (4, 70)):
            self.setColumnWidth(column, width)

        self.pressed = None  # where the mouse went down
        self.dragged = -1  # the row being dragged
        self.line = QFrame(self.viewport())  # shows where the row will go
        self.line.setStyleSheet("background: #4682d2")
        self.line.hide()
        self.scroller = QTimer(self, interval=20)
        self.scroller.timeout.connect(self.scroll_at_edge)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The file names need the space more; they usually contain the artist.
        self.setColumnHidden(3, self.width() < 700)
        self.setColumnHidden(2, self.width() < 600)

    # Qt's own drag and drop hands control to the system, which can't be tested.

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed = event.position().toPoint()

    def mouseMoveEvent(self, event):
        if self.pressed is None:
            return super().mouseMoveEvent(event)
        point = event.position().toPoint()
        distance = (point - self.pressed).manhattanLength()
        if self.dragged < 0 and distance >= QApplication.startDragDistance():
            self.dragged = self.rowAt(self.pressed.y())
            if self.dragged >= 0:
                self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
                self.scroller.start()
        if self.dragged >= 0:
            self.show_line(point.y())

    def mouseReleaseEvent(self, event):
        row, target = self.dragged, self.target(event.position().toPoint().y())
        self.cancel_drag()
        super().mouseReleaseEvent(event)
        if row >= 0 and target not in (row, row + 1):
            self.dropped.emit(row, target)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.dragged >= 0:
            return self.cancel_drag()
        super().keyPressEvent(event)

    def cancel_drag(self):
        self.pressed, self.dragged = None, -1
        self.scroller.stop()
        self.line.hide()
        self.viewport().unsetCursor()

    def target(self, y: int) -> int:
        """The row whose top edge is nearest."""
        row = self.rowAt(min(max(y, 0), self.viewport().height() - 1))
        if row < 0:
            return self.rowCount()
        middle = self.rowViewportPosition(row) + self.rowHeight(row) / 2
        return row + (y > middle)

    def show_line(self, y: int):
        row = self.target(y)
        if row < self.rowCount():
            top = self.rowViewportPosition(row)
        else:
            top = self.rowViewportPosition(row - 1) + self.rowHeight(row - 1)
        top = min(max(top - 1, 0), self.viewport().height() - 3)
        self.line.setGeometry(0, top, self.viewport().width(), 3)
        self.line.show()
        self.line.raise_()

    def scroll_at_edge(self):
        y = self.viewport().mapFromGlobal(self.cursor().pos()).y()
        bar = self.verticalScrollBar()
        if y < EDGE:
            bar.setValue(bar.value() - 10)
        elif y > self.viewport().height() - EDGE:
            bar.setValue(bar.value() + 10)
        else:
            return
        self.show_line(y)
