"""Main window: the game page (board, best move, list), settings and activity log."""
from __future__ import annotations

import ctypes
import sys
import time

import chess
from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from .badges import QualityIcon
from .bridge import WorkerBridge
from .config import APP_NAME, MAX_CANDIDATE_LINES, AppConfig, ConfigStore
from .liveview import LIST_TITLE_HEIGHT, LOGO_PATH, ROW_HEIGHT, LiveView, MovesPanel, turn_text
from .overlay import ArrowOverlay
from .pocket import HEAD_HEIGHT, PIECE_WIDTH, TRIM_HEIGHT, Backdrop, PieceMark, PocketPanel
from .quality import POSITIVE_QUALITIES
from .worker import FIRST_TIME, PlayWorker

SIDE_BY_SIDE_WIDTH = 860      # wide enough for the board and the panel next to each other
PANEL_WIDTH = 400
CARD_HEIGHT = 204
# While the next position is analysed the card waits this long before it shows a message,
# otherwise it would flicker after every move.
WAITING_DELAY_MS = 700

QUALITY_HELP: dict[str, str] = {
    "Brilliant": "A sacrifice that works: it gives up material and you are still fine.",
    "Great": "Clearly the best move: everything else is much worse.",
    "Best": "The engine's top move, or one that is just as good.",
    "Excellent": "Almost as good as the best move.",
    "Good": "Fine to play, but a little weaker than the best move.",
}


