"""Board locator tests: find the 8x8 board in synthetic desktop screenshots."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess
import numpy as np

from bot.boardlocator import locate_board, locate_boards
from bot.vision import BoardVision
from synth import THEMES, make_desktop, render_board


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print("  ok:", message)


def near(rect, expected, tol: int = 8) -> bool:
    return all(abs(int(a) - int(b)) <= tol for a, b in zip(rect, expected))


def nearest(cands, expected) -> int:
    """Index of candidate closest to expected [x, y, size], or -1."""
    best_i, best_d = -1, 1e9
    for i, c in enumerate(cands):
        r = c.rect
        d = abs(r.x - expected[0]) + abs(r.y - expected[1]) + abs(r.w - expected[2])
        if d < best_d:
            best_i, best_d = i, d
    return best_i if best_d <= 30 else -1


def main() -> None:
    vision = BoardVision()

    print("== standard 1920x1080 desktop ==")
    pos = chess.Board()
    for san in ["e4", "e5", "Nf3"]:
        pos.push(pos.parse_san(san))
    desk, exp = make_desktop(1920, 1080, board=pos, board_xy=(240, 150), board_size=800,
                             piece_set="bases", theme="brown", last_move=pos.peek())
    t0 = time.perf_counter()
    cands = locate_boards(desk)
    dt = (time.perf_counter() - t0) * 1000
    check(len(cands) >= 1, f"candidates found ({len(cands)}) in {dt:.0f} ms")
    top = cands[0]
    check(near(top.rect.as_list(), exp, tol=6), f"top candidate near {exp}: {top.rect.as_list()}")
    check(top.contrast > 10, f"contrast healthy ({top.contrast:.1f})")
    rec = vision.recognise(desk[top.rect.y:top.rect.y + top.rect.h, top.rect.x:top.rect.x + top.rect.w])
    check(rec.plausible and rec.placement_fen == pos.board_fen(), "recognising the located crop gives the exact position")
    print(f"  locate: {dt:.0f} ms")
    check(dt < 1500, "locator fast enough for live window capture")

    print("== varied sizes, themes and orientations ==")
    start = chess.Board()
    cases = [
        ((640, 420), (60, 70), 256, "white", "classic", "green"),
        ((800, 540), (110, 60), 320, "black", "neo", "brown"),
        ((1024, 700), (90, 80), 480, "black", "bases", "blue"),
        ((1000, 760), (40, 90), 600, "white", "neo", "dark"),
        ((900, 680), (150, 50), 400, "white", "bases", "light"),
    ]
    for (w, h), (bx, by), size, ori, pset, theme in cases:
        b = chess.Board()
        for san in ["d4", "d5", "c4", "e6", "Nc3"]:
            b.push(b.parse_san(san))
        desk, exp = make_desktop(w, h, board=b, board_xy=(bx, by), board_size=size,
                                 orientation=ori, piece_set=pset, theme=theme, last_move=b.peek())
        loc = locate_board(desk)
        label = f"{size}px {ori} {pset}/{theme}"
        check(loc is not None and near(loc.rect.as_list(), exp, tol=8), f"{label}: {loc.rect.as_list() if loc else None} ~ {exp}")
        crop = desk[loc.rect.y:loc.rect.y + loc.rect.h, loc.rect.x:loc.rect.x + loc.rect.w]
        rec = vision.recognise(crop)
        check(rec.plausible and rec.placement_fen == b.board_fen(), f"{label}: position exact")
        check(rec.orientation == ori, f"{label}: orientation {rec.orientation}")

    print("== multiple boards on screen ==")
    big = chess.Board()
    for san in ["e4", "c5", "Nf3"]:
        big.push(big.parse_san(san))
    small = chess.Board("r1bqkbnr/pppp1ppp/2n5/4p3/2B1P3/5N2/PPPP1PPP/RNBQK2R w KQkq - 0 1")
    # Extra board tuple: (board, x, y, size, orientation, piece_set, theme)
    desk, exp = make_desktop(1500, 900, board=big, board_xy=(130, 200), board_size=560,
                             piece_set="bases", theme="brown",
                             extra_boards=[(small, 860, 110, 340, "black", "neo", "green")])
    cands = locate_boards(desk, max_candidates=6)
    check(len(cands) >= 2, f"at least two candidates for two boards ({len(cands)})")
    i_big = nearest(cands, exp[:3])
    i_small = nearest(cands, [860, 110, 340])
    check(i_big >= 0 and near(cands[i_big].rect.as_list(), exp, tol=8), f"big board found: {cands[i_big].rect.as_list() if i_big >= 0 else None}")
    check(i_small >= 0 and near(cands[i_small].rect.as_list(), [860, 110, 340], tol=8), f"small board found: {cands[i_small].rect.as_list() if i_small >= 0 else None}")
    top = cands[0]
    crop = desk[top.rect.y:top.rect.y + top.rect.h, top.rect.x:top.rect.x + top.rect.w]
    rec = vision.recognise(crop)
    check(rec.plausible and rec.placement_fen in (big.board_fen(), small.board_fen()), "top candidate is one of the two boards, placed exactly")

    print("== no board -> no candidates ==")
    empty = np.full((700, 900, 3), 40, np.uint8)
    rng = np.random.default_rng(3)
    for _ in range(120):
        x = int(rng.integers(0, 800)); y = int(rng.integers(0, 640))
        empty[y:y + 14, x:x + int(rng.integers(30, 120))] = rng.integers(50, 200, 3)
    empty[:50, :] = (60, 60, 60)
    check(locate_boards(empty) == [], "busy UI screenshot without board returns no candidates")
    check(locate_boards(np.zeros((100, 100, 3), np.uint8)) == [], "tiny image returns no candidates")

    print("== real screenshot (optional) ==")
    real = Path(os.environ.get("POCKET_GM_SCREENSHOT", "tests/fixtures/real_full.png"))
    if real.exists():
        import cv2

        img = cv2.imread(str(real))
        cands = locate_boards(img)
        check(cands and near(cands[0].rect.as_list(), (238, 153, 808, 808), tol=10), f"real chess.com screenshot located: {cands[0].rect.as_list() if cands else None}")
    else:
        print("  skipped (reference screenshot not present)")

    print("ALL LOCATOR TESTS PASSED")


if __name__ == "__main__":
    main()
