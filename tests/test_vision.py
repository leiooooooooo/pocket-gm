"""Vision tests: piece recognition on synthetic chess.com-style boards.

BoardVision.recognise() needs no calibration: piece templates for every bundled
chess.com piece set are built into ``bot/assets/pieces`` and the colour at the
bottom of the board is voted from the position itself.
"""
from __future__ import annotations

import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import chess
import cv2
import numpy as np

from bot.vision import (
    BoardVision,
    board_from_recognition,
    get_library,
    highlighted_cells,
    infer_turn_from_highlights,
    initial_board_from_recognition,
)
from synth import THEMES, render_board


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print("  ok:", message)


def parse_pgn(pgn: str) -> chess.Board:
    b = chess.Board()
    for san in re.findall(r"[A-Za-z][A-Za-z0-9+#=/-]*", pgn):
        if san in ("e4", "e5"):
            pass
        try:
            b.push(b.parse_san(san))
        except Exception:
            break
    return b


def main() -> None:
    vision = BoardVision()
    sets = vision.piece_sets
    check(len(sets) >= 10, f"bundled piece sets loaded ({len(sets)})")

    for orientation in ("white", "black"):
        print(f"== orientation {orientation} ==")
        start = chess.Board()
        shot = render_board(start, pixel_size=480, orientation=orientation)
        rec = vision.recognise(shot)
        check(rec.plausible, "starting position is plausible")
        check(rec.placement_fen == start.board_fen(), "starting position detected exactly")
        check(rec.orientation == orientation, f"orientation inferred from position ({rec.orientation})")
        check(rec.piece_set == "neo", f"piece set identified as neo ({rec.piece_set})")
        check(rec.piece_count == 32, "32 pieces recognised")
        check(rec.min_piece_score > 0.90, f"min confidence high ({rec.min_piece_score:.3f})")
        check(rec.mean_iou > 0.90, f"mean IoU high ({rec.mean_iou:.3f})")
        check(not rec.low_confidence, "no low-confidence squares at start")

        # Forcing the orientation gives the same answer.
        rec_forced = vision.recognise(shot, orientation=orientation)
        check(rec_forced.placement_fen == start.board_fen(), "forced orientation matches")

        def detect(board, forced=False, **kw):
            img = render_board(board, pixel_size=480, orientation=orientation, **kw)
            return vision.recognise(img, orientation=(orientation if forced else None))

        # Opening moves with last-move highlights.
        b = chess.Board()
        for san in ["e4", "e5", "Nf3", "Nc6", "Bb5", "a6", "Bxc6", "dxc6"]:
            m = b.parse_san(san)
            b.push(m)
            d = detect(b, last_move=m)
            check(d.placement_fen == b.board_fen(), f"detected after {san}")
            check(d.orientation == orientation, f"orientation stays {orientation} after {san}")
            check(d.min_piece_score > 0.8, f"confidence after {san}: {d.min_piece_score:.3f}")
            check(not d.low_confidence, f"no low-conf after {san}: {[chess.square_name(s) for s in d.low_confidence]}")

        # Check highlight + selected/hover highlight + legal-move dots.
        b = chess.Board()
        for san in ["e4", "f5", "Qh5"]:
            b.push(b.parse_san(san))
        d = detect(
            b,
            last_move=b.peek(),
            check_square=b.king(chess.BLACK),
            hover_or_selected=b.king(chess.BLACK),
            legal_dots=[chess.E8],
        )
        check(d.placement_fen == b.board_fen(), "detected with check + selected + dots highlights")
        check(d.plausible, "highlighted board plausible")

        # Several real middlegame positions.
        for pgn in [
            "e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O Be7 Re1 b5 Bb3 d6 c3 O-O",
            "e4 e5 Nf3 Nc6 d4 exd4 Nxd4 Nf6 Nxc6 bxc6 e5 Qe7 Qe2 Nd5 c4 Ba6",
            "d4 Nf6 c4 e6 Nc3 Bb4 e3 O-O Bd3 d5 Nf3 c5 O-O Nc6 a3 Bxc3 bxc3 dxc4 Bxc4 Qc7",
        ]:
            b = parse_pgn(pgn)
            check(b.ply() >= 12, f"pgn parsed ({b.ply()} plies)")
            d = detect(b, last_move=b.peek())
            check(d.placement_fen == b.board_fen(), f"detected middlegame after {b.ply()} plies")
            check(d.orientation == orientation, "middlegame orientation inferred")
            check(d.min_piece_score > 0.8, f"middlegame confidence {d.min_piece_score:.3f}")
            check(not d.low_confidence, f"middlegame no low-conf: {[chess.square_name(s) for s in d.low_confidence]}")

        # Promotion, en passant and bare kings: colour at the bottom cannot be
        # voted from the position, so the worker supplies the known orientation.
        b = chess.Board("8/P7/8/8/8/7k/8/7K w - - 0 1")
        m = chess.Move.from_uci("a7a8q")
        b.push(m)
        d = detect(b, forced=True, last_move=m)
        check(d.placement_fen == b.board_fen(), "detection after promotion")
        check(d.orientation == orientation, "forced orientation respected after promotion")

        # En passant.
        b = chess.Board("8/8/8/3pP3/8/8/7k/K7 w - d6 0 1")
        m = chess.Move.from_uci("e5d6")
        b.push(m)
        d = detect(b, forced=True, last_move=m)
        check(d.placement_fen == b.board_fen(), "detection after en passant")

        # Sparse endgame.
        b = chess.Board("7k/8/8/8/8/8/8/K7 w - - 0 1")
        d = detect(b, forced=True)
        check(d.placement_fen == b.board_fen(), "king-only endgame detected")
        check(d.orientation == orientation, "forced orientation respected for king-only endgame")

    print("== themes ==")
    for theme in THEMES:
        b = parse_pgn("e4 e5 Nf3 Nc6 Bc4 Bc5 d3 d6 c3 Nf6")
        rec = vision.recognise(render_board(b, pixel_size=440, theme=theme, last_move=b.peek()))
        check(rec.plausible and rec.placement_fen == b.board_fen(), f"theme {theme} recognised")
        check(rec.orientation == "white", f"theme {theme} orientation white")

    print("== real wood board ==")
    # Captured from chess.com: the grain on the empty e7 square used to be read as
    # a rook, which made 33 pieces and got the whole board rejected.
    wood = cv2.imread(str(ROOT / "tests" / "fixtures" / "wood_board.png"))
    if wood is None:
        print("  skipped (tests/fixtures/wood_board.png not present)")
    else:
        rec = vision.recognise(wood)
        check(rec.placement_fen == "rnb1kbnr/pppp1ppp/4p3/8/3PP2q/8/PPP2PPP/RNBQKBNR", "wood board read exactly")
        check(rec.plausible, "wood board accepted")

    print("== all bundled piece sets ==")
    start = chess.Board()
    bad_sets: list[str] = []
    for name in sets:
        shot = render_board(start, pixel_size=360, piece_set=name)
        rec = vision.recognise(shot, orientation="white")
        if not (rec.plausible and rec.placement_fen == start.board_fen()):
            bad_sets.append(f"{name}: plausible={rec.plausible} set={rec.piece_set} iou={rec.mean_iou:.2f}")
        elif rec.piece_set != name:
            # Some sets share glyphs; the placement is what matters.
            print(f"    note: set {name} best matched {rec.piece_set} (placement exact)")
    check(not bad_sets, f"all {len(sets)} piece sets recognise the start position ({bad_sets[:2]})")

    print("== implausible images are rejected ==")
    rng = np.random.default_rng(1)
    blank = np.full((400, 400, 3), 120, np.uint8)
    rb = vision.recognise(blank)
    check(not rb.plausible and rb.piece_count == 0, "blank board rejected")
    noise = rng.integers(0, 255, (400, 400, 3), dtype=np.uint8)
    rn = vision.recognise(noise)
    check(not rn.plausible, "random noise rejected")
    checker = np.zeros((400, 400, 3), np.uint8)
    checker[:] = (232, 235, 239)
    checker[::50] = 60
    checker[:, ::50] = 60
    checker[50::100] = 110
    checker[:, 50::100] = 110
    rc = vision.recognise(checker)
    check(not rc.plausible, f"checkerboard without kings rejected (pieces={rc.piece_count})")
    # One king only.
    lone = chess.Board(None)
    lone.set_piece_at(chess.E1, chess.Piece.from_symbol("K"))
    rl = vision.recognise(render_board(lone, pixel_size=400, orientation="white"))
    check(not rl.plausible, "single-king board rejected")

    print("== initial board from recognition ==")
    start_white = vision.recognise(render_board(start, pixel_size=420, orientation="white"))
    b0 = initial_board_from_recognition(start_white, "white")
    check(b0.fen() == chess.Board().fen(), "start position -> standard chess.Board() (full rights, White to move)")
    start_black = vision.recognise(render_board(start, pixel_size=420, orientation="black"))
    b1 = initial_board_from_recognition(start_black, "black")
    check(b1.fen() == chess.Board().fen(), "start position as Black still White to move, full rights")

    # Midgame: castling rights inferred from home-square kings/rooks, our turn.
    mid = parse_pgn("e4 e5 Nf3 Nc6 Bc4 Bc5 d3 d6 c3 Nf6")
    rec_mid = vision.recognise(render_board(mid, pixel_size=440, orientation="black"))
    gm = initial_board_from_recognition(rec_mid, "black")
    check(gm.board_fen() == mid.board_fen(), "midgame placement preserved")
    check(gm.turn == chess.BLACK, "midgame side to move = our colour")
    check(gm.has_kingside_castling_rights(chess.WHITE) and gm.has_queenside_castling_rights(chess.WHITE), "White castling rights inferred")
    check(gm.has_kingside_castling_rights(chess.BLACK) and gm.has_queenside_castling_rights(chess.BLACK), "Black castling rights inferred")

    # No rooks on home squares -> no castling rights.
    no_castle = chess.Board("4k3/8/8/8/8/8/8/4K3 w - - 0 1")
    rec_nc = vision.recognise(render_board(no_castle, pixel_size=400, orientation="white"), orientation="white")
    gnc = initial_board_from_recognition(rec_nc, "white")
    check(gnc.castling_rights == 0, "missing rooks -> no castling rights")
    check(gnc.turn == chess.WHITE, "our turn set explicitly")

    print("== last-move highlight side-to-move inference ==")
    after_e4 = parse_pgn("e4")
    last_e4 = after_e4.peek()

    def view_cell(square: int, orientation: str) -> tuple[int, int]:
        f, r = chess.square_file(square), chess.square_rank(square)
        return (7 - r, f) if orientation == "white" else (r, 7 - f)

    for orientation in ("white", "black"):
        expected_cells = sorted([view_cell(last_e4.from_square, orientation), view_cell(last_e4.to_square, orientation)])
        for theme in THEMES:
            shot = render_board(
                after_e4, pixel_size=440, orientation=orientation, theme=theme, last_move=last_e4
            )
            rec = vision.recognise(shot, orientation=orientation)
            cells = sorted(highlighted_cells(shot))
            check(cells == expected_cells, f"{orientation}/{theme}: highlighted cells = last move ({cells})")
            check(infer_turn_from_highlights(shot, rec) == chess.BLACK, f"{orientation}/{theme}: 1.e4 highlight -> Black to move")
            game, source = board_from_recognition(rec, orientation, shot)
            check(game.board_fen() == after_e4.board_fen() and game.turn == chess.BLACK, f"{orientation}/{theme}: resynced board Black to move")
            check(source == "last-move highlight", f"{orientation}/{theme}: highlight turn source recorded")

    # Without a highlight the fallback side (bottom colour) is used.
    plain = render_board(after_e4, pixel_size=440, orientation="white", theme="green")
    rec_plain = vision.recognise(plain, orientation="white")
    check(highlighted_cells(plain) == [], "no highlight -> no flagged cells")
    check(infer_turn_from_highlights(plain, rec_plain) is None, "no highlight -> no inference")
    g_plain, source_plain = board_from_recognition(rec_plain, "white", plain)
    check(g_plain.turn == chess.WHITE and source_plain == "", "no highlight -> fallback side to move")
    g_std, source_std = board_from_recognition(rec_plain, "white", plain)
    check(g_std.board_fen() == after_e4.board_fen(), "fallback keeps placement")

    # Castling highlights four squares (king + rook), like chess.com: readable.
    castle = parse_pgn("e4 e5 Nf3 Nc6 Bc4 Bc5 O-O")
    last_castle = castle.peek()
    shot_castle = render_board(castle, pixel_size=440, orientation="white", theme="green", last_move=last_castle)
    rec_castle = vision.recognise(shot_castle, orientation="white")
    check(sorted(highlighted_cells(shot_castle)) == sorted(
        [view_cell(s, "white") for s in (chess.E1, chess.G1, chess.H1, chess.F1)]
    ), "castling highlights the king and rook squares")
    check(infer_turn_from_highlights(shot_castle, rec_castle) == chess.BLACK, "castling highlight -> Black to move")
    shot_castle_b = render_board(castle, pixel_size=440, orientation="black", theme="brown", last_move=last_castle)
    rec_castle_b = vision.recognise(shot_castle_b, orientation="black")
    check(sorted(highlighted_cells(shot_castle_b)) == sorted(
        [view_cell(s, "black") for s in (chess.E1, chess.G1, chess.H1, chess.F1)]
    ), "castling highlights read when the board is flipped")
    check(infer_turn_from_highlights(shot_castle_b, rec_castle_b) == chess.BLACK, "flipped castling highlight -> Black to move")

    # Standard start position is always White to move, with or without highlight.
    start_hl = render_board(chess.Board(), pixel_size=420, orientation="black")
    rec_start_hl = vision.recognise(start_hl, orientation="black")
    g_start_hl, source_start = board_from_recognition(rec_start_hl, "black", start_hl)
    check(g_start_hl.turn == chess.WHITE and source_start == "standard start", "standard start -> White to move")

    print("== speed ==")
    shot = render_board(chess.Board(), pixel_size=480)
    t0 = time.perf_counter()
    for _ in range(20):
        vision.recognise(shot)
    dt = (time.perf_counter() - t0) / 20 * 1000
    print(f"  recognise avg: {dt:.1f} ms (for {len(sets)} piece sets)")
    check(dt < 400, "recognition is fast enough for live polling")

    print("ALL VISION TESTS PASSED")


if __name__ == "__main__":
    main()
