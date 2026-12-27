"""UI-driven end-to-end tests: MainWindow Start/Pause/Resume/Stop with an
auto-located simulated chess.com window, the real Stockfish engine and the
quality-arrow overlay (offscreen Qt)."""
from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

from bot.config import BoardRect, ConfigStore
from bot.mainwindow import MainWindow
from bot.quality import POSITIVE_QUALITIES, QUALITY_COLORS
from bot.theme import STYLESHEET
from sim import FakeDesktop, SimulatedApp, check
from test_ui import pump

WINDOW_LOCAL = BoardRect(150, 80, 400, 400)
WINDOW_FRAME = BoardRect(-20, -10, 690, 570)


def ui_wait(predicate, timeout: float, label: str) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if predicate():
            return
        pump(30)
    raise AssertionError(f"timeout waiting for: {label}")


def near(rect, expected, tol: int = 12) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(rect, expected))


def stop_cleanly(win: MainWindow, timeout: float = 12.0) -> None:
    if win.worker is not None:
        win.stop_btn.click()
        ui_wait(lambda: win.worker is None, timeout, "worker stopped from UI")


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setStyleSheet(STYLESHEET)

    _run(app, {})


def _run(app, holder: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        store = ConfigStore(Path(tmp))
        store.cfg.engine_path = str(ROOT / "bin" / "stockfish.exe")
        store.cfg.depth = 6
        store.cfg.analysis_budget = 0.3
        store.save()

        # ================================================================
        # Session 0: live analyzer autostart (no Start click, no mouse).
        # ================================================================
        print("== Live analyzer autostarts from the window ==")
        sim0 = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_seed=23, bot_delay=1.6)
        desk0 = FakeDesktop(sim0, WINDOW_LOCAL, frame_rect=WINDOW_FRAME)
        holder["desk"] = desk0
        holder["sim"] = sim0
        win0 = MainWindow(store, source_factory=lambda: holder["desk"])  # autostart defaults to True
        win0.show()
        try:
            ui_wait(lambda: win0.worker is not None, 6.0, "worker autostarted when the window opened")
            check(not win0.start_btn.isEnabled(), "Start disabled once autostarted")
            check(win0.pause_btn.isEnabled() and win0.stop_btn.isEnabled(), "Pause/Stop enabled once autostarted")
            ui_wait(lambda: win0.overlay.isVisible() and bool(win0.overlay._state), 25.0, "autostart arrows visible")
            state0 = win0.overlay._state
            check(state0["color"] == "white", "overlay orientation auto-detected on autostart")
            check(
                near(win0.overlay.geometry().getRect(), desk0.screen_board.as_list(), 12),
                f"overlay on the auto-detected board ({win0.overlay.geometry().getRect()} ~ {desk0.screen_board.as_list()})",
            )
            logs0 = win0.log_edit.toPlainText()
            check("Board found" in logs0 and "White at the bottom" in logs0, "autostart log reports the auto-detected board")
            ui_wait(lambda: win0.status_label.text().startswith("Analysis ready (White to move)"), 10.0, "analysis-ready status while waiting")
            check(win0.status_label.property("state") == "ok", "analysis-ready status styled ok")
            check(sim0.ply() == 0, "autostarted analyzer leaves a fresh board alone")

            # Human plays 1.e4 on screen (simulated direct board edit); the bot replies.
            sim0.play_move(chess.Move.from_uci("e2e4"))
            ui_wait(lambda: win0.worker is not None and win0.worker.game.ply() >= 2, 25.0, "analyzer follows human move and bot reply")
            check(win0.worker is not None and win0.worker.game.turn == chess.WHITE, "tracked game has White to move after 1...reply")
            ui_wait(
                lambda: win0.overlay.isVisible() and win0.status_label.text().startswith("Analysis ready (White to move)"),
                15.0,
                "fresh arrows after the bot reply",
            )
            logs0 = win0.log_edit.toPlainText()
            check("Move played: e4" in logs0, "human move tracked from pixels")
            check("Bot:" in logs0, "bot reply tracked from pixels")
            check("Analysis:" in logs0, "analysis logged in analyzer mode")
            check(win0.worker is not None and win0.worker.game.board_fen() == sim0.fen(), "tracked board equals the simulated screen")

            # Pause clears arrows; a move made while paused is followed on Resume.
            win0.pause_btn.click()
            check(win0.worker.is_paused() and win0.pause_btn.text() == "Resume", "paused from UI")
            ui_wait(lambda: win0.status_label.text().startswith("Paused"), 4.0, "paused status")
            ui_wait(lambda: not win0.overlay.isVisible() and win0.overlay._state is None, 4.0, "overlay cleared while paused")
            sim0.pause_bot()
            ply_paused0 = sim0.ply()
            tracked_paused0 = win0.worker.game.ply()
            with sim0.lock:
                legal_pawn = next(
                    m for m in sim0.board.legal_moves if sim0.board.piece_at(m.from_square).piece_type == chess.PAWN
                )
            sim0.play_move(legal_pawn)
            pump(350)
            check(sim0.ply() == ply_paused0 + 1 and win0.worker.game.ply() == tracked_paused0, "tracked game frozen while paused")
            check(not win0.overlay.isVisible(), "overlay stays hidden while paused")
            win0.pause_btn.click()
            check(win0.pause_btn.text() == "Pause", "button shows Pause again after Resume")
            ui_wait(lambda: win0.worker is not None and win0.worker.game.ply() == tracked_paused0 + 1, 15.0, "resume follows the move made while paused")
            ui_wait(
                lambda: win0.overlay.isVisible() and win0.status_label.text().startswith("Analysis ready (Black to move)"),
                15.0,
                "analyzer shows the side to move after resume",
            )
            check(win0.overlay._state is not None and win0.overlay._state["color"] == "white", "arrows stay aligned with the board orientation")

            win0.stop_btn.click()
            ui_wait(lambda: win0.worker is None, 12.0, "autostarted worker stopped from UI")
            pump(40)
            check(win0.start_btn.isEnabled(), "Start available again after Stop")
            check(win0.status_label.text().startswith("Stopped"), f"status after Stop: {win0.status_label.text()}")
            check(desk0.closed, "autostart capture source closed on Stop")
        finally:
            if win0.worker is not None:
                win0.worker.stop()
                win0.worker.join(timeout=6.0)
            sim0.close()
            win0.close()
            pump(40)

        # ================================================================
        # Start and Stop from the main window's buttons (no autostart).
        # ================================================================
        print("== Start and Stop from main window ==")
        sim = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_seed=5, bot_delay=0.12)
        desk = FakeDesktop(sim, WINDOW_LOCAL, frame_rect=WINDOW_FRAME)
        holder["desk"] = desk
        holder["sim"] = sim
        win = MainWindow(store, source_factory=lambda: holder["desk"], autostart=False)
        win.show()
        pump(60)
        try:
            check(win.start_btn.isEnabled(), "Start enabled before launch")
            win.start_btn.click()
            ui_wait(lambda: win.worker is not None and win.overlay.isVisible() and bool(win.overlay._state), 25.0, "arrows after Start")
            check(not win.start_btn.isEnabled() and win.pause_btn.isEnabled(), "Start disabled while running")
            ui_wait(lambda: win.status_label.text().startswith("Analysis ready"), 15.0, "analysis status")
            win.pause_btn.click()
            pump(40)
            check(win.worker.is_paused() and win.pause_btn.text() == "Resume", "paused from UI")
            win.pause_btn.click()
            pump(40)
            check(not win.worker.is_paused() and win.pause_btn.text() == "Pause", "resumed from UI")
            win.stop_btn.click()
            ui_wait(lambda: win.worker is None, 12.0, "worker stopped from UI")
            pump(40)
            check(win.start_btn.isEnabled() and not win.overlay.isVisible(), "Start available again after Stop")
            check(desk.closed, "capture source closed when the worker stopped")
        finally:
            if win.worker is not None:
                win.worker.stop()
                win.worker.join(timeout=6.0)
            sim.close()
            win.close()
            pump(40)

    print("ALL UI-PLAY TESTS PASSED")


if __name__ == "__main__":
    main()
