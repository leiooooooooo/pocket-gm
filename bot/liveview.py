"""In-app live view: the captured board, the suggested moves and an evaluation bar."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PySide6.QtCore import QEasingCurve, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .badges import QualityIcon
from .config import COLOR_BLACK, MAX_CANDIDATE_LINES
from .overlay import ArrowLayer

LOGO_PATH = Path(__file__).resolve().parent / "assets" / "logo.png"
BAR_WIDTH = 22
BAR_GAP = 8
CORNER = 8
ROW_HEIGHT = 30
LIST_TITLE_HEIGHT = 26


class LiveView(QWidget):
    """Mirrors the board seen on screen and draws the same arrows on top of it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("liveView")
        self.setMinimumSize(200, 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._image: QImage | None = None
        self._white_share: float | None = None
        self._white_at_bottom = True
        self._eval = ""
        self._shown_share = 0.5
        self._slide = QVariantAnimation(self)
        self._slide.setDuration(250)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._slide.valueChanged.connect(self._on_slide)
        self.arrows = ArrowLayer(self)
        self.arrows.hide()

    def has_frame(self) -> bool:
        return self._image is not None

    def set_frame(self, frame: np.ndarray | None) -> None:
        if frame is None:
            self._image = None
            self.clear_arrows()
        else:
            h, w = frame.shape[:2]
            self._image = QImage(frame.data, w, h, 3 * w, QImage.Format.Format_BGR888).copy()
        self.update()

    def _on_slide(self, value) -> None:
        self._shown_share = float(value)
        self.update()

    def set_state(self, state: dict) -> None:
        self._white_share = state.get("white_share")
        self._eval = _bar_text(str(state.get("eval", "")))
        if self._white_share is not None:
            self._slide.stop()
            self._slide.setStartValue(float(self._shown_share))
            self._slide.setEndValue(float(self._white_share))
            self._slide.start()
        self._white_at_bottom = state.get("color") != COLOR_BLACK
        # The evaluation is shown next to the board here, so the chip is not needed.
        self.arrows.setGeometry(self._board_rect())
        self.arrows.set_state({**state, "chip": False})
        self.update()

    def clear_arrows(self) -> None:
        self._white_share = None
        self._eval = ""
        self._slide.stop()
        self.arrows.clear()
        self.update()

    def _board_rect(self) -> QRect:
        side = max(8, min(self.width() - BAR_WIDTH - BAR_GAP, self.height()))
        x = (self.width() - side - BAR_WIDTH - BAR_GAP) // 2 + BAR_WIDTH + BAR_GAP
        return QRect(x, (self.height() - side) // 2, side, side)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.arrows.setGeometry(self._board_rect())
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        board = self._board_rect()
        if self._image is None:
            p.end()     # nothing to mirror yet
            return

        shape = QPainterPath()
        shape.addRoundedRect(QRectF(board), CORNER, CORNER)
        p.save()
        p.setClipPath(shape)
        p.drawImage(board, self._image)
        p.restore()

        bar = QRectF(board.x() - BAR_GAP - BAR_WIDTH, board.y(), BAR_WIDTH, board.height())
        outline = QPainterPath()
        outline.addRoundedRect(bar, 6, 6)
        p.setClipPath(outline)
        p.fillRect(bar, QColor("#2b3946"))
        if self._white_share is not None:
            share = max(0.03, min(0.97, self._shown_share))
            white_h = bar.height() * share
            top = bar.bottom() - white_h if self._white_at_bottom else bar.top()
            p.fillRect(QRectF(bar.x(), top, bar.width(), white_h), QColor("#f6f1ea"))
            # The score sits at the end that belongs to whoever is ahead.
            white_ahead = self._white_share >= 0.5
            font = QFont("Segoe UI", 1)
            font.setBold(True)
            font.setPixelSize(10)
            p.setFont(font)
            p.setPen(QColor("#17212c") if white_ahead else QColor("#f6f1ea"))
            at_bottom = white_ahead == self._white_at_bottom
            side = Qt.AlignmentFlag.AlignBottom if at_bottom else Qt.AlignmentFlag.AlignTop
            p.drawText(bar.adjusted(-4, 5, 4, -5), int(Qt.AlignmentFlag.AlignHCenter | side), self._eval)
        p.end()


def _bar_text(score: str) -> str:
    """A score short enough for the bar: "+0.45" -> "0.5", "-M3" -> "M3"."""
    score = score.lstrip("+-")
    try:
        return f"{float(score):.1f}" if float(score) < 9.95 else f"{float(score):.0f}"
    except ValueError:
        return score


class ElidedLabel(QLabel):
    """Single-line label that shortens long text with an ellipsis."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setMinimumWidth(40)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        p.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)
        p.end()


class _MoveRow(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("moveRow")
        self.setFixedHeight(ROW_HEIGHT)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 0, 8, 0)
        row.setSpacing(8)
        self.icon = QualityIcon(size=20)
        self.san = QLabel()
        self.san.setObjectName("moveSan")
        self.san.setMinimumWidth(56)
        self.quality = QLabel()
        self.quality.setObjectName("moveQuality")
        self.quality.setFixedWidth(64)
        self.pv = ElidedLabel()
        self.pv.setObjectName("movePv")
        self.score = QLabel()
        self.score.setObjectName("moveScore")
        self.score.setMinimumWidth(48)
        self.score.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        for w in (self.icon, self.san, self.quality):
            row.addWidget(w)
        row.addWidget(self.pv, 1)
        row.addWidget(self.score)

    def set_line(self, line: dict) -> None:
        self.icon.set_quality(line["quality"])
        self.san.setText(line["san"])
        self.quality.setText(line["quality"])
        self.quality.setStyleSheet(f"color: {line['color']};")
        self.score.setText(line["eval"])
        self.pv.setText(line["pv"])
        self.setToolTip(line["pv"])


class MovesPanel(QWidget):
    """The other good moves. The best one is in the pocket above, so it is not repeated."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._limit = MAX_CANDIDATE_LINES - 1
        self._lines: list[dict] = []
        col = QVBoxLayout(self)
        col.setContentsMargins(4, 0, 4, 0)
        col.setSpacing(0)
        self.title = QLabel("")
        self.title.setObjectName("caption")
        self.title.setFixedHeight(LIST_TITLE_HEIGHT)
        self.title.setContentsMargins(6, 0, 0, 0)
        col.addWidget(self.title)
        self.rows = [_MoveRow() for _ in range(MAX_CANDIDATE_LINES - 1)]
        for row in self.rows:
            row.hide()
            col.addWidget(row)
        col.addStretch(1)
        self.set_limit(self._limit)

    def set_limit(self, rows: int) -> None:
        """Reserve room for this many moves, so the layout does not jump between positions."""
        self._limit = max(0, min(len(self.rows), rows))
        self.setVisible(self._limit > 0)
        self.setFixedHeight(LIST_TITLE_HEIGHT + max(1, self._limit) * ROW_HEIGHT)
        self.set_lines(self._lines)

    def set_lines(self, lines: list[dict]) -> None:
        """All suggested moves, best first."""
        self._lines = lines
        others = lines[1:]
        self.title.setText("Also good" if others else "No other good moves here" if lines else "")
        for i, row in enumerate(self.rows):
            if i < len(others):
                row.set_line(others[i])
            row.setVisible(i < min(len(others), self._limit))


def turn_text(state: dict) -> str:
    """Whose best move is shown, and the move in words."""
    whose = "Your" if state.get("turn") == state.get("color") else "The bot's"
    words = state.get("best_words")
    return f"{whose} best move: {words}" if words else f"{whose} best move"
