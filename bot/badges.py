"""Round move-quality icons, drawn as shapes so they look the same on every PC."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from .quality import QUALITY_COLORS

FALLBACK_COLOR = "#94a3b8"


def draw_quality_icon(p: QPainter, center: QPointF, radius: float, quality: str, opacity: float = 1.0) -> None:
    """!! Brilliant, ! Great, star Best, tick Excellent, dot Good."""
    p.save()
    p.setOpacity(max(0.0, min(1.0, opacity)))
    p.setPen(QPen(QColor(6, 10, 20, 190), max(1.0, radius * 0.18)))
    p.setBrush(QColor(QUALITY_COLORS.get(quality, FALLBACK_COLOR)))
    p.drawEllipse(center, radius, radius)
    ink = QColor("#ffffff")
    if quality in ("Brilliant", "Great"):
        font = QFont("Segoe UI", 1)
        font.setBold(True)
        font.setPixelSize(max(6, round(radius * 1.45)))
        p.setFont(font)
        p.setPen(ink)
        box = QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), "!!" if quality == "Brilliant" else "!")
    elif quality == "Best":
        points = []
        for i in range(10):
            reach = radius * (0.68 if i % 2 == 0 else 0.29)
            angle = -math.pi / 2 + i * math.pi / 5
            points.append(QPointF(center.x() + reach * math.cos(angle), center.y() + reach * math.sin(angle)))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawPolygon(QPolygonF(points))
    elif quality == "Excellent":
        pen = QPen(ink, max(1.2, radius * 0.26))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF([
            QPointF(center.x() - radius * 0.42, center.y() + radius * 0.02),
            QPointF(center.x() - radius * 0.10, center.y() + radius * 0.34),
            QPointF(center.x() + radius * 0.44, center.y() - radius * 0.32),
        ]))
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        p.drawEllipse(center, radius * 0.34, radius * 0.34)
    p.restore()


class QualityIcon(QWidget):
    """One icon as a widget."""

    def __init__(self, quality: str = "", size: int = 20, parent=None):
        super().__init__(parent)
        self._quality = quality
        self._size = size
        self.setFixedSize(size, size)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._size, self._size)

    def set_quality(self, quality: str) -> None:
        if quality != self._quality:
            self._quality = quality
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._quality:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._size / 2.0
        draw_quality_icon(p, QPointF(c, c), c - 1.0, self._quality)
        p.end()