def _hint(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("hint")
    lbl.setWordWrap(True)
    return lbl


def _button_icon(kind: str, color: str = "#f6f1ea") -> QIcon:
    """Play, pause or stop, drawn so that it is sharp at any display scaling."""
    icon = QIcon()
    for scale in (1, 2, 3):
        pix = QPixmap(17 * scale, 12 * scale)      # the extra width is the gap before the text
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.scale(scale, scale)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        if kind == "play":
            p.drawPolygon(QPolygonF([QPointF(2.5, 1), QPointF(11, 6), QPointF(2.5, 11)]))
        elif kind == "pause":
            p.drawRoundedRect(QRectF(2, 1, 3, 10), 1, 1)
            p.drawRoundedRect(QRectF(7, 1, 3, 10), 1, 1)
        else:
            p.drawRoundedRect(QRectF(1.5, 1.5, 9, 9), 1.5, 1.5)
        p.end()
        icon.addPixmap(pix)
    return icon


def _repolish(widget: QWidget, name: str, value: str) -> None:
    """Set a property the stylesheet looks at."""
    if widget.property(name) != value:
        widget.setProperty(name, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


class MainWindow(QMainWindow):
    def __init__(self, store: ConfigStore, source_factory=None, autostart: bool = True):
        super().__init__()
        self.store = store
        self._source_factory = source_factory
        self._loading = True
        self._closing = False
        self.worker: PlayWorker | None = None
        self._bridge: WorkerBridge | None = None
        self._status_text = ""
        self._status_state = ""
        self._has_suggestion = False
        self.overlay = ArrowOverlay()
        self._waiting_timer = QTimer(self)
        self._waiting_timer.setSingleShot(True)
        self._waiting_timer.setInterval(WAITING_DELAY_MS)
        self._waiting_timer.timeout.connect(self._refresh_card)

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(QIcon(str(LOGO_PATH)))
        self.setMinimumSize(400, 560)
        self.resize(460, 900)

        self._build_ui()
        self._connect_signals()
        self._sync_ui_from_cfg()
        self._loading = False
        self._update_controls()
        self._set_status("Ready. Press Start to look for your board.", "ok")
        self._append_log(
            "Live screen analyzer ready: the board, orientation and piece set are detected "
            "automatically from the screen, and quality arrows refresh whenever the position "
            "changes. The mouse is never touched."
        )
        if autostart:
            QTimer.singleShot(0, self._autostart)

    def _autostart(self) -> None:
        if self._closing or self.worker is not None:
            return
        self._on_start()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(14, 12, 14, 14)
        outer.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(PieceMark(size=36))
        names = QVBoxLayout()
        names.setSpacing(0)
        title = QLabel("pocket-gm")
        title.setObjectName("title")
        self.state_pill = QLabel()
        self.state_pill.setObjectName("pill")
        names.addWidget(title)
        names.addWidget(self.state_pill)
        head.addLayout(names)
        head.addStretch(1)
        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("start")
        self.pause_btn = QPushButton("Pause")
        self.stop_btn = QPushButton("Stop")
        for btn in (self.start_btn, self.pause_btn, self.stop_btn):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIconSize(QSize(17, 12))
            head.addWidget(btn)
        self._icons = {"play": _button_icon("play"), "pause": _button_icon("pause")}
        self.start_btn.setIcon(_button_icon("play", "#17202a"))
        self.stop_btn.setIcon(_button_icon("stop"))
        outer.addLayout(head)

        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(True)
        for name in ("Game", "Settings", "Activity"):
            self.tabs.addTab(name)
        self.tabs.setMaximumWidth(480)
        nav = QHBoxLayout()
        nav.addWidget(self.tabs, 1)
        nav.addStretch(0)
        outer.addLayout(nav)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_game())
        self.pages.addWidget(self._build_settings())
        self.pages.addWidget(self._build_log())
        self.tabs.currentChanged.connect(self.pages.setCurrentIndex)
        outer.addWidget(self.pages, 1)

    def _build_game(self) -> QWidget:
        self.game_stack = QStackedWidget()
        self.game_stack.addWidget(self._build_welcome())
        page = QWidget()
        # Board above the panel, or next to it when the window is wide (see resizeEvent).
        self._game_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom, page)
        self._game_layout.setContentsMargins(0, 0, 0, 0)
        self._game_layout.setSpacing(8)
        self.live_view = LiveView()
        self._game_layout.addWidget(self.live_view, 1)

        self._panel = QWidget()
        side = QVBoxLayout(self._panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        self.card = QStackedWidget()
        self.card.addWidget(self._build_suggestion())
        self.card.addWidget(self._build_waiting())
        side.addWidget(self.card)
        self.moves_panel = MovesPanel()
        side.addWidget(self.moves_panel)
        side.addStretch(0)
        self._game_layout.addWidget(self._panel)
        self.game_stack.addWidget(page)
        return self.game_stack

    def _build_welcome(self) -> QWidget:
        """The opening screen, until a board has been found."""
        page = Backdrop()
        col = QVBoxLayout(page)
        col.setContentsMargins(24, 8, 24, 16)
        col.setSpacing(6)
        logo = QLabel()
        logo.setFixedSize(168, 168)
        logo.setScaledContents(True)
        logo.setPixmap(QPixmap(str(LOGO_PATH)))
        self.welcome_title = QLabel("")
        self.welcome_title.setObjectName("welcomeTitle")
        self.welcome_text = QLabel("")
        self.welcome_text.setObjectName("welcomeText")
        scope = QLabel("For games against bots only, never against people.")
        scope.setObjectName("hint")
        col.addStretch(4)
        col.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
        col.addSpacing(10)
        for label in (self.welcome_title, self.welcome_text):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(label)
        col.addStretch(5)
        scope.setWordWrap(True)
        scope.setAlignment(Qt.AlignmentFlag.AlignCenter)
        col.addWidget(scope)
        return page

    @staticmethod
    def _pocket() -> tuple[PocketPanel, QVBoxLayout, QVBoxLayout]:
        """A pocket with a layout for the space next to the piece and one for the inside."""
        page = PocketPanel()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        top = QWidget()
        top.setFixedHeight(HEAD_HEIGHT + TRIM_HEIGHT)
        head = QVBoxLayout(top)
        head.setContentsMargins(PIECE_WIDTH + 8, 0, 4, TRIM_HEIGHT + 3)
        head.setSpacing(0)
        body = QVBoxLayout()
        body.setContentsMargins(20, 9, 20, 16)
        body.setSpacing(6)
        col.addWidget(top)
        col.addLayout(body, 1)
        return page, head, body

    def _build_suggestion(self) -> QWidget:
        """The best move, readable at a glance, and why it is good."""
        self.pocket, head, body = self._pocket()
        self.turn_label = QLabel("")
        self.turn_label.setObjectName("caption")
        head.addWidget(self.turn_label)
        best = QHBoxLayout()
        best.setSpacing(10)
        self.best_move = QLabel("")
        self.best_move.setObjectName("bestMove")
        self.best_eval = QLabel("")
        self.best_eval.setObjectName("bestEval")
        self.best_eval.setToolTip("Score for the side to move, in pawns. M3 means checkmate in 3 moves.")
        best.addWidget(self.best_move)
        best.addStretch(1)
        best.addWidget(self.best_eval, 0, Qt.AlignmentFlag.AlignBottom)
        head.addLayout(best, 1)
        self.explain_label = QLabel("")
        self.explain_label.setObjectName("explain")
        self.only_label = QLabel("")
        self.only_label.setObjectName("only")
        self.next_label = QLabel("")
        self.next_label.setObjectName("next")
        self.status_label = QLabel("")
        self.status_label.setObjectName("status")
        for label in (self.explain_label, self.only_label, self.next_label, self.status_label):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)
            body.addWidget(label)
        self.only_label.hide()
        self.status_label.hide()
        body.addStretch(1)
        return self.pocket

    def _build_waiting(self) -> QWidget:
        """Shown while the board is there but no move is: what is going on and what to do."""
        page, head, body = self._pocket()
        page.set_piece(chess.KING)
        self.waiting_title = QLabel("")
        self.waiting_title.setObjectName("waitingTitle")
        self.waiting_title.setAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)
        self.waiting_text = QLabel("")
        self.waiting_text.setObjectName("explain")
        self.waiting_text.setWordWrap(True)
        self.waiting_text.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(self.waiting_title, 1)
        body.addWidget(self.waiting_text)
        body.addStretch(1)
        return page

    def _build_settings(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 4, 0)
        col.setSpacing(10)

        def section(text: str) -> QVBoxLayout:
            box = QFrame()
            box.setObjectName("card")
            rows = QVBoxLayout(box)
            rows.setContentsMargins(14, 10, 14, 14)
            rows.setSpacing(12)
            name = QLabel(text)
            name.setObjectName("section")
            rows.addWidget(name)
            col.addWidget(box)
            return rows

        def field(rows: QVBoxLayout, label: str, hint: str, widget: QWidget) -> None:
            row = QHBoxLayout()
            row.setSpacing(12)
            text = QVBoxLayout()
            text.setSpacing(1)
            name = QLabel(label)
            name.setObjectName("fieldName")
            name.setBuddy(widget)
            widget.setAccessibleName(label)
            text.addWidget(name)
            text.addWidget(_hint(hint))
            row.addLayout(text, 1)
            widget.setFixedWidth(112)
            row.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
            rows.addLayout(row)

        engine = section("Engine")
        self.depth_spin = QSpinBox()
        self.depth_spin.setRange(6, 24)
        self.depth_spin.setSuffix(" ply")
        field(engine, "Thinking depth", "How far ahead it looks. Higher is stronger but slower.", self.depth_spin)
        self.budget_spin = QDoubleSpinBox()
        self.budget_spin.setRange(0.2, 10.0)
        self.budget_spin.setSingleStep(0.1)
        self.budget_spin.setDecimals(1)
        self.budget_spin.setSuffix(" s")
        field(engine, "Time limit", "The longest it thinks about one position.", self.budget_spin)

        arrows = section("Arrows")
        self.top_n_spin = QSpinBox()
        self.top_n_spin.setRange(1, MAX_CANDIDATE_LINES)
        field(arrows, "Suggested moves", "Choose 1 to see only the best move.", self.top_n_spin)
        self.pv_spin = QSpinBox()
        self.pv_spin.setRange(0, 10)
        self.pv_spin.setSuffix(" ply")
        field(arrows, "Follow-up arrows", "The dashed, numbered moves expected after the best one.", self.pv_spin)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(20, 100)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        field(arrows, "Arrow strength", "Lower is more see-through.", self.opacity_slider)
        self.opacity_value = QLabel("85%")
        self.opacity_value.setObjectName("fieldName")
        self.opacity_value.setFixedWidth(38)
        self.opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.opacity_slider.setFixedWidth(120)
        arrows.itemAt(arrows.count() - 1).layout().addWidget(self.opacity_value)
        self.chip_check = QCheckBox("Show the score on the board")
        arrows.addWidget(self.chip_check)

        icons = section("What the icons mean")
        for name in POSITIVE_QUALITIES:
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(QualityIcon(name, 22), 0, Qt.AlignmentFlag.AlignVCenter)
            text = QVBoxLayout()
            text.setSpacing(1)
            chip = QLabel(name)
            chip.setObjectName("qualityChip")
            chip.setToolTip(QUALITY_HELP[name])
            text.addWidget(chip)
            text.addWidget(_hint(QUALITY_HELP[name]))
            row.addLayout(text, 1)
            icons.addLayout(row)

        self.reset_btn = QPushButton("Reset to defaults")
        self.reset_btn.clicked.connect(self._on_reset)
        col.addWidget(self.reset_btn, 0, Qt.AlignmentFlag.AlignLeft)
        col.addStretch(1)

        # Scrolling past a number field must not change its value.
        for spin in (
            self.depth_spin, self.budget_spin, self.top_n_spin,
            self.pv_spin, self.opacity_slider,
        ):
            spin.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            spin.installEventFilter(self)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def _build_log(self) -> QWidget:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setMaximumBlockCount(500)
        col.addWidget(self.log_edit)
        self.clear_log_btn = QPushButton("Clear log")
        self.clear_log_btn.clicked.connect(self.log_edit.clear)
        col.addWidget(self.clear_log_btn, 0, Qt.AlignmentFlag.AlignRight)
        return page

    # -------------------------------------------------------------- layout
    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Fit the game page to the window: side by side when wide, fewer moves when short."""
        wide = self.width() >= SIDE_BY_SIDE_WIDTH
        direction = QBoxLayout.Direction.LeftToRight if wide else QBoxLayout.Direction.TopToBottom
        if self._game_layout.direction() != direction:
            self._game_layout.setDirection(direction)
        self._panel.setMinimumWidth(PANEL_WIDTH if wide else 0)
        self._panel.setMaximumWidth(PANEL_WIDTH if wide else 16777215)
        # The same height for every position, so the board does not jump.
        self.card.setMinimumHeight(CARD_HEIGHT)
        rows = MAX_CANDIDATE_LINES - 1
        if not wide:
            spare = self.height() - CARD_HEIGHT - 460     # what is left after a fair-sized board
            rows = min(rows, (spare - LIST_TITLE_HEIGHT) // ROW_HEIGHT)
            rows = rows if rows >= 2 else 0
        self.moves_panel.set_limit(min(rows, int(self.store.cfg.show_top_n) - 1))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            try:        # a dark title bar in the window's own colour (Windows 10 and 11)
                handle, dwm = ctypes.c_void_p(int(self.winId())), ctypes.windll.dwmapi
                for attribute, value in ((20, 1), (35, 0x1A140F)):
                    dwm.DwmSetWindowAttribute(handle, attribute, ctypes.byref(ctypes.c_int(value)), 4)
            except (AttributeError, OSError):
                pass

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def _connect_signals(self) -> None:
        self.start_btn.clicked.connect(self._on_start)
        self.pause_btn.clicked.connect(self._on_pause)
        self.stop_btn.clicked.connect(self._on_stop)

        self.depth_spin.valueChanged.connect(self._on_depth_changed)
        self.budget_spin.valueChanged.connect(self._on_budget_changed)
        self.top_n_spin.valueChanged.connect(self._on_top_n_changed)
        self.pv_spin.valueChanged.connect(self._on_pv_changed)
        self.chip_check.toggled.connect(self._on_chip_changed)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)

    # ------------------------------------------------------------- helpers
    def _append_log(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        lines = str(text).splitlines() or [""]
        for i, line in enumerate(lines):
            prefix = f"[{stamp}] " if i == 0 else "           "
            self.log_edit.appendPlainText(prefix + line)
        sb = self.log_edit.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _set_status(self, text: str, state: str = "") -> None:
        self._status_text = text
        self._status_state = state
        self.status_label.setText(text)
        _repolish(self.status_label, "state", state)
        name, tone = self._short_state(text, state)
        self.state_pill.setText(name)
        self.state_pill.setToolTip(text)
        _repolish(self.state_pill, "tone", tone)
        self._refresh_card()

    @staticmethod
    def _short_state(text: str, state: str) -> tuple[str, str]:
        """One or two words for the pill next to the tabs, and its colour."""
        low = text.lower()
        if state == "error":
            return "Problem", "error"
        for start, name, tone in (
            ("paused", "Paused", "warn"), ("game over", "Game over", "warn"), ("ready", "Ready", ""),
            ("stopped", "Stopped", ""), ("stopping", "Stopping", ""), ("analysis ready", "Live", "ok"),
            ("calculating", "Thinking", "busy"), ("board found", "Thinking", "busy"),
            ("board re-synced", "Thinking", "busy"), ("first time", "Set-up", "busy"),
        ):
            if low.startswith(start):
                return name, tone
        return ("Paused", "warn") if state == "warn" else ("Looking", "busy")

    def _waiting_message(self) -> tuple[str, str]:
        """Title and text for the card while there is no move to show."""
        text, low = self._status_text, self._status_text.lower()
        if self._status_state == "error":
            return "Something went wrong", text
        if text == FIRST_TIME:
            return "One-time set-up", "Start a new bot game on chess.com. pocket-gm learns your pieces from the starting position."
        if low.startswith("game over"):
            return "Game over", text.partition(" - ")[2] or "Start a new game to continue."
        if low.startswith("paused"):
            return "Paused", "Press Resume to see moves again."
        if low.startswith(("ready", "stopped")):
            return ("Ready" if low.startswith("ready") else "Stopped"), "Press Start to look for your board."
        if low.startswith("stopping"):
            return "Stopping", "One moment."
        if low.startswith(("calculating", "board found", "board re-synced", "analysis ready")):
            return "Board found", "Working out the best move."
        if low.startswith("board view unclear"):
            return "Checking the board", "Part of it seems to be covered or moving."
        if low.startswith(("looking", "starting", "resuming", "running")):
            return "Looking for your board", "Open a bot game on chess.com and keep the whole board visible."
        return "Please wait", text

    def _refresh_card(self) -> None:
        """Show the suggestion, or a message when there is none."""
        problem = self._status_state in ("error", "warn")
        self.game_stack.setCurrentIndex(1 if self._has_suggestion or self.live_view.has_frame() else 0)
        if self._has_suggestion:
            self.status_label.setVisible(problem)
            self.card.setCurrentIndex(0)
            return
        self.status_label.hide()
        if self._waiting_timer.isActive() and self._status_state == "busy":
            return      # the next move is usually ready before the timer ends
        self._waiting_timer.stop()
        title, text = self._waiting_message()
        self.waiting_title.setText(title)
        self.waiting_text.setText(text)
        self.welcome_title.setText(title)
        self.welcome_text.setText(text)
        for label in (self.waiting_title, self.welcome_title):
            _repolish(label, "state", self._status_state)
        self.moves_panel.set_lines([])
        self.card.setCurrentIndex(1)

    @staticmethod
    def _classify_status(text: str) -> str:
        low = text.lower()
        error_words = (
            "error",
            "does not match",
            "unexpected position",
            "did not register",
            "fail-safe",
            "failed",
            "illegal move",
        )
        if any(w in low for w in error_words):
            return "error"
        if "paused" in low or low.startswith("game over"):
            return "warn"
        if any(
            w in low
            for w in (
                "starting",
                "looking",
                "first time",
                "searching",
                "calculating",
                "analyzing",
                "thinking",
                "playing",
                "waiting",
                "running",
                "your turn",
                "verifying",
                "resuming",
                "stopping",
                "board found",
                "board re-synced",
            )
        ):
            return "busy"
        if (
            low.startswith("analysis ready")
            or low.startswith("suggestion ready")
            or low.startswith("stopped")
            or low.startswith("ready")
        ):
            return "ok"
        return ""

    def _sync_ui_from_cfg(self) -> None:
        cfg = self.store.cfg
        self._loading = True
        try:
            self.depth_spin.setValue(max(6, min(24, int(cfg.depth))))
            self.budget_spin.setValue(max(0.2, min(10.0, float(cfg.analysis_budget))))
            self.top_n_spin.setValue(max(1, min(MAX_CANDIDATE_LINES, int(cfg.show_top_n))))
            self.pv_spin.setValue(max(0, min(10, int(cfg.show_pv_plies))))
            self.chip_check.setChecked(bool(cfg.show_eval_chip))
            pct = int(round(max(0.2, min(1.0, float(cfg.arrow_opacity))) * 100))
            self.opacity_slider.setValue(pct)
            self.opacity_value.setText(f"{pct}%")
        finally:
            self._loading = False

        # Write the clamped values back so config and UI agree.
        cfg.depth = int(self.depth_spin.value())
        cfg.analysis_budget = float(self.budget_spin.value())
        cfg.show_top_n = int(self.top_n_spin.value())
        cfg.show_pv_plies = int(self.pv_spin.value())
        cfg.show_eval_chip = bool(self.chip_check.isChecked())
        cfg.arrow_opacity = round(self.opacity_slider.value() / 100.0, 2)
        self.store.save()

    def _update_controls(self) -> None:
        running = self.worker is not None
        stopping = running and self.worker is not None and self.worker.is_stopping()
        self.start_btn.setEnabled(not running)
        self.start_btn.setToolTip(
            "Start the live screen analyzer (auto-locates the board and refreshes arrows)."
            if not running
            else "The live analyzer is already running."
        )
        self.pause_btn.setEnabled(running and not stopping)
        self.stop_btn.setEnabled(running and not stopping)
        # Only the buttons that make sense right now are shown.
        self.start_btn.setVisible(not running)
        self.pause_btn.setVisible(running)
        self.stop_btn.setVisible(running)
        if running and self.worker is not None and self.worker.is_paused():
            self.pause_btn.setText("Resume")
            self.pause_btn.setIcon(self._icons["play"])
        else:
            self.pause_btn.setText("Pause")
            self.pause_btn.setIcon(self._icons["pause"])

    # ------------------------------------------------------------- settings
    def _save_cfg(self, **changes) -> None:
        if self._loading:
            return
        for key, value in changes.items():
            setattr(self.store.cfg, key, value)
        self.store.save()

    def _on_depth_changed(self, value: int) -> None:
        self._save_cfg(depth=int(value))

    def _on_budget_changed(self, value: float) -> None:
        self._save_cfg(analysis_budget=float(value))

    def _on_top_n_changed(self, value: int) -> None:
        self._save_cfg(show_top_n=int(value))
        self._arrange()

    def _on_reset(self) -> None:
        """Every setting on this page back to how it was after installing."""
        default = AppConfig()
        self.depth_spin.setValue(default.depth)
        self.budget_spin.setValue(default.analysis_budget)
        self.top_n_spin.setValue(default.show_top_n)
        self.pv_spin.setValue(default.show_pv_plies)
        self.opacity_slider.setValue(round(default.arrow_opacity * 100))
        self.chip_check.setChecked(default.show_eval_chip)

    def _on_pv_changed(self, value: int) -> None:
        self._save_cfg(show_pv_plies=int(value))

    def _on_chip_changed(self, checked: bool) -> None:
        if self._loading:
            return
        self._save_cfg(show_eval_chip=bool(checked))
        self.overlay.apply_config(self.store.cfg)

    def _on_opacity_changed(self, value: int) -> None:
        self.opacity_value.setText(f"{int(value)}%")
        if self._loading:
            return
        self._save_cfg(arrow_opacity=round(int(value) / 100.0, 2))
        self.overlay.apply_config(self.store.cfg)
        self.live_view.arrows.apply_config(self.store.cfg, chip=False)

    # ------------------------------------------------------------- playback
    def _on_start(self) -> None:
        if self.worker is not None:
            return
        cfg = self.store.cfg
        bridge = WorkerBridge()
        bridge.status.connect(self._on_worker_status)
        bridge.log.connect(self._append_log)
        bridge.overlay.connect(self._on_overlay)
        bridge.frame.connect(self._on_frame)
        bridge.paused.connect(self._on_paused)
        bridge.finished.connect(self._on_finished)
        try:
            source = self._source_factory() if self._source_factory is not None else None
            worker = PlayWorker(bridge, self.store, source=source)
        except Exception as exc:
            self._set_status(f"Could not start: {exc}", "error")
            self._append_log(f"Could not start: {exc}")
            return
        self._bridge = bridge
        self.worker = worker
        self._update_controls()
        self._set_status("Starting live analyzer - looking for the chess board...", "busy")
        self._append_log(f"Starting live analyzer: depth {cfg.depth}, time cap {cfg.analysis_budget:.1f}s.")
        worker.start()

    def _on_pause(self) -> None:
        worker = self.worker
        if worker is None:
            return
        if worker.is_paused():
            worker.resume()
            self._set_status("Resuming...", "busy")
        else:
            worker.pause("Paused")
        self._update_controls()

    def _on_stop(self) -> None:
        worker = self.worker
        if worker is None:
            return
        worker.stop()
        self._append_log("Stopping...")
        self._set_status("Stopping...", "busy")
        self._update_controls()

    def _on_worker_status(self, text: str) -> None:
        self._set_status(text, self._classify_status(text))

    def _on_frame(self, frame) -> None:
        had = self.live_view.has_frame()
        self.live_view.set_frame(frame)
        if had != self.live_view.has_frame():
            self._refresh_card()

    def _on_overlay(self, state) -> None:
        if not (isinstance(state, dict) and state.get("arrows")):
            self._clear_suggestions()
            return
        if state.get("on_board", True):
            self.overlay.set_state(state)
        else:
            self.overlay.clear()
        self.live_view.set_state(state)
        lines = state.get("lines") or []
        self.moves_panel.set_lines(lines)
        why, only, following = state.get("explain_parts") or (state.get("explain", ""), "", "")
        self.pocket.set_piece(state.get("best_piece"), str(state.get("best_quality", "")))
        self.best_move.setText(lines[0]["san"] if lines else "")
        self.best_eval.setText(str(state.get("eval", "")))
        self.best_eval.setVisible(bool(self.best_eval.text()))
        self.turn_label.setText(turn_text(state))
        self.explain_label.setText(why)
        self.only_label.setText(only)
        self.only_label.setVisible(bool(only))
        hidden = state.get("hidden_reason")
        self.next_label.setText("\n".join(filter(None, (following, f"{hidden}." if hidden else ""))))
        self._has_suggestion = True
        self._waiting_timer.stop()
        self._refresh_card()

    def _clear_suggestions(self) -> None:
        self.overlay.clear()
        self.live_view.clear_arrows()
        self.moves_panel.set_lines([])
        self.pocket.set_piece(None)
        self.best_eval.hide()
        for label in (self.best_move, self.best_eval, self.turn_label,
                      self.explain_label, self.only_label, self.next_label):
            label.setText("")
        self.only_label.hide()
        if self._has_suggestion:
            self._has_suggestion = False
            self.turn_label.setText("Thinking about the next move")
            self._waiting_timer.start()
        self._refresh_card()

    def _on_paused(self, flag: bool) -> None:
        self._update_controls()

    def _on_finished(self) -> None:
        sender = self.sender()
        if sender is not None and self._bridge is not None and sender is not self._bridge:
            return
        self.worker = None
        self._bridge = None
        self._clear_suggestions()
        self._on_frame(None)
        self._append_log("Worker stopped.")
        if self._status_state != "error":     # keep the reason visible
            self._set_status("Stopped.", "ok")
        self._update_controls()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._closing = True
        worker = self.worker
        if worker is not None:
            worker.stop()
            try:
                worker.join(timeout=2.0)
            except Exception:
                pass
            self.worker = None
        self.overlay.clear()
        try:
            self.overlay.close()
        except Exception:
            pass
        super().closeEvent(event)
