"""Offscreen UI tests: main window state, settings, config migration, overlay."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from dataclasses import fields
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess
import numpy as np
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QLabel

from bot.config import AppConfig, MAX_CANDIDATE_LINES, ConfigStore
from bot.engine import Analysis, EngineLine
from bot.liveview import _bar_text
from bot.mainwindow import MainWindow
from bot.overlay import ArrowOverlay
from bot.quality import POSITIVE_QUALITIES, QUALITY_COLORS
from bot.theme import STYLESHEET
from bot.worker import FIRST_TIME, build_overlay_state, move_in_words


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print("  ok:", msg)


def pump(ms: int = 30) -> None:
    app = QApplication.instance()
    t0 = time.time()
    while time.time() - t0 < ms / 1000.0:
        app.processEvents()
        time.sleep(0.008)


def render_widget(widget) -> QImage:
    w, h = widget.width(), widget.height()
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    widget.render(p, QPoint(0, 0))
    p.end()
    return img


def sample_alpha(widget) -> int:
    img = render_widget(widget)
    w, h = img.width(), img.height()
    cnt = 0
    for y in range(0, h, 3):
        for x in range(0, w, 3):
            if img.pixelColor(x, y).alpha() > 0:
                cnt += 1
    return cnt


def count_palette_pixels(widget, hex_color: str, tol: int = 45) -> int:
    c = hex_color.lstrip("#")
    tr, tg, tb = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    img = render_widget(widget)
    w, h = img.width(), img.height()
    cnt = 0
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            col = img.pixelColor(x, y)
            if col.alpha() < 120:
                continue
            if abs(col.red() - tr) <= tol and abs(col.green() - tg) <= tol and abs(col.blue() - tb) <= tol:
                cnt += 1
    return cnt


def make_state(board_rect=None, color="white", rev=1):
    board = chess.Board()
    analysis = Analysis(
        lines=[
            EngineLine(moves=[chess.Move.from_uci(m) for m in pv], score_cp=cp, depth=14)
            for pv, cp in [
                (["e2e4", "e7e5", "g1f3", "b8c6"], 40),
                (["d2d4", "d7d5"], 36),
                (["g1f3", "d7d5"], 10),
                (["c2c4", "e7e5"], -40),
                (["b1c3", "d7d5"], -200),
            ]
        ],
        depth=14,
        multipv=5,
    )
    cfg = AppConfig(show_top_n=5, show_pv_plies=3, show_eval_chip=True, arrow_opacity=0.85)
    state = build_overlay_state(board, analysis, cfg, color, rev)
    if board_rect is not None:
        state["board"] = list(board_rect)
    return state


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)

    with tempfile.TemporaryDirectory() as tmp:
        store = ConfigStore(Path(tmp))
        win = MainWindow(store, autostart=False)
        win.show()
        pump(80)

        # --- 1. initial state -----------------------------------------
        print("== initial state ==")
        check(win.start_btn.isEnabled(), "Start enabled immediately (no calibration)")
        check(not win.pause_btn.isEnabled() and not win.stop_btn.isEnabled(), "Pause/Stop disabled while idle")
        check(win.status_label.text().startswith("Ready"), f"initial status: {win.status_label.text()}")
        check("automatically" in win.log_edit.toPlainText(), "log explains automatic board detection")
        check("live screen analyzer" in win.log_edit.toPlainText().lower(), "log introduces the live screen analyzer")
        check("mouse is never touched" in win.log_edit.toPlainText().lower(), "log says the mouse is never touched")
        for removed in ("select_btn", "color_combo", "capture_btn", "test_btn", "board_value", "templates_value", "bundle", "_capture"):
            check(not hasattr(win, removed), f"manual calibration member removed: {removed}")
        check(not hasattr(win, "select_btn"), "no manual region selection UI")

        # --- 2. quality legend ----------------------------------------
        print("== quality legend ==")
        chips = win.findChildren(QLabel, "qualityChip")
        names = [c.text() for c in chips]
        check(len(names) == 5 and set(names) == set(POSITIVE_QUALITIES), f"legend chips: {names}")
        check(all(c.toolTip() for c in chips), "legend chips have explanations")
        check(win.top_n_spin.minimum() == 1 and win.top_n_spin.maximum() == MAX_CANDIDATE_LINES == 5, "candidate lines 1-5 so all quality tiers can show")

        # --- 3. overlay: geometry, badges, stagger, live controls -----
        print("== overlay ==")
        overlay = Box(ArrowOverlay)
        overlay.apply_config(store.cfg)
        state = make_state((100, 80, 480, 480), "white", 1)
        check([a["quality"] for a in state["arrows"] if a["group"] == 0] == ["Best", "Best", "Good"], "state: candidates Best, Best, Good (worse moves hidden)")
        overlay.set_state(state)
        pump(30)
        check(overlay.isVisible(), "overlay visible with state")
        check(overlay.geometry() == QRect(100, 80, 480, 480), f"overlay geometry follows state board ({overlay.geometry().getRect()})")
        check(overlay._color == "white", "overlay colour from state")
        check(overlay._visible_group == 0 and overlay._max_group == 3, "PV arrows start hidden (3 groups)")
        a_g0 = sample_alpha(overlay)
        check(a_g0 > 200, f"overlay draws pixels ({a_g0} sampled)")
        check(count_palette_pixels(overlay, QUALITY_COLORS["Best"]) > 20, "Best quality colour drawn as badge")
        check(count_palette_pixels(overlay, QUALITY_COLORS["Good"]) > 10, "Good quality colour drawn as badge")
        check(count_palette_pixels(overlay, QUALITY_COLORS["Blunder"]) == 0, "no Blunder colour drawn (negative line hidden)")
        t0 = time.time()
        while time.time() - t0 < 1.5 and overlay._visible_group < overlay._max_group:
            pump(40)
        check(overlay._visible_group == overlay._max_group == 3, f"PV arrow groups revealed ({overlay._visible_group})")
        a_all = sample_alpha(overlay)
        check(a_all > a_g0, f"more pixels drawn after reveal ({a_g0} -> {a_all})")

        # Move the board: geometry follows the new state, colour switches.
        st2 = make_state((140, 90, 400, 400), "black", 2)
        overlay.set_state(st2)
        pump(20)
        check(overlay.geometry() == QRect(140, 90, 400, 400), f"overlay follows new board rect ({overlay.geometry().getRect()})")
        check(overlay._color == "black", "overlay colour updates from state")
        check(overlay._state["rev"] == 2, "state rev updated")
        overlay.clear()
        pump(20)
        check(not overlay.isVisible() and overlay._state is None, "overlay cleared")
        overlay.close()
        pump(10)

        # Window overlay wiring through _on_overlay.
        st_main = make_state((120, 70, 640, 640), "white", 5)
        win._on_overlay(st_main)
        pump(30)
        check(win.overlay.isVisible(), "MainWindow shows overlay on arrow state")
        check(win.overlay.geometry() == QRect(120, 70, 640, 640), "window overlay geometry follows state board")
        # Live opacity + chip through main window controls.
        win.opacity_slider.setValue(50)
        check(abs(store.cfg.arrow_opacity - 0.5) < 1e-9, "opacity saved")
        check(abs(win.overlay._state["opacity"] - 0.5) < 1e-9, "window overlay opacity updated live")
        win.chip_check.setChecked(False)
        check(win.overlay._state["chip"] is False, "chip checkbox applies live to window overlay")
        win.opacity_slider.setValue(60)
        check(abs(store.cfg.arrow_opacity - 0.6) < 1e-9, "opacity persisted 60%")
        check(abs(win.overlay._state["opacity"] - 0.6) < 1e-9, "window overlay opacity 60%")
        win.chip_check.setChecked(True)
        win.opacity_slider.setValue(50)
        win._on_overlay({})
        pump(20)
        check(not win.overlay.isVisible() and win.overlay._state is None, "MainWindow clears overlay on empty state")

        win._on_overlay(make_state((0, 0, 400, 400)))
        check(bool(win.explain_label.text()), f"move explanation shown: {win.explain_label.text()}")
        win._on_overlay({})
        check(win.explain_label.text() == "", "explanation cleared with the arrows")

        # --- 3b. game page --------------------------------------------
        print("== game page ==")
        win._waiting_timer.stop()
        win._set_status("Looking for the chess board...", "busy")
        check(win.card.currentIndex() == 1 and "Looking" in win.waiting_title.text() and win.game_stack.currentIndex() == 0, "a message while there is no board")
        win._set_status(FIRST_TIME, "busy")
        check("new bot game" in win.waiting_text.text(), "first-time instructions in the card")
        win._set_status("Error: boom", "error")
        check("boom" in win.waiting_text.text() and win.state_pill.text() == "Problem", "the error itself is shown")

        win._set_status("Analysis ready (White to move): Best", "ok")
        ours = make_state((0, 0, 400, 400))
        win._on_overlay(ours)
        check(win.card.currentIndex() == 0 and win.best_move.text() == "e4", "the card shows the best move")
        check(win.turn_label.text() == "Your best move: pawn to e4", "our move is called ours")
        check(win.state_pill.text() == "Live" and win.status_label.isHidden(), "no extra status line when all is well")
        check(win.only_label.isHidden(), "no only-move callout for equal moves")
        win._on_overlay({**ours, "explain_parts": ("a", "Only good move", "b")})
        check(not win.only_label.isHidden() and win.next_label.text() == "b", "only-move callout and reply shown")
        win._on_overlay({**make_state((0, 0, 400, 400), "black"), "hidden_reason": "Arrows hidden"})
        check(win.turn_label.text() == "The bot's best move: pawn to e4", "the bot's move is not called ours")
        check("Arrows hidden." in win.next_label.text(), "the reason for hidden arrows is shown")
        win._set_status("Error: boom", "error")
        check(not win.status_label.isHidden(), "a problem is visible next to a suggestion")

        win._set_status("Calculating (White to move)...", "busy")
        win._on_overlay({})
        check(win.card.currentIndex() == 0 and not win.best_move.text(), "no flicker and no stale move between positions")
        win._waiting_timer.stop()
        win._refresh_card()
        check(win.card.currentIndex() == 1, "a message when the next move takes long")
        win._on_overlay(ours)
        win._on_overlay({})
        win._set_status("Paused", "warn")
        check(win.card.currentIndex() == 1 and win.waiting_title.text() == "Paused", "pausing shows at once")

        check(win.game_stack.currentIndex() == 0, "opening screen again without a board")
        win._on_frame(np.zeros((80, 80, 3), np.uint8))
        check(win.game_stack.currentIndex() == 1, "the board replaces the opening screen")
        win._on_frame(None)
        win._on_overlay(ours)
        check(win.moves_panel.title.text() == "Also good" and win.moves_panel.rows[0].san.text() == "d4", "the best move is not listed twice")
        win._on_overlay({**ours, "lines": ours["lines"][:1]})
        check(win.moves_panel.title.text() == "No other good moves here", "says so when nothing else is good")
        for fen, uci, words in (
            (chess.STARTING_FEN, "g1f3", "knight to f3"),
            ("4k3/8/8/3n4/8/8/8/3QK3 w - - 0 1", "d1d5", "queen takes on d5"),
            ("4k3/8/8/8/8/8/8/4K2R w K - 0 1", "e1g1", "castle kingside"),
            ("r3k3/8/8/8/8/8/8/4K3 b q - 0 1", "e8c8", "castle queenside"),
            ("7k/P7/8/8/8/8/8/K7 w - - 0 1", "a7a8q", "pawn to a8, becomes a queen"),
        ):
            check(move_in_words(chess.Board(fen), chess.Move.from_uci(uci)) == words, words)
        for size, down, rows in (((400, 560), True, 0), ((460, 700), True, 0), ((460, 900), True, 4), ((1000, 700), False, 4)):
            win.resize(*size)
            pump(20)
            stacked = win.live_view.geometry().bottom() < win._panel.geometry().top()
            check(stacked == down and win.moves_panel._limit == rows, f"layout at {size[0]}x{size[1]}")
            inside = win.pages.rect().contains(win._panel.geometry())
            check(inside and win.live_view.height() >= 140, "nothing cut off")
        for index in range(3):
            win.tabs.setCurrentIndex(index)
            check(win.pages.currentIndex() == index, f"page {index} opens from its tab")
        win.tabs.setCurrentIndex(0)
        win.depth_spin.setValue(9)
        win.chip_check.setChecked(False)
        win.reset_btn.click()
        check(store.cfg.depth == AppConfig().depth and store.cfg.show_eval_chip, "Reset to defaults")
        win.opacity_slider.setValue(50)
        check([_bar_text(t) for t in ("+0.45", "-12.30", "-M3", "0.00")] == ["0.5", "12", "M3", "0.0"], "short scores for the bar")
        win._on_overlay({})

        # --- 4. settings live updates + persistence -------------------
        print("== settings ==")
        win.depth_spin.setValue(10)
        win.budget_spin.setValue(1.5)
        win.top_n_spin.setValue(5)
        win.pv_spin.setValue(3)
        saved = json.loads(store.path.read_text(encoding="utf-8"))
        known_keys = {f.name for f in fields(AppConfig)}
        check(set(saved) == known_keys, f"config.json holds only engine/timing/overlay keys ({sorted(saved)})")
        check(saved["depth"] == 10, "settings saved to config.json")
        check(abs(saved["arrow_opacity"] - 0.5) < 1e-9, "opacity saved to config.json")
        check(store.cfg.show_top_n == 5, "config values consistent")

        # --- 5. status classification ---------------------------------
        print("== status classification ==")
        cls = MainWindow._classify_status
        check(cls("Board does not match any legal next move. Paused for safety") == "error", "mismatch -> error")
        check(cls("Engine error: boom") == "error", "engine error -> error")
        check(cls("Paused") == "warn", "paused -> warn")
        check(cls("Game over - Checkmate (1-0, White wins)") == "warn", "game over -> warn")
        check(cls("Board found - White at the bottom, White to move (805x805).") == "busy", "board found -> busy")
        check(cls("Looking for the chess board...") == "busy", "looking -> busy")
        check(cls("Thinking 2.1s - Best +0.31 1. e4") == "busy", "thinking -> busy")
        check(cls("Board re-synced - Black to move - analyzing...") == "busy", "re-sync -> busy")
        check(cls("Analysis ready (Black to move): Best +0.31 1. e4") == "ok", "analysis ready -> ok")
        check(cls("Suggestion ready (auto-play off): Best +0.31 1. e4") == "ok", "legacy suggestion status -> ok")
        check(cls("Stopped.") == "ok", "stopped -> ok")

        # --- 6. reload window picks up config -------------------------
        print("== reload persistence ==")
        store_reload = ConfigStore(Path(tmp))
        win_re = MainWindow(store_reload, autostart=False)
        pump(50)
        check(win_re.start_btn.isEnabled(), "Start enabled after reload")
        check(win_re.depth_spin.value() == 10, "settings restored in UI")
        check(win_re.top_n_spin.value() == 5 and win_re.pv_spin.value() == 3, "arrow counts restored in UI")
        check(abs(win_re.opacity_slider.value() - 50) <= 1, "opacity restored in UI")
        win_re.close()
        win.close()
        pump(30)

    # --- 7. stale calibration config/templates migrated on startup ----
    print("== legacy config migration ==")
    with tempfile.TemporaryDirectory() as tmp2:
        data = Path(tmp2) / "data"
        data.mkdir(parents=True)
        legacy_npz = data / "templates.npz"
        legacy_npz.write_bytes(b"stale manual templates")
        legacy_cfg = {
            "board": [238, 156, 807, 804],
            "our_color": "black",
            "templates_rect": [238, 156, 807, 804],
            "templates_color": "black",
            "engine_path": "bin/stockfish.exe",
            "rating": 9999,
            "depth": 99,
            "analysis_budget": 0.01,
            "think_min": -3.0,
            "think_max": 0.0,
            "auto_play": False,
            "show_top_n": 9,
            "show_pv_plies": 99,
            "show_eval_chip": False,
            "arrow_opacity": 5.0,
            "some_unknown_key": 123,
        }
        (data / "config.json").write_text(json.dumps(legacy_cfg), encoding="utf-8")
        store2 = ConfigStore(Path(tmp2))
        check(not legacy_npz.exists(), "stale data/templates.npz deleted")
        cfg2 = store2.cfg
        check(not hasattr(cfg2, "board") and not hasattr(cfg2, "our_color"), "legacy board/side fields gone from config")
        check(cfg2.show_top_n == 5, f"show_top_n clamped to 1-5 (got {cfg2.show_top_n})")
        check(not hasattr(cfg2, "rating") and cfg2.depth == 30, "old rating dropped, depth clamped")
        check(cfg2.analysis_budget == 0.05, "budget clamped to minimum")
        check(cfg2.show_eval_chip is False, "kept known user prefs")
        check(cfg2.show_pv_plies == 10, "pv plies clamped to 10")
        check(cfg2.arrow_opacity == 1.0, "opacity clamped to 1.0")
        cleaned = json.loads((data / "config.json").read_text(encoding="utf-8"))
        check(set(cleaned) == {f.name for f in fields(AppConfig)}, "legacy/unknown keys stripped from saved config")
        check("some_unknown_key" not in cleaned and "our_color" not in cleaned, "no stale keys remain")

        # show_top_n low clamp
        (data / "config.json").write_text(json.dumps({"show_top_n": 0}), encoding="utf-8")
        store3 = ConfigStore(Path(tmp2))
        check(store3.cfg.show_top_n == 1, "show_top_n=0 clamped up to 1")
        win3 = MainWindow(store3, autostart=False)
        win3.show()
        pump(40)
        check(win3.top_n_spin.value() == 1 and win3.start_btn.isEnabled(), "window loads migrated config, Start enabled")
        win3.close()
        pump(20)

    # --- 7b. autostart timer fires on open ----------------------------
    print("== autostart timer ==")
    with tempfile.TemporaryDirectory() as tmp_auto:
        store_a = ConfigStore(Path(tmp_auto))

        def bad_source():
            raise RuntimeError("no capture source in this UI test")

        win_a = MainWindow(store_a, source_factory=bad_source)  # autostart defaults to True
        win_a.show()
        pump(60)
        check(win_a.worker is None, "failed autostart leaves no worker")
        check(win_a.status_label.text().startswith("Could not start"), f"opening the window starts the analyzer: {win_a.status_label.text()}")
        check(win_a.status_label.property("state") == "error", "failed autostart shown as error")
        check(win_a.start_btn.isEnabled(), "Start still available after failed autostart")
        win_a.close()
        pump(20)

    # --- 8. corrupted config falls back to defaults -------------------
    print("== corrupt config ==")
    with tempfile.TemporaryDirectory() as tmp3:
        data = Path(tmp3) / "data"
        data.mkdir(parents=True)
        (data / "config.json").write_text("{not json", encoding="utf-8")
        store4 = ConfigStore(Path(tmp3))
        check(store4.cfg == AppConfig(), "corrupted config falls back to defaults")

    print("ALL UI TESTS PASSED")


class Box:
    """Tiny holder so overlay helpers work on a standalone widget."""

    def __init__(self, cls):
        self.widget = cls()
        self.applied = []

    def __getattr__(self, name):
        return getattr(self.widget, name)

    def state_opacity(self):
        import copy

        state = copy.deepcopy(self.widget._state) if self.widget._state else None
        return None if state is None else state.get("opacity")


if __name__ == "__main__":
    main()
