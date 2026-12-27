"""Regression tests for the live path: real window capture, streaming search,
piece-in-hand handling, fast replies, screen fallback and the in-app live view."""
from __future__ import annotations

import inspect
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess
import numpy as np
from PIL import Image
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

import bot.worker as worker_mod
from bot.capture import DesktopCapture
from bot.config import AppConfig, BoardRect, ConfigStore
from bot.engine import StockfishEngine
from bot.mainwindow import MainWindow
from bot.worker import PlayWorker, build_overlay_state, find_two_ply, is_piece_in_hand
from sim import ENGINE, FakeBridge, FakeDesktop, SimpleStore, SimulatedApp, check, wait_until
from synth import _piece_image, render_board

LOCAL = BoardRect(150, 80, 400, 400)


def arrows(bridge):
    return [o for o in bridge.overlay.snapshot() if o]


def test_helpers() -> None:
    print("== helpers ==")
    b = chess.Board()
    two = b.copy()
    two.push_san("e4"); two.push_san("c5")
    pair = find_two_ply(b, two.board_fen())
    check(pair is not None and [m.uci() for m in pair] == ["e2e4", "c7c5"], "move plus fast reply recognised")
    held = b.copy(); held.remove_piece_at(chess.E1)
    check(is_piece_in_hand(b, held), "a lifted king counts as in hand")
    check(not is_piece_in_hand(b, two) and not is_piece_in_hand(b, b), "a played move / same board does not")


def test_real_capture_contract() -> None:
    print("== real capture backend ==")
    used = set(re.findall(r"(?:self\._source|\bsrc)\.(\w+)\(", inspect.getsource(worker_mod)))
    missing = [n for n in used if not callable(getattr(DesktopCapture, n, None))]
    check("window_rect" in used and not missing, f"DesktopCapture has every method the worker calls ({sorted(used)})")


def test_real_window(app) -> None:
    """The worker must stay bound to a genuine Win32 window (not the test double)."""
    print("== real window ==")
    frame = render_board(chess.Board(), 480).copy()
    image = QImage(frame.data, 480, 480, 1440, QImage.Format.Format_BGR888)

    class Win(QWidget):
        def paintEvent(self, _e):
            p = QPainter(self); p.fillRect(self.rect(), 0xFF262422); p.drawImage(40, 40, image)

    win = Win(); win.setWindowTitle("Chess live test"); win.setGeometry(60, 60, 600, 560); win.show()
    source = DesktopCapture(exclude_pid=0)  # this window belongs to the test process
    hwnd = int(win.winId())
    source.enumerate_windows = lambda: [w for w in DesktopCapture.enumerate_windows(source) if w.hwnd == hwnd]
    bridge = FakeBridge()
    worker = PlayWorker(bridge, SimpleStore(AppConfig(depth=8, analysis_budget=0.4)), source=source)

    def pump_until(pred, timeout, label):
        t0 = time.time()
        while time.time() - t0 < timeout:
            app.processEvents(); time.sleep(0.01)
            if pred():
                return
        raise AssertionError(f"timeout waiting for: {label}")

    pump_until(win.isVisible, 3, "window shown")
    worker.start()
    try:
        pump_until(lambda: any("Analysis ready" in s for s in bridge.status.snapshot()), 15, "analysis of a real window")
        found = sum(1 for l in bridge.log.snapshot() if l.startswith("Board found"))
        check(found == 1, "board found once and kept (no find/lose loop)")
        check(bridge.frame.snapshot() and bridge.frame.last() is not None, "live view receives the board picture")
        check(source.window_rect(hwnd) is not None, "window rect available while open")
        win.showMinimized()
        pump_until(lambda: source.window_rect(hwnd) is None, 3, "minimised window reported as unavailable")
        check(True, "minimised window reported as unavailable")
    finally:
        worker.stop()
        pump_until(lambda: not worker.is_alive(), 10, "worker stopped")
        win.close()


def test_streaming() -> None:
    print("== streaming search ==")
    eng = StockfishEngine(ENGINE)
    try:
        cfg = AppConfig(depth=24, analysis_budget=3.0)
        t0 = time.time()
        s = eng.search(chess.Board(), cfg, chess.WHITE)
        while s.latest is None and time.time() - t0 < 2:
            s.poll(); time.sleep(0.005)
        first = time.time() - t0
        check(s.latest is not None and first < 1.0 and not s.done, f"first full result long before the time cap ({first:.2f}s)")
        check(len({ln.depth for ln in s.latest.lines}) == 1, "all lines come from the same depth")
        s.stop()
        while not s.done and time.time() - t0 < 5:
            s.poll(); time.sleep(0.005)
        check(s.done and time.time() - t0 < 2, "search stops early on request")
    finally:
        eng.close()


class DragApp(SimulatedApp):
    """Can show one piece floating under the cursor, away from its square."""

    held = None  # (square, x, y): centre as a fraction of the board

    def render_board_img(self, n):
        if not self.held:
            return super().render_board_img(n)
        sq, x, y = self.held
        board = self.snapshot_board()
        piece = board.remove_piece_at(sq)
        img = Image.fromarray(render_board(board, n, last_move=self.last_move)[:, :, ::-1].copy())
        c = n // 8
        sprite = _piece_image("neo", ("w" if piece.color else "b") + piece.symbol().lower(), c, c)
        img.paste(sprite, (int(x * n - c / 2), int(y * n - c / 2)), sprite)
        return np.array(img)[:, :, ::-1].copy()


def make(cfg, mode="window"):
    app = DragApp(BoardRect(0, 0, 400, 400), "white")
    app.pause_bot()
    bridge = FakeBridge()
    desk = FakeDesktop(app, LOCAL, mode=mode)
    worker = PlayWorker(bridge, SimpleStore(cfg), source=desk)
    return app, bridge, worker


