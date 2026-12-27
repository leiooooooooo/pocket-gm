"""Worker integration tests: auto-located board -> capture -> track -> analyse -> play.

Uses ``FakeDesktop``/``SimulatedApp`` from ``tests/sim.py`` (no real mouse or real
screen reads) plus the real Stockfish binary for analysis.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess

from bot.capture import WindowInfo
from bot.config import AppConfig, BoardRect
from bot.quality import POSITIVE_QUALITIES, QUALITY_COLORS
from bot.worker import PlayWorker, find_move_for_placement
from sim import (
    ENGINE,
    FakeBridge,
    FakeDesktop,
    SimpleStore,
    SimulatedApp,
    check,
    compose_desktop,
    wait_until,
)

WINDOW_LOCAL = BoardRect(150, 80, 400, 400)
WINDOW_FRAME = BoardRect(-20, -10, 690, 570)


def fast_cfg(**kw) -> AppConfig:
    base = dict(
        depth=6,
        analysis_budget=0.3,
        show_top_n=3,
        show_pv_plies=2,
    )
    base.update(kw)
    return AppConfig(**base)


def near(rect, expected, tol: int = 10) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(rect, expected))


def finish(worker: PlayWorker, app: SimulatedApp, bridge: FakeBridge, timeout: float = 15.0) -> None:
    """Freeze the simulated bot, sync the tracked board, stop the worker."""
    app.pause_bot()
    wait_until(
        lambda: worker.game.board_fen() == app.fen() or not worker.is_alive(),
        timeout,
        "worker synced with simulated app",
    )
    worker.stop()
    worker.join(timeout=10.0)
    check(not worker.is_alive(), "worker stopped cleanly")


def stop_worker(worker: PlayWorker) -> None:
    worker.stop()
    if worker.is_alive():
        worker.join(timeout=10.0)


def main() -> None:
    print("== helpers ==")
    b = chess.Board()
    mv = chess.Move.from_uci("e2e4")
    nb = b.copy(stack=False)
    nb.push(mv)
    check(find_move_for_placement(b, nb.board_fen()) == mv, "find_move_for_placement finds e4")
    check(find_move_for_placement(b, "8/8/8/8/8/8/8/8 w - - 0 1") is None, "empty board matches no legal move")

    # --- 6. decoy windows are skipped, real window is found -----------
    print("== decoy windows skipped ==")
    cfg_f = fast_cfg(show_top_n=1, show_pv_plies=0)
    store_f = SimpleStore(cfg_f)
    app_f = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_delay=0.2)
    decoys = [
        WindowInfo(hwnd=111, rect=BoardRect(0, 0, 500, 400), title="Chess.com - Not the game", pid=11, class_name="Chrome_WidgetWin_1"),
        WindowInfo(hwnd=222, rect=BoardRect(0, 0, 300, 300), title="Some Other App", pid=12, class_name="Notepad"),
    ]
    desk_f = FakeDesktop(
        app_f,
        WINDOW_LOCAL,
        frame_rect=WINDOW_FRAME,
        decoys=decoys,
        decoy_images={111: compose_desktop((500, 400)), 222: compose_desktop((300, 300))},
    )
    bridge_f = FakeBridge()
    worker_f = PlayWorker(bridge_f, store_f, source=desk_f)
    worker_f.start()
    try:
        wait_until(lambda: worker_f.binding is not None and any(o and o.get("arrows") for o in bridge_f.overlay.snapshot()), 12.0, "board found through decoy windows")
        check(worker_f.binding is not None and worker_f.binding.hwnd == desk_f.hwnd, "the chess-titled window with a real board was chosen")
        check(worker_f.binding is not None and worker_f.binding.kind == "window", "bound in window mode")
        check(desk_f.capture_calls >= 2, f"decoy probe attempted before the real window ({desk_f.capture_calls} captures)")
        check(any("via window" in (l or "") and "Chess.com" in (l or "") or "Play Chess" in (l or "") for l in bridge_f.log.snapshot()), "log reports chosen window")
    finally:
        stop_worker(worker_f)
        app_f.close()

    # --- 7. screen-capture fallback when no window is usable -----------
    print("== screen fallback ==")
    cfg_g = fast_cfg(show_top_n=2, show_pv_plies=1)
    store_g = SimpleStore(cfg_g)
    app_g = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_seed=21, bot_delay=0.15)
    desk_g = FakeDesktop(app_g, WINDOW_LOCAL, frame_rect=BoardRect(100, 50, 690, 570), mode="screen")
    bridge_g = FakeBridge()
    worker_g = PlayWorker(bridge_g, store_g, source=desk_g)
    worker_g.start()
    try:
        wait_until(lambda: worker_g.binding is not None, 25.0, "board located")
        app_g.play_move(chess.Move.from_uci("e2e4"))   # the human plays; the bot replies
        wait_until(lambda: worker_g.game.ply() >= 2 or not worker_g.is_alive(), 25.0, "follows a game via screen fallback")
        wait_until(lambda: any(bridge_g.overlay.snapshot()), 25.0, "arrows drawn in screen mode")
        finish(worker_g, app_g, bridge_g)
        with app_g.lock:
            app_board_g = app_g.board.copy(stack=False)
        check(worker_g.binding is not None and worker_g.binding.kind == "screen" and worker_g.binding.hwnd is None, "bound via screen capture")
        check(worker_g.binding is not None and near(worker_g.binding.screen.as_list(), (250, 130, 400, 400), 8), f"screen rect includes virtual origin ({worker_g.binding.screen.as_list() if worker_g.binding else None})")
        check(any("via screen capture" in (l or "") for l in bridge_g.log.snapshot()), "log notes screen fallback")
        check(worker_g.game.board_fen() == app_board_g.board_fen(), "screen-mode game tracked")
        overlays_g = [o for o in bridge_g.overlay.snapshot() if o]
        check(overlays_g and all(near(o["board"], worker_g.binding.screen.as_list(), 1) for o in overlays_g), "overlay sits on the screen-located board")
        check(not bridge_g.paused.snapshot(), "no pauses in screen mode")
    finally:
        stop_worker(worker_g)
        app_g.close()

    # --- 8a. overlay + tracking follow a moved window ------------------
    print("== window moved -> overlay follows ==")
    cfg_h = fast_cfg(show_top_n=1, show_pv_plies=0)
    store_h = SimpleStore(cfg_h)
    app_h = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_delay=0.2)
    desk_h = FakeDesktop(app_h, WINDOW_LOCAL, frame_rect=BoardRect(0, 0, 690, 570))
    bridge_h = FakeBridge()
    worker_h = PlayWorker(bridge_h, store_h, source=desk_h)
    worker_h.start()
    try:
        wait_until(lambda: bool(worker_h.binding) and any(o and o.get("arrows") for o in bridge_h.overlay.snapshot()), 12.0, "bound + overlay")
        first_board = [o for o in bridge_h.overlay.snapshot() if o][-1]["board"]
        check(near(first_board, (150, 80, 400, 400), 8), f"initial overlay board near (150,80,400,400): {first_board}")
        desk_h.move_window(160, 90)
        wait_until(
            lambda: bool(bridge_h.overlay.snapshot()) and bool(bridge_h.overlay.snapshot()[-1])
            and near(bridge_h.overlay.snapshot()[-1]["board"], (first_board[0] + 160, first_board[1] + 90, first_board[2], first_board[3]), 2),
            6.0,
            "overlay follows moved window",
        )
        check(worker_h.binding is not None and worker_h.binding.kind == "window", "still bound to the window")
        check(near(worker_h.binding.screen.as_list(), (310, 170, 400, 400), 8), f"binding screen rect moved ({worker_h.binding.screen.as_list()})")
        # Window disappears -> binding dropped, overlay cleared, screen fallback locates it.
        desk_h.windows_open = False
        desk_h.mode = "screen"
        wait_until(lambda: not bridge_h.overlay.snapshot()[-1] or bool(worker_h.binding) is False, 5.0, "overlay cleared after window closed")
        wait_until(lambda: bool(worker_h.binding) and worker_h.binding.kind == "screen", 8.0, "relocated via screen fallback")
        wait_until(lambda: sum(1 for l in bridge_h.log.snapshot() if l and l.startswith("Board found:")) >= 2, 4.0, "second board logged")
        logs_h = bridge_h.log.snapshot()
        check(any("Capture window closed or minimized" in (l or "") for l in logs_h), "window loss logged")
        check(sum(1 for l in logs_h if l and l.startswith("Board found:")) >= 2, "board found a second time")
        check(any("via screen capture" in (l or "") for l in logs_h), "relocated through screen capture")
        wait_until(lambda: bool(bridge_h.overlay.snapshot()[-1]) and near(bridge_h.overlay.snapshot()[-1]["board"], (310, 170, 400, 400), 8), 5.0, "overlay re-appears on relocated board")
        check(worker_h.our_color_name == "white" and worker_h.game.board_fen() == chess.Board().board_fen(), "game state preserved through relocation")
    finally:
        stop_worker(worker_h)
        app_h.close()

    # --- 8b. window resize -> board re-located ------------------------
    print("== window resized -> board relocated ==")
    store_i = SimpleStore(fast_cfg(show_top_n=1, show_pv_plies=0))
    app_i = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_delay=0.2)
    desk_i = FakeDesktop(app_i, WINDOW_LOCAL, frame_rect=WINDOW_FRAME)
    bridge_i = FakeBridge()
    worker_i = PlayWorker(bridge_i, store_i, source=desk_i)
    worker_i.start()
    try:
        wait_until(lambda: bool(worker_i.binding) and any(o and o.get("arrows") for o in bridge_i.overlay.snapshot()), 12.0, "bound before resize")
        desk_i.resize_window(BoardRect(150, 80, 360, 360))
        wait_until(
            lambda: bool(worker_i.binding) and worker_i.binding.win_size == (650, 530) and abs(worker_i.binding.screen.w - 360) <= 8,
            8.0,
            "re-located after window resize",
        )
        check(any("resized" in (l or "") for l in bridge_i.log.snapshot()), "resize logged")
        wait_until(lambda: sum(1 for l in bridge_i.log.snapshot() if l and l.startswith("Board found:")) >= 2, 4.0, "board found logged after resize")
        check(sum(1 for l in bridge_i.log.snapshot() if l and l.startswith("Board found:")) >= 2, "board found again after resize")
        wait_until(lambda: bool(bridge_i.overlay.snapshot()[-1]) and near(bridge_i.overlay.snapshot()[-1]["board"], (130, 70, 360, 360), 8), 5.0, "overlay adopts resized board")
        check(worker_i.our_color_name == "white", "orientation kept after resize")
    finally:
        stop_worker(worker_i)
        app_i.close()

    # --- 9. live analyzer re-syncs on any new stable position --------
    print("== live analyzer re-syncs on a new position ==")
    cfg_j = fast_cfg(show_top_n=1, show_pv_plies=0)
    store_j = SimpleStore(cfg_j)
    app_j = SimulatedApp(BoardRect(0, 0, 400, 400), "white", bot_delay=0.2)
    app_j.pause_bot()  # static boards: only the test changes the position
    desk_j = FakeDesktop(app_j, WINDOW_LOCAL, frame_rect=WINDOW_FRAME)
    bridge_j = FakeBridge()

    worker_j = PlayWorker(bridge_j, store_j, source=desk_j)
    worker_j.start()
    try:
        wait_until(lambda: bool(worker_j.binding) and any(o and o.get("arrows") for o in bridge_j.overlay.snapshot()), 12.0, "bound + analysing")
        # The pawn on e2 vanishes without a legal move: a position the tracked game cannot reach.
        app_j.mutate(lambda board: board.remove_piece_at(chess.E2))
        wait_until(lambda: worker_j.game.board_fen() == app_j.fen() or not worker_j.is_alive(), 12.0, "analyzer re-syncs to changed board")
        check(worker_j.is_alive() and not worker_j.is_paused(), "analyzer keeps running (no safety pause)")
        check(not bridge_j.paused.snapshot(), "no paused signal emitted in analyzer mode")
        check(worker_j.game.ply() == 0 and worker_j.game.piece_at(chess.E2) is None, "re-synced board is the new position")
        logs_j = bridge_j.log.snapshot()
        check(any((l or "").startswith("Board re-synced:") for l in logs_j), f"re-sync logged: {[l for l in logs_j if l and 're-synced' in l][:2]}")
        wait_until(
            lambda: any(o == {} for o in bridge_j.overlay.snapshot()) and bool(bridge_j.overlay.snapshot()[-1]),
            12.0,
            "overlay refreshed after re-sync",
        )
        last_ov = bridge_j.overlay.snapshot()[-1]
        check(bool(last_ov.get("arrows")), "arrows drawn for the re-synced position")
        check(
            all(chess.Move(a["from"], a["to"]) in worker_j.game.legal_moves for a in last_ov["arrows"] if a.get("group") == 0),
            "candidate arrows are legal in the re-synced game",
        )

        # Jump three plies ahead (new game / mid-game start): the stable board is
        # adopted and the side to move is read from chess.com's last-move highlight.
        def jump_to_nf3(board):
            board.reset()
            for uci in ("e2e4", "e7e5", "g1f3"):
                board.push(chess.Move.from_uci(uci))

        with app_j.lock:
            jump_to_nf3(app_j.board)
            app_j.last_move = chess.Move.from_uci("g1f3")
        wait_until(
            lambda: (worker_j.game.board_fen() == app_j.fen() and worker_j.game.turn == chess.BLACK) or not worker_j.is_alive(),
            12.0,
            "re-sync with highlight turn inference",
        )
        check(
            worker_j.game.turn == chess.BLACK and worker_j.game.piece_at(chess.F3) == chess.Piece.from_symbol("N"),
            "highlight inference: Black to move after 2.Nf3",
        )
        wait_until(
            lambda: any("Board re-synced: Black to move (last-move highlight)" in (l or "") for l in bridge_j.log.snapshot()),
            4.0,
            "re-sync log notes highlight turn",
        )
        wait_until(
            lambda: any(s.startswith("Analysis ready (Black to move)") for s in bridge_j.status.snapshot()),
            10.0,
            "analyses the side to move (Black) after re-sync",
        )
        ov_black = [o for o in bridge_j.overlay.snapshot() if o]
        check(
            ov_black and all(a["quality"] in POSITIVE_QUALITIES for a in ov_black[-1]["arrows"] if a.get("group") == 0),
            "side-to-move analysis still shows only positive qualities",
        )
    finally:
        stop_worker(worker_j)
        app_j.close()

    print("ALL WORKER TESTS PASSED")


if __name__ == "__main__":
    main()
