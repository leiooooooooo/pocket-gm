"""Qt signal bridge between the play worker thread and the UI."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class WorkerBridge(QObject):
    status = Signal(str)
    log = Signal(str)
    overlay = Signal(object)
    frame = Signal(object)      # latest board picture (BGR array), or None when lost
    paused = Signal(bool)
    finished = Signal()
