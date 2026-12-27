"""Bugs that were found once and must stay fixed."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import chess
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication

import bot.overlay as overlay_mod
from bot.config import AppConfig, BoardRect, ConfigStore
from bot.mainwindow import MainWindow
from bot.worker import PlayWorker, explain_change, is_drawn_by_rule, repair_turn, result_text
from sim import FakeBridge, FakeDesktop, SimpleStore, SimulatedApp, check, wait_until


class Session:
    def __init__(self, moves=(), color="white", bot=False, **cfg):
        self.app = SimulatedApp(BoardRect(0, 0, 400, 400), color, bot_delay=0.1)
        if not bot:
            self.app.pause_bot()
        for san in moves:
            self.app.play_move(self.app.board.parse_san(san))
        self.desk = FakeDesktop(self.app, BoardRect(150, 80, 400, 400))
        self.store = SimpleStore(AppConfig(**{"depth": 6, "analysis_budget": 0.3, **cfg}))
        self.bridge = FakeBridge()
        extra = {"drag_fn": self.app.drag, "seed": 1} if "auto_play" in cfg else {}
        self.worker = PlayWorker(self.bridge, self.store, source=self.desk, **extra)
        self.worker.start()

    def synced(self) -> bool:
        w = self.worker
        return w.binding is not None and w.analysis is not None and w.game.board_fen() == self.app.fen()

    def __enter__(self):
        wait_until(self.synced, 20, "first analysis")
        return self

    def __exit__(self, *exc):
        self.worker.stop()
        self.worker.join(10)
        self.app.close()

    def logs(self) -> str:
        return "\n".join(self.bridge.log.snapshot())


def test_tracking() -> None:
    print("== tracking ==")
    with Session(["e4", "e5"]) as s:
        s.app.color = "black"
        s.app.mutate(lambda b: b.reset())
        s.app.last_move = None
        wait_until(lambda: s.worker.our_color_name == "black" and s.synced(), 10, "colours swapped")
        s.app.play_move(chess.Move.from_uci("e2e4"))
        wait_until(lambda: s.synced() and s.worker.game.turn == chess.BLACK, 10, "next move as Black")
        check(True, "new game with the other colour is read the right way round")

        s.worker.engine.engine.transport.kill()
        s.app.play_move(chess.Move.from_uci("e7e5"))
        wait_until(lambda: s.synced() and "restarted it" in s.logs(), 15, "Stockfish restarted")
        check(not s.bridge.paused.snapshot(), "a dead Stockfish is replaced without pausing")

    with Session() as s:
        s.app.play_move(chess.Move.from_uci("e2e3"))       # hovered long enough to look played
        wait_until(s.synced, 5, "hover seen")
        s.app.mutate(lambda b: (b.pop(), b.push_san("e4")))
        started = time.time()
        wait_until(s.synced, 4, "real move")
        check(s.worker.game.peek().uci() == "e2e4", f"dropped elsewhere after hovering ({time.time() - started:.1f}s)")

    with Session() as s:
        for san in ("e4", "e5", "Ke2", "Ke7"):
            s.app.play_move(s.app.board.parse_san(san))
            wait_until(s.synced, 6, san)
        s.app.mutate(lambda b: (b.pop(), b.pop()))
        wait_until(s.synced, 6, "take back")
        check(s.worker.game.castling_xfen() == "KQkq", "taking back two king moves keeps castling")
        s.app.play_move(chess.Move.from_uci("e1e2"))
        wait_until(s.synced, 6, "Ke2")
        s.desk.resize_window(BoardRect(150, 80, 440, 440))
        wait_until(lambda: s.worker.binding and s.worker.binding.screen.w > 420 and s.synced(), 10, "resized")
        check(s.worker.game.castling_xfen() == "kq", "resizing keeps the game's castling rights")


def test_rules() -> None:
    print("== rules ==")
    b = chess.Board("4k3/8/8/8/8/8/4Q3/4K3 w - - 0 1")
    repair_turn(b)
    check(b.turn == chess.BLACK and b.is_valid(), "the side in check is the side to move")
    b = chess.Board()
    for san in ["Nf3", "Nf6", "Ng1", "Ng8"] * 2:
        b.push_san(san)
    check(is_drawn_by_rule(b) and "Threefold" in result_text(b), "threefold repetition ends the game")
    check(explain_change(chess.Board(), chess.STARTING_BOARD_FEN) is None, "no change, nothing to explain")


def test_settings() -> None:
    print("== settings and window ==")
    with Session() as s:
        s.store.update(arrow_opacity=0.3, show_eval_chip=False)
        s.desk.move_window(40, 30)
        wait_until(lambda: (s.bridge.overlay.last() or {}).get("opacity") == 0.3, 5, "new opacity")
        check(s.bridge.overlay.last()["chip"] is False, "settings survive a window move")

    qt = QApplication.instance() or QApplication(sys.argv)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "data" / "config.json"
        path.parent.mkdir()
        path.write_text(json.dumps({"depth": 12, "show_pv_plies": None, "show_eval_chip": "false", "auto_play": "true",
                                    "engine_path": "", "arrow_opacity": "x"}), encoding="utf-8-sig")
        cfg = ConfigStore(Path(tmp)).cfg
        check(cfg.depth == 12 and cfg.show_pv_plies == 4 and cfg.show_eval_chip is True and cfg.arrow_opacity == 0.85
              and cfg.engine_path == "bin/stockfish.exe", "bad values fall back one by one")
        check(getattr(cfg, "auto_play", False) is False, "the text 'true' never switches auto-play on")
        win = MainWindow(ConfigStore(Path(tmp)), autostart=False)
        win.game_stack.setCurrentIndex(1)      # the page with the board
        win.resize(400, 560)
        win.show()
        qt.processEvents()
        check(win.height() <= 625, f"fits a small laptop screen ({win.height()} px)")
        check(win.live_view.geometry().bottom() < win._panel.geometry().top(), "nothing overlaps there")
        win._set_status("Error: Stockfish not found", "error")
        win._on_finished()
        check("not found" in win.status_label.text(), "a start error stays on screen")
        win.close()

    class Screen:
        def __init__(self, x, w, h, scale):
            self.g, self.s = QRect(x, 0, w, h), scale

        def geometry(self):
            return self.g

        def devicePixelRatio(self):  # noqa: N802
            return self.s

    class App:
        screens = staticmethod(lambda: [Screen(0, 1536, 864, 1.25), Screen(1920, 1920, 1080, 1.0)])

    real, overlay_mod.QGuiApplication = overlay_mod.QGuiApplication, App
    try:
        check(overlay_mod.to_logical(QRect(250, 125, 1000, 900)) == QRect(200, 100, 800, 720), "arrows line up at 125% scaling")
        check(overlay_mod.to_logical(QRect(2000, 100, 800, 800)) == QRect(2000, 100, 800, 800), "and on a second monitor")
    finally:
        overlay_mod.QGuiApplication = real


def test_auto_play() -> None:
    if "auto_play" not in AppConfig.__dataclass_fields__:
        return
    print("== auto-play ==")
    fast = {"auto_play": True, "think_min": 0.05, "think_max": 0.1}
    s = Session(**fast)
    s.desk.covered = True
    try:
        wait_until(lambda: any("Another window covers" in t for t in s.bridge.status.snapshot()), 20, "covered board noticed")
        check(not s.app.drags, "never drags on a window covering the board")
        s.desk.covered = False
        wait_until(lambda: s.app.drags, 10, "plays once uncovered")
        s.app.resume_bot()
        wait_until(lambda: len(s.app.drags) >= 3, 20, "keeps playing")
        s.app.pause_bot()
        s.app.mutate(lambda b: b.reset())
        s.app.last_move = None
        s.app.drags.clear()
        wait_until(lambda: s.app.drags, 15, "plays the next game")
        check(not s.worker.is_paused(), "a new game after resigning does not pause auto-play")
    finally:
        s.__exit__()

    s = Session(["e4", "e5", "Nf3"], **fast)
    s.app.last_move = None          # no highlight: nobody can tell whose turn it is
    try:
        time.sleep(4)
        check(not s.app.drags, "never drags when it only guessed whose turn it is")
    finally:
        s.__exit__()

    s = Session(**fast)
    detect, state = s.worker._detect, {"stopped": False}

    def stop_during_check():
        rec = detect()
        if s.worker.think_until is not None and time.monotonic() >= s.worker.think_until:
            s.worker.stop()
            state["stopped"] = True
        return rec

    s.worker._detect = stop_during_check
    try:
        s.worker.join(20)
        check(state["stopped"] and not s.app.drags, "Stop during the last check really stops")
    finally:
        s.__exit__()


if __name__ == "__main__":
    test_tracking()
    test_rules()
    test_settings()
    test_auto_play()
    print("ALL REGRESSION TESTS PASSED")
