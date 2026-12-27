"""Transparent, click-through overlay that draws move suggestions over the board.

The worker sends the board rectangle with every state, so the overlay follows
the auto-detected board wherever it is on screen.  Candidate arrows carry
chess.com-style quality badges (Brilliant / Great / Best / Excellent / Good)
and matching colours; the best line's continuation is drawn as dashed
numbered arrows.
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from .badges import draw_quality_icon
from .config import COLOR_BLACK, COLOR_WHITE, AppConfig, BoardRect
from .quality import quality_text_color

ANIMATION_GROUP_MS = 130
# Below this square size a word would cover the pieces, so the best move gets an icon too.
WORD_MIN_SQUARE = 44


class ArrowLayer(QWidget):
    """Transparent widget that draws the suggestion arrows over its whole area."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._color: str = COLOR_WHITE
        self._state: dict | None = None
        self._visible_group = 0
        self._max_group = 0
        self._timer = QTimer(self)
        self._timer.setInterval(ANIMATION_GROUP_MS)
        self._timer.timeout.connect(self._advance_group)

    # --- configuration ---
    def apply_config(self, cfg: AppConfig, chip: bool | None = None) -> None:
        """Apply live overlay preferences (opacity, eval chip)."""
        if self._state:
            self._state["opacity"] = float(cfg.arrow_opacity)
            self._state["chip"] = bool(cfg.show_eval_chip) if chip is None else chip
            self.update()

    # --- state from worker ---
    def set_state(self, state: dict | None) -> None:
        if not state or not state.get("arrows"):
            self.clear()
            return
        color = state.get("color")
        if color in (COLOR_WHITE, COLOR_BLACK):
            self._color = color
        # Refined results for the same position must not restart the reveal animation.
        key = state.get("key")
        same_position = bool(self._state) and key is not None and self._state.get("key") == key
        self._state = dict(state)
        self._state["opacity"] = float(state.get("opacity", 0.85))
        self._state["chip"] = bool(state.get("chip", True))
        if not same_position:
            self._visible_group = 0
        groups = [int(a.get("group", 0)) for a in state.get("arrows", [])]
        self._max_group = max(groups) if groups else 0
        if self._visible_group >= self._max_group:
            self._timer.stop()
        elif not self._timer.isActive():
            self._timer.start()
        self.show()
        self.raise_()
        self.update()

    def clear(self) -> None:
        self._timer.stop()
        self._state = None
        self._visible_group = 0
        self._max_group = 0
        self.update()
        if self.isVisible():
            self.hide()

    def _advance_group(self) -> None:
        if self._visible_group >= self._max_group:
            self._timer.stop()
            return
        self._visible_group += 1
        self.update()
        if self._visible_group >= self._max_group:
            self._timer.stop()

    # --- painting ---
    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._state:
            return
        arrows = self._state.get("arrows") or []
        if not arrows:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        local_board = BoardRect(0, 0, self.width(), self.height())
        sq = min(self.width(), self.height()) / 8.0
        base_width = max(3.0, sq * 0.085)
        opacity = float(self._state.get("opacity", 0.85))
        opacity = max(0.2, min(1.0, opacity))

        visible = []
        for arrow in arrows:
            try:
                group = int(arrow.get("group", 0))
            except (TypeError, ValueError):
                group = 0
            if group <= self._visible_group:
                visible.append(arrow)

        # Dashed continuation arrows go underneath, then the alternatives, then
        # the best move on top of everything.
        def _order(a: dict) -> tuple[int, int]:
            group = int(a.get("group", 0) or 0)
            if group == 0:
                return (1, 1 if a.get("kind") == "best" else 0)
            return (0, group)

        visible.sort(key=_order)

        badges: list[tuple[QPointF, QPointF, str, QColor, float]] = []
        icons: list[tuple[QPointF, QPointF, str]] = []
        circles: list[tuple[QPointF, str, QColor, float]] = []
        for arrow in visible:
            try:
                group = int(arrow.get("group", 0))
            except (TypeError, ValueError):
                group = 0
            try:
                from_sq = int(arrow["from"])
                to_sq = int(arrow["to"])
            except (KeyError, TypeError, ValueError):
                continue
            p0 = self._center(local_board, from_sq)
            p1 = self._center(local_board, to_sq)
            color = QColor(str(arrow.get("color", "#22c55e")))
            if not color.isValid():
                color = QColor("#22c55e")
            alpha = opacity * (0.94 if group == 0 else 0.82)
            color.setAlphaF(max(0.0, min(1.0, alpha)))
            width_px = base_width * float(arrow.get("width", 0.8))
            if arrow.get("kind") == "best":
                width_px *= 1.5  # the best move should stand out at a glance
            dashed = bool(arrow.get("dashed", False))
            label_pos = self._draw_arrow(painter, p0, p1, color, width_px, dashed, sq, opacity)
            label = str(arrow.get("label", "") or "")
            if not label:
                continue
            quality = str(arrow.get("quality", "") or "")
            if group == 0 and quality and not dashed:
                qc = QColor(str(arrow.get("color", "#22c55e")))
                if not qc.isValid():
                    qc = QColor("#22c55e")
                if arrow.get("kind") == "best" and sq >= WORD_MIN_SQUARE:
                    badges.append((p0, p1, label, qc, width_px))
                else:
                    icons.append((p0, p1, quality))
            elif label_pos is not None:
                circles.append((label_pos, label, color, width_px))

        # Numbered circles for PV continuation arrows.
        for pos, text, color, width_px in circles:
            radius = max(9.0, base_width * 1.55)
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 245), 1.6))
            painter.setBrush(QColor(12, 18, 30, 235))
            painter.drawEllipse(pos, radius, radius)
            font = QFont("Segoe UI", 1)
            font.setBold(True)
            font.setPixelSize(max(10, int(round(radius * 1.15))))
            painter.setFont(font)
            painter.setPen(QColor(248, 250, 252))
            painter.drawText(
                QRectF(pos.x() - radius, pos.y() - radius, radius * 2, radius * 2),
                int(Qt.AlignmentFlag.AlignCenter),
                text,
            )

        # The best move is labelled in words; the other candidates get a small icon.
        for p0, p1, quality in icons:
            middle = QPointF((p0.x() + p1.x()) / 2, (p0.y() + p1.y()) / 2)
            draw_quality_icon(painter, middle, max(6.0, min(15.0, sq * 0.17)), quality, max(0.78, opacity))
        for p0, p1, text, qcolor, width_px in badges:
            self._draw_badge(painter, p0, p1, text, qcolor, width_px, sq, opacity)

        if self._state.get("chip", True):
            self._draw_chip(painter, local_board, sq, opacity)
        painter.end()

    def _center(self, local_board: BoardRect, square: int) -> QPointF:
        x, y = local_board.screen_center(square, self._color)
        return QPointF(x, y)

    def _draw_badge(
        self,
        painter: QPainter,
        p0: QPointF,
        p1: QPointF,
        text: str,
        color: QColor,
        width_px: float,
        sq: float,
        opacity: float,
    ) -> None:
        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        length = math.hypot(dx, dy)
        if length < 4.0:
            return
        ux, uy = dx / length, dy / length
        # Left-hand side of the direction of travel.
        nx, ny = uy, -ux

        font = QFont("Segoe UI", 1)
        font.setBold(True)
        font.setPixelSize(int(max(10, min(22, round(sq * 0.165)))))
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(text)
        text_h = fm.height()
        pad_x = max(5.0, text_h * 0.36)
        pad_y = max(2.0, text_h * 0.12)
        pill_w = text_w + 2.0 * pad_x
        pill_h = text_h + 2.0 * pad_y

        along = min(sq * 0.92, length * 0.46)
        off = pill_h * 0.5 + width_px * 0.5 + max(2.0, sq * 0.03)
        cx = p0.x() + ux * along + nx * off
        cy = p0.y() + uy * along + ny * off
        rect = QRectF(cx - pill_w / 2.0, cy - pill_h / 2.0, pill_w, pill_h)
        # Stay inside the board, or moves on the edge files lose part of the word.
        rect.moveLeft(max(2.0, min(rect.left(), self.width() - pill_w - 2.0)))
        rect.moveTop(max(2.0, min(rect.top(), self.height() - pill_h - 2.0)))
        radius = pill_h * 0.42

        # Soft dark halo so the badge stays readable on any square colour.
        halo = QColor(6, 10, 20, int(190 * max(0.75, opacity)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo)
        painter.drawRoundedRect(rect.adjusted(-2.0, -2.0, 2.0, 2.0), radius + 1.5, radius + 1.5)

        fill = QColor(color)
        fill.setAlpha(int(245 * max(0.78, opacity)))
        painter.setPen(QPen(QColor(255, 255, 255, 46), 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, radius, radius)

        painter.setFont(font)
        painter.setPen(QColor(quality_text_color(color.name())))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)

    def _draw_arrow(
        self,
        painter: QPainter,
        p0: QPointF,
        p1: QPointF,
        color: QColor,
        width_px: float,
        dashed: bool,
        sq: float,
        opacity: float,
    ) -> QPointF | None:
        dx = p1.x() - p0.x()
        dy = p1.y() - p0.y()
        length = math.hypot(dx, dy)
        if length < 4:
            return None
        ux, uy = dx / length, dy / length
        px, py = -uy, ux

        start_off = min(sq * 0.24, length * 0.22)
        tip_off = min(sq * 0.14, length * 0.15)
        start = QPointF(p0.x() + ux * start_off, p0.y() + uy * start_off)
        tip = QPointF(p1.x() - ux * tip_off, p1.y() - uy * tip_off)
        shaft_len = math.hypot(tip.x() - start.x(), tip.y() - start.y())
        if shaft_len < width_px * 1.5:
            return None

        head_len = min(max(width_px * 3.2, sq * 0.34), shaft_len * 0.42)
        head_half = head_len * 0.52
        base = QPointF(tip.x() - ux * head_len, tip.y() - uy * head_len)

        if not dashed:
            # Shaft and head as one shape, so see-through arrows have no seams.
            half = width_px / 2.0
            shape = QPainterPath()
            shape.moveTo(start.x() + px * half, start.y() + py * half)
            shape.quadTo(start.x() - ux * width_px, start.y() - uy * width_px, start.x() - px * half, start.y() - py * half)
            for along, across in ((base, -half), (base, -head_half), (tip, 0.0), (base, head_half), (base, half)):
                shape.lineTo(along.x() + px * across, along.y() + py * across)
            shape.closeSubpath()
            edge = QPen(QColor(8, 12, 22, int(120 * opacity + 30)), max(1.6, width_px * 0.24))
            edge.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(edge)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(shape)
            painter.fillPath(shape, color)
            return None  # solid arrows carry a badge, not a number

        halo = QColor(8, 12, 22, int(150 * opacity + 40))
        halo_pen = QPen(halo, width_px + max(2.4, width_px * 0.42))
        halo_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        halo_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        # Halo shaft.
        painter.setPen(halo_pen)
        painter.drawLine(start, base)

        # Colored shaft.
        pen = QPen(color, width_px)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        pen.setStyle(Qt.PenStyle.CustomDashLine)
        pen.setDashPattern([2.2, 1.8])
        painter.setPen(pen)
        painter.drawLine(start, base)

        # Halo arrowhead, then colored arrowhead.
        left = QPointF(base.x() + px * head_half, base.y() + py * head_half)
        right = QPointF(base.x() - px * head_half, base.y() - py * head_half)
        tri = QPolygonF([tip, left, right])
        halo_head = QPen(halo, max(2.0, width_px * 0.5))
        halo_head.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(halo_head)
        painter.setBrush(halo)
        painter.drawPolygon(tri)
        painter.setPen(QPen(color, max(1.0, width_px * 0.22)))
        painter.setBrush(color)
        painter.drawPolygon(tri)

        # Number label position: near the start of the shaft.
        label_pos = QPointF(
            start.x() + ux * min(sq * 0.38, shaft_len * 0.32),
            start.y() + uy * min(sq * 0.38, shaft_len * 0.32),
        )
        return label_pos

    def _draw_chip(self, painter: QPainter, local_board: BoardRect, sq: float, opacity: float) -> None:
        eval_text = str(self._state.get("eval", "") or "").strip()
        pv_text = str(self._state.get("pv", "") or "").strip()
        if not eval_text and not pv_text:
            return
        font_size = int(max(11, min(19, round(sq * 0.20))))
        font_eval = QFont("Segoe UI", 1)
        font_eval.setBold(True)
        font_eval.setPixelSize(font_size)
        font_pv = QFont("Segoe UI", 1)
        font_pv.setPixelSize(font_size - 1)
        fm_eval = QFontMetrics(font_eval)
        fm_pv = QFontMetrics(font_pv)

        pad_x, pad_y, gap = 9, 5, 9
        max_width = max(60, self.width() - 16)
        eval_w = fm_eval.horizontalAdvance(eval_text)
        avail_pv = max(0, max_width - 2 * pad_x - eval_w - (gap if eval_text and pv_text else 0))
        pv_shown = fm_pv.elidedText(pv_text, Qt.TextElideMode.ElideRight, avail_pv) if avail_pv > 20 else ""
        pv_w = fm_pv.horizontalAdvance(pv_shown) if pv_shown else 0
        content_w = eval_w + (gap if eval_text and pv_shown else 0) + pv_w
        content_h = max(fm_eval.height(), fm_pv.height())
        box_w = min(max_width, content_w + 2 * pad_x)
        box_h = content_h + 2 * pad_y
        x, y = 8.0, 8.0

        if eval_text.startswith("-"):
            eval_color = QColor(248, 113, 113)
        elif eval_text.startswith("+") or eval_text.startswith("M"):
            eval_color = QColor(134, 239, 172)
        else:
            eval_color = QColor(226, 232, 240)

        bg = QColor(9, 14, 25, int(205 * opacity + 25))
        painter.setPen(QPen(QColor(255, 255, 255, 38), 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(QRectF(x, y, box_w, box_h), 7.0, 7.0)

        tx = x + pad_x
        text_y = y + pad_y
        painter.setFont(font_eval)
        painter.setPen(eval_color)
        painter.drawText(
            QRectF(tx, text_y, eval_w + 2, content_h),
            int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
            eval_text,
        )
        if pv_shown:
            painter.setFont(font_pv)
            painter.setPen(QColor(226, 232, 240, 245))
            painter.drawText(
                QRectF(tx + eval_w + gap, text_y, pv_w + 2, content_h),
                int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                pv_shown,
            )


def to_logical(rect: QRect) -> QRect:
    """Physical screen pixels (from the capture) to Qt coordinates, per monitor."""
    for screen in QGuiApplication.screens():
        origin, scale = screen.geometry().topLeft(), screen.devicePixelRatio()
        if QRect(origin, screen.geometry().size() * scale).contains(rect.center()):
            return QRect(
                round(origin.x() + (rect.x() - origin.x()) / scale),
                round(origin.y() + (rect.y() - origin.y()) / scale),
                round(rect.width() / scale),
                round(rect.height() / scale),
            )
    return rect


class ArrowOverlay(ArrowLayer):
    """Click-through, always-on-top window that places the arrows on the real board."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowTitle("pocket-gm arrows")

    def set_state(self, state: dict | None) -> None:
        board = (state or {}).get("board")
        if board and len(board) == 4 and board[2] > 0 and board[3] > 0:
            geom = to_logical(QRect(*(int(v) for v in board)))
            if self.geometry() != geom:
                self.setGeometry(geom)
        super().set_state(state)
