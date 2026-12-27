"""The pocket from the logo: a panel with checkered trim and stitching that a piece peeks out of."""
from __future__ import annotations

import chess
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import QWidget

from .badges import draw_quality_icon

IVORY = QColor("#f6f1ea")
WOOD = QColor("#dba673")
TRIM_LIGHT = QColor("#435567")
TRIM_DARK = QColor("#25313d")

HEAD_HEIGHT = 66        # room above the trim, where the piece and the move are
TRIM_SQUARE = 7
TRIM_HEIGHT = 2 * TRIM_SQUARE
PIECE_WIDTH = 72        # left part of the head that belongs to the piece

GLYPHS = {
    chess.QUEEN: "\u265b", chess.ROOK: "\u265c",
    chess.BISHOP: "\u265d", chess.KNIGHT: "\u265e", chess.PAWN: "\u265f",
}


def _king() -> QPainterPath:
    """The king from the logo: cross, crown, collar and foot."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for points in (
        ((32, 0), (48, 0), (46, 14), (59, 12), (59, 28), (46, 26), (48, 42), (32, 42), (34, 26), (21, 28), (21, 12), (34, 14)),
        ((10, 46), (40, 38), (70, 46), (76, 54), (62, 90), (18, 90), (4, 54)),
        ((22, 114), (58, 114), (62, 140), (72, 178), (8, 178), (18, 140)),
    ):
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
        path.closeSubpath()
    path.addRoundedRect(QRectF(5, 94, 70, 16), 6, 6)
    return path


def draw_piece(p: QPainter, piece: int, center_x: float, bottom: float, height: float) -> None:
    """A piece split into ivory and wood halves, like the king in the logo."""
    if piece == chess.KING:
        shape = _king()
    else:
        font = QFont("Segoe UI Symbol")
        font.setPixelSize(100)
        shape = QPainterPath()
        shape.addText(0, 0, font, GLYPHS[piece])
    box = shape.boundingRect()
    if box.height() <= 0:
        return
    scale = height / box.height()
    fit = QTransform.fromTranslate(center_x, bottom).scale(scale, scale).translate(-box.center().x(), -box.bottom())
    shape = fit.map(shape)
    box = shape.boundingRect()
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    for color, left in ((IVORY, box.left() - 1), (WOOD, box.center().x())):
        p.save()
        p.setClipRect(QRectF(left, box.top() - 1, box.right() + 1 - left, box.height() + 2))
        p.fillPath(shape, color)
        p.restore()
    p.restore()


class PieceMark(QWidget):
    """The two-tone king used as a small brand mark."""

    def __init__(self, piece: int = chess.KING, size: int = 34, parent=None):
        super().__init__(parent)
        self._piece = piece
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_piece(p, self._piece, self.width() / 2, self.height() - 1, self.height() - 2)
        p.end()


class PocketPanel(QWidget):
    """Head (piece and move) above the trim, text inside the pocket below it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._piece: int | None = None
        self._quality = ""

    def set_piece(self, piece: int | None, quality: str = "") -> None:
        if (piece, quality) != (self._piece, self._quality):
            self._piece, self._quality = piece, quality
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = float(self.width()), float(self.height())
        if self._piece is not None:
            # The foot is hidden behind the trim, so the piece looks tucked in.
            draw_piece(p, self._piece, PIECE_WIDTH / 2, HEAD_HEIGHT + 6, HEAD_HEIGHT + 2)

        body = QRectF(4.5, HEAD_HEIGHT + TRIM_HEIGHT / 2, w - 9, h - HEAD_HEIGHT - TRIM_HEIGHT / 2 - 1)
        cloth = QLinearGradient(0, body.top(), 0, body.bottom())
        cloth.setColorAt(0.0, QColor("#22303c"))
        cloth.setColorAt(1.0, QColor("#1a2530"))
        p.setPen(QPen(QColor("#2f3f4e"), 1.0))
        p.setBrush(cloth)
        p.drawRoundedRect(body, 14, 14)

        stitch = QPen(QColor("#4a5e71"), 1.2)
        stitch.setDashPattern([4.0, 3.2])
        seam = body.adjusted(5, 0, -5, -5)
        line = QPainterPath(QPointF(seam.left(), HEAD_HEIGHT + TRIM_HEIGHT + 2))
        line.lineTo(seam.left(), seam.bottom() - 10)
        line.quadTo(seam.left(), seam.bottom(), seam.left() + 10, seam.bottom())
        line.lineTo(seam.right() - 10, seam.bottom())
        line.quadTo(seam.right(), seam.bottom(), seam.right(), seam.bottom() - 10)
        line.lineTo(seam.right(), HEAD_HEIGHT + TRIM_HEIGHT + 2)
        p.setPen(stitch)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(line)

        trim = QRectF(0, HEAD_HEIGHT, w, TRIM_HEIGHT)
        edge = QPainterPath()
        edge.addRoundedRect(trim, 4, 4)
        p.save()
        p.setClipPath(edge)
        p.fillRect(trim, TRIM_DARK)
        for row in range(2):
            for col in range(row % 2, int(w // TRIM_SQUARE) + 1, 2):
                p.fillRect(QRectF(col * TRIM_SQUARE, HEAD_HEIGHT + row * TRIM_SQUARE, TRIM_SQUARE, TRIM_SQUARE), TRIM_LIGHT)
        p.restore()

        if self._piece is not None and self._quality:
            draw_quality_icon(p, QPointF(PIECE_WIDTH - 13, HEAD_HEIGHT - 5), 11, self._quality)
        p.end()


class Backdrop(QWidget):
    """A chessboard that fades into the window, behind the opening screen."""

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        side = max(36.0, min(self.width(), self.height()) / 8.0)
        cx, cy = self.width() / 2, self.height() * 0.42
        reach = max(self.width(), self.height()) * 0.62
        first_col, first_row = -int(cx // side) - 1, -int(cy // side) - 1
        for row in range(first_row, int((self.height() - cy) // side) + 1):
            for col in range(first_col, int((self.width() - cx) // side) + 1):
                if (row + col) % 2:
                    continue
                x, y = cx + col * side, cy + row * side
                away = ((x + side / 2 - cx) ** 2 + (y + side / 2 - cy) ** 2) ** 0.5 / reach
                # Clear in the middle (behind the logo and text) and at the edges.
                strength = max(0.0, min(1.0, (away - 0.40) * 4.0)) * max(0.0, 1.0 - away)
                p.fillRect(QRectF(x, y, side, side), QColor(67, 85, 103, int(120 * strength)))
        p.end()
