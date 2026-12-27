"""Learning the pieces from a new game, with no piece images available to the app."""
from __future__ import annotations

import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import chess
import numpy as np

from bot.config import AppConfig, BoardRect
from bot.boardlocator import locate_boards
from bot.learn import FILE_NAME, learn_piece_set, load_learned, save_learned
from bot.vision import BoardVision, TemplateLibrary
from bot.worker import FIRST_TIME, PlayWorker
from sim import FakeBridge, FakeDesktop, SimpleStore, SimulatedApp, check, wait_until
from synth import make_desktop, render_board


def fresh(path: Path) -> BoardVision:
    return BoardVision(TemplateLibrary.from_sets([]), learned_path=path)


def position(*moves: str) -> chess.Board:
    b = chess.Board()
    for m in moves:
        b.push_san(m)
    return b


def session(path: Path, piece_set: str, moves=(), colour="white"):
    app = SimulatedApp(BoardRect(0, 0, 400, 400), colour, piece_set=piece_set)
    app.pause_bot()
    for m in position(*moves).move_stack:
        app.play_move(m)
    bridge = FakeBridge()
    worker = PlayWorker(bridge, SimpleStore(AppConfig(depth=6, analysis_budget=0.3)),
                        source=FakeDesktop(app, BoardRect(150, 80, 400, 400)), vision=fresh(path))
    worker.start()
    return app, bridge, worker


def end(app, worker) -> None:
    worker.stop(); worker.join(10); app.close()


def main() -> None:
    print("== learning ==")
    mid = position("e4", "e5", "Nf3", "Nc6", "Bb5", "a6")
    for colour in ("white", "black"):
        ps = learn_piece_set(render_board(chess.Board(), 480, colour))
        check(ps is not None, f"learned with {colour} at the bottom")
        rec = BoardVision(TemplateLibrary.from_sets([ps])).recognise(render_board(mid, 640, colour))
        check(rec.plausible and rec.placement_fen == mid.board_fen(), "later position read at another size")
    check(learn_piece_set(render_board(mid, 480)) is None and learn_piece_set(render_board(position("e4"), 480)) is None,
          "only the starting position is accepted")

    print("== finding the exact board ==")
    rng = random.Random(4)
    for size in [rng.randrange(300, 900) for _ in range(12)] + [1300, 1800]:
        x, y = rng.randrange(20, 200), rng.randrange(70, 120)
        crops = []
        for b in (chess.Board(), mid):
            desk, _ = make_desktop(size + 420, size + 200, b, (x, y), size, piece_set="neo", theme="green")
            r = locate_boards(desk, max_candidates=1)[0].rect
            if max(abs(r.x - x), abs(r.y - y), abs(r.w - size)) > 1:
                raise AssertionError(f"{size}px board at ({x},{y}) located at {r.as_list()}")
            crops.append(desk[r.y:r.y + r.h, r.x:r.x + r.w])
        ps = learn_piece_set(crops[0])
        rec = BoardVision(TemplateLibrary.from_sets([ps])).recognise(crops[1]) if ps else None
        if rec is None or not rec.plausible or rec.placement_fen != mid.board_fen():
            raise AssertionError(f"{size}px board not learned and read")
    check(True, "14 board sizes up to 1800 px located to the pixel, learned and read")

    with tempfile.TemporaryDirectory() as tmp:
        two = Path(tmp) / "two.npz"
        sets = [learn_piece_set(render_board(chess.Board(), 480, piece_set=s)) for s in ("neo", "wood")]
        save_learned(two, sets)
        data = dict(np.load(two))
        data["white_gray_1"] = np.zeros(5)
        np.savez(two, **data)
        check(len(load_learned(two)) == 1, "one damaged set does not cost the others")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / FILE_NAME
        print("== live ==")
        app, bridge, worker = session(path, "neo", ("e4", "e5"))
        try:
            wait_until(lambda: FIRST_TIME in bridge.status.snapshot(), 15, "first-time message mid-game")
            check(worker.binding is None, "unknown pieces mid-game: asks for a new game")
            app.mutate(lambda b: b.reset())
            wait_until(lambda: bridge.overlay.last(), 15, "arrows after a new game")
            app.play_move(chess.Move.from_uci("e2e4"))
            wait_until(lambda: "(Black to move)" in (bridge.status.last() or ""), 15, "follows the game")
            check(path.exists(), "learned, followed the game and saved")
        finally:
            end(app, worker)
        app, bridge, worker = session(path, "neo", ("d4", "d5", "c4"))
        try:
            wait_until(lambda: bridge.overlay.last(), 15, "arrows after a restart mid-game")
            check(not any("Learned" in l for l in bridge.log.snapshot()), "remembered after a restart")
        finally:
            end(app, worker)
        other = render_board(mid, 480, piece_set="tournament")
        check(not fresh(path).recognise(other).plausible, "a different piece set is rejected, not misread")
        vision = fresh(path)
        vision.learn(render_board(chess.Board(), 480, piece_set="tournament"))
        again = fresh(path)
        check(all(again.recognise(render_board(mid, 480, piece_set=s)).placement_fen == mid.board_fen()
                  for s in ("neo", "tournament")), "both sets remembered")
        path.write_bytes(b"broken")
        check(not fresh(path).library.sets, "a damaged file just means learning again")
    print("ALL LEARNING TESTS PASSED")


if __name__ == "__main__":
    main()