def test_live_tracking() -> None:
    print("== board changes during a long search ==")
    app, bridge, worker = make(AppConfig(depth=24, analysis_budget=8.0))
    worker.start()
    try:
        wait_until(lambda: arrows(bridge), 10, "early arrows")
        check(not any("Analysis ready" in s for s in bridge.status.snapshot()), "arrows shown before the search finished")
        n = len(bridge.overlay.snapshot())
        t0 = time.time()
        app.play_move(chess.Move.from_uci("e2e4"))
        wait_until(lambda: any(o == {} for o in bridge.overlay.snapshot()[n:]), 3, "stale arrows cleared")
        cleared = time.time() - t0
        wait_until(lambda: arrows(bridge)[-1]["turn"] == "black", 4, "arrows for the reply")
        check(cleared < 1.0, f"stale arrows cleared {cleared:.2f}s after the move")
        check(time.time() - t0 < 3.0, f"new arrows {time.time() - t0:.2f}s after the move (search cap 8 s)")

        print("== covered board ==")
        worker._source.covered = True
        wait_until(lambda: arrows(bridge)[-1]["on_board"] is False, 3, "arrows leave a covered board")
        worker._source.covered = False
        wait_until(lambda: arrows(bridge)[-1]["on_board"] is True, 3, "arrows return when uncovered")
        check(True, "on-board arrows hidden only while the board is covered")

        print("== piece in hand ==")
        for sq in (chess.D7, chess.E8):  # a pawn, then the king
            with app.lock:
                piece = app.board.remove_piece_at(sq)
            time.sleep(1.2)
            with app.lock:
                app.board.set_piece_at(sq, piece)
            time.sleep(0.3)
        # The dragged piece stays visible under the cursor: over an illegal square,
        # between squares, and over a piece of its own colour.
        for sq, x, y in ((chess.D7, 3.5, 5.5), (chess.D7, 5.0, 4.0), (chess.G8, 3.5, 1.5)):
            app.held = (sq, x / 8, y / 8)
            time.sleep(0.9)
            app.held = None
            time.sleep(0.3)
        logs = bridge.log.snapshot()
        check(not any("re-synced" in l or "not recognised" in l for l in logs), "holding a piece keeps the game")
        check(worker.game.ply() == 1, "tracked game unchanged while holding a piece")

        app.held = (chess.D7, 3.5 / 8, 3.5 / 8)  # hover a legal square, then put it back
        wait_until(lambda: worker.game.ply() == 2, 3, "hover over a legal square seen")
        app.held = None
        wait_until(lambda: worker.game.ply() == 1, 3, "game rewound when the piece is put back")
        check(worker.game.fen() == app.snapshot_board().fen(), "full game state kept after the hover")

        print("== bad frame during a search ==")
        real, failures = worker.vision.recognise, []

        def flaky(*a, **k):
            if not failures:
                failures.append(1)
                raise ValueError("bad frame")
            return real(*a, **k)

        worker.vision.recognise = flaky
        app.last_move = None  # changes the picture, not the position
        wait_until(lambda: failures, 3, "bad frame injected")
        time.sleep(0.3)
        check(not worker.is_paused(), "one unreadable frame does not pause the analyzer")

        print("== fast reply ==")
        with app.lock:
            app.board.push_uci("e7e5"); app.board.push_uci("g1f3")
        wait_until(lambda: worker.game.ply() == 3, 5, "two moves followed at once")
        check(not any("re-synced" in l for l in bridge.log.snapshot()), "two quick moves tracked without a re-sync")
    finally:
        worker.stop(); worker.join(10); app.close()


def test_screen_mode_and_live_view(app) -> None:
    print("== screen fallback / live view ==")
    sim, bridge, worker = make(AppConfig(depth=6, analysis_budget=0.3), mode="screen")
    worker.start()
    try:
        wait_until(lambda: arrows(bridge), 10, "arrows in screen mode")
        check(arrows(bridge)[-1]["on_board"] is False, "screen capture never draws over the captured board")
    finally:
        worker.stop(); worker.join(10); sim.close()

    eng = StockfishEngine(ENGINE)
    board = chess.Board(); board.push_san("e4")
    cfg = AppConfig(depth=8, analysis_budget=0.4)
    state = build_overlay_state(board, eng.analyse(board, cfg, board.turn), cfg, "white")
    eng.close()
    with tempfile.TemporaryDirectory() as tmp:
        win = MainWindow(ConfigStore(Path(tmp)), autostart=False)
        win.show()
        win.live_view.set_frame(render_board(board, 400))
        win._on_overlay({**state, "on_board": False, "board": [0, 0, 400, 400]})
        app.processEvents()
        check(not win.overlay.isVisible() and win.live_view.arrows.isVisible(), "arrows in the live view only")
        check(win.best_move.text() == state["lines"][0]["san"], f"best move shown ({win.best_move.text()})")
        win.live_view.arrows._visible_group = 2
        win._on_overlay({**state, "on_board": False})
        check(win.live_view.arrows._visible_group == 2, "refinement does not restart the arrow animation")
        win._on_overlay({})
        check(not win.live_view.arrows.isVisible() and win.live_view.has_frame(), "arrows cleared, picture kept")
        win.live_view.set_frame(None)
        check(not win.live_view.has_frame(), "picture cleared when the board is lost")
        win.close()


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    test_helpers()
    test_real_capture_contract()
    test_streaming()
    test_live_tracking()
    test_screen_mode_and_live_view(app)
    if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        test_real_window(app)
    else:
        print("  SKIPPED: real window test needs a visible desktop")
    print("ALL LIVE TESTS PASSED")


if __name__ == "__main__":
    main()
