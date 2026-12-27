"""Move-quality classifier and quality-overlay tests (no engine needed)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import chess

from bot.config import AppConfig
from bot.engine import Analysis, EngineLine
from bot.quality import (
    ALL_QUALITIES,
    POSITIVE_QUALITIES,
    QUALITY_COLORS,
    classify_move_quality,
    is_sacrifice,
    material,
    quality_text_color,
    score_to_pawns,
    see_capture,
)
from bot.worker import build_overlay_state


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print("  ok:", msg)


def line(uci: str, cp: int | None = None, mate: int | None = None) -> EngineLine:
    return EngineLine(moves=[chess.Move.from_uci(uci)], score_cp=cp, mate=mate, depth=12)


def main() -> None:
    print("== score conversion ==")
    check(score_to_pawns(150, None) == 1.5, "cp 150 = 1.5 pawns")
    check(score_to_pawns(-80, None) == -0.8, "cp -80 = -0.8 pawns")
    check(score_to_pawns(5000, None) == 10.0, "cp clamped at +10")
    check(score_to_pawns(-5000, None) == -10.0, "cp clamped at -10")
    check(score_to_pawns(None, 1) > score_to_pawns(None, 5) > 10, "mate 1 scores above mate 5, both above 10")
    check(score_to_pawns(None, -1) < score_to_pawns(None, -5) < -10, "negative mates below -10, faster worse")
    check(score_to_pawns(None, 1) > score_to_pawns(9999, None), "mate outranks any cp score")
    check(score_to_pawns(None, None) == 0.0, "no score = 0")

    print("== palette ==")
    check(POSITIVE_QUALITIES == ("Brilliant", "Great", "Best", "Excellent", "Good"), "positive quality order")
    check(set(ALL_QUALITIES) == set(QUALITY_COLORS), "every quality has a colour")
    check(len(QUALITY_COLORS) == 8, "8 quality labels")
    check(quality_text_color("#81b64c") == "#06121f", "dark text on light Best green")
    check(quality_text_color("#5c8bb0") == "#f8fafc", "light text on Great blue")
    check(quality_text_color("#fa412d") == "#f8fafc", "light text on Blunder red")
    check(quality_text_color("not-a-colour") == "#f8fafc", "invalid colour falls back safely")

    print("== SEE and sacrifices ==")
    b = chess.Board("4k3/8/8/3p4/4P3/8/8/4K3 w - - 0 1")
    mv = chess.Move.from_uci("e4d5")
    check(see_capture(b, mv) == 1.0, "free pawn capture SEE = +1")
    b4 = chess.Board("4k3/8/2p5/3p4/4P3/8/8/4K3 w - - 0 1")
    check(see_capture(b4, mv) == 0.0, "capturing on a defended square SEE = 0 for equal pawns")
    check(not is_sacrifice(b4, mv), "pawn-for-pawn trade is not a sacrifice")

    # Greek gift: Bxh7+ sacrifices the bishop (Kxh7 wins it, no recapture).
    greek = chess.Board("r1bq1rk1/pppn1ppp/2n1p3/3pP3/3P4/2NB1N2/PPP2PPP/R1BQK2R w KQ - 0 8")
    bxh7 = chess.Move.from_uci("d3h7")
    check(bxh7 in greek.legal_moves, "Greek gift Bxh7+ is legal")
    check(is_sacrifice(greek, bxh7), "Bxh7+ flagged as material sacrifice")
    quiet = chess.Move.from_uci("e1g1")
    # O-O may be illegal due to pieces? f1 empty, g1 empty in this position -> legal.
    check(not is_sacrifice(greek, quiet), "castling is not a sacrifice")
    check(material(chess.Board(), chess.WHITE) == 0.0, "start material balanced")

    print("== classifier thresholds ==")
    board = chess.Board()
    lines = [
        line("e2e4", cp=30),     # best -> Best
        line("d2d4", cp=28),     # loss .02 -> Best
        line("g1f3", cp=10),     # loss .20 -> Excellent
        line("c2c4", cp=0),      # loss .30 -> Good
        line("b1c3", cp=-20),    # loss .50 -> Good
        line("a2a3", cp=-50),    # loss .80 -> Inaccuracy
        line("h2h3", cp=-100),   # loss 1.30 -> Mistake
        line("h2h4", cp=-180),   # loss 2.10 -> Blunder
    ]
    qs = classify_move_quality(board, lines)
    got = [q.label for q in qs]
    check(got == ["Best", "Best", "Excellent", "Good", "Good", "Inaccuracy", "Mistake", "Blunder"], f"thresholds: {got}")
    for q, ln in zip(qs, lines):
        check(q.color == QUALITY_COLORS[q.label], f"{q.label} colour matches palette")
    check(qs[2].loss == 0.2, f"Excellent loss recorded ({qs[2].loss})")
    check([q.sacrifice for q in qs] == [False] * 8, "no ordinary opening moves flagged as sacrifices")
    check(classify_move_quality(board, []) == [], "empty lines -> empty qualities")

    # Great: clear gap to the second best line.
    qs_gap = classify_move_quality(board, [line("e2e4", cp=120), line("d2d4", cp=0)])
    check([q.label for q in qs_gap] == ["Great", "Mistake"], f"gap >= 1.0 -> Great ({[q.label for q in qs_gap]})")
    # Gap 0.6 -> still Best.
    qs_small = classify_move_quality(board, [line("e2e4", cp=60), line("d2d4", cp=0)])
    check(qs_small[0].label == "Best", "gap 0.6 stays Best")

    # Brilliant: sound sacrifice.
    qs_br = classify_move_quality(greek, [line("d3h7", cp=50), line("d2d4", cp=30)])
    check(qs_br[0].label == "Brilliant" and qs_br[0].sacrifice, "sound sacrifice -> Brilliant")
    check(qs_br[0].color == "#26c2a3", "Brilliant colour")
    # Sacrifice while losing badly is not Brilliant.
    qs_bad = classify_move_quality(greek, [line("d3h7", cp=-150), line("d2d4", cp=30)])
    check(qs_bad[0].label != "Brilliant" and qs_bad[0].sacrifice, "losing sacrifice is not Brilliant")
    # Sacrifice with a tiny gap is still Brilliant (not Great).
    qs_br2 = classify_move_quality(greek, [line("d3h7", cp=50), line("d2d4", cp=49)])
    check(qs_br2[0].label == "Brilliant", "sacrifice takes precedence over Great")
    # Clear gap, no sacrifice -> Great.
    qs_gr = classify_move_quality(greek, [line("e1g1", cp=90), line("d2d4", cp=-20)])
    check(qs_gr[0].label == "Great", f"quiet only-move -> Great ({qs_gr[0].label})")

    # Unique mate -> Great; two mate-in-1s -> Best.
    mate_board = chess.Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
    qs_mate = classify_move_quality(mate_board, [line("a1a8", mate=1), line("a1a7", cp=300)])
    check(qs_mate[0].label == "Great", f"unique mate in 1 -> Great ({qs_mate[0].label})")
    qs_mate2 = classify_move_quality(mate_board, [line("a1a8", mate=1), line("a1a7", mate=1)])
    check(qs_mate2[0].label == "Best", f"two mate-in-1s -> Best ({qs_mate2[0].label})")

    print("== build_overlay_state ==")
    cfg = AppConfig(show_top_n=5, show_pv_plies=3, show_eval_chip=True, arrow_opacity=0.85)
    a = Analysis(
        lines=[
            EngineLine(moves=[chess.Move.from_uci(m) for m in pv], score_cp=cp, depth=14)
            for m, cp, pv in [
                ("e2e4", 40, ["e2e4", "e7e5", "g1f3", "b8c6"]),
                ("d2d4", 36, ["d2d4", "d7d5"]),
                ("g1f3", 10, ["g1f3", "d7d5"]),
                ("c2c4", -40, ["c2c4", "e7e5"]),
                ("b1c3", -200, ["b1c3", "d7d5"]),
            ]
        ],
        depth=14, multipv=5,
    )
    st = build_overlay_state(board, a, cfg, "white", 7)
    check(st["rev"] == 7 and st["color"] == "white", "state carries rev/color")
    check(st["eval"] == "+0.40", f"eval chip text: {st['eval']}")
    check(st["pv"].startswith("1. e4 e5 2. Nf3 Nc6"), f"PV SAN: {st['pv']}")
    check(st["chip"] is True and st["opacity"] == 0.85, "chip/opacity passed through")
    cands = [x for x in st["arrows"] if x["group"] == 0]
    pv_arrows = [x for x in st["arrows"] if x["group"] > 0]
    check([c["quality"] for c in cands] == ["Best", "Best", "Good"], f"only positive qualities shown: {[c['quality'] for c in cands]}")
    check([c["label"] for c in cands] == ["Best", "Best", "Good"], "labels are the quality names")
    check(all(c["quality"] in POSITIVE_QUALITIES for c in cands), "all candidates positive")
    check(all(c["color"] == QUALITY_COLORS[c["quality"]] for c in cands), "candidate colours match quality palette")
    check(cands[0]["kind"] == "best" and cands[0]["width"] == 1.0, "first candidate is the best arrow")
    check(cands[1]["kind"] == "alt" and cands[1]["width"] < 1.0, "other candidates are thinner alternates")
    check(cands[0]["from"] == chess.E2 and cands[0]["to"] == chess.E4, "best arrow maps e2->e4")
    check(cands[0]["san"] == "e4", "best candidate carries SAN")
    check(len(pv_arrows) == 3 and all(p["dashed"] for p in pv_arrows), "3 dashed PV continuation arrows")
    check([p["color"] for p in pv_arrows] == ["#f43f5e", "#38bdf8", "#f43f5e"], "PV colours: reply red, plan blue")
    check([p["group"] for p in pv_arrows] == [1, 2, 3], "PV groups increase")
    check(st["best_quality"] == "Best", "best quality recorded")

    cfg1 = AppConfig(show_top_n=1, show_pv_plies=0, show_eval_chip=False)
    st1 = build_overlay_state(board, a, cfg1, "white")
    check(len(st1["arrows"]) == 1 and st1["arrows"][0]["group"] == 0, "show_top_n=1 / pv=0 -> only best arrow")
    check(st1["chip"] is False, "chip off when configured off")

    # Black-to-move mate state (from engine test): arrow maps b8->b1.
    board_black = chess.Board("1r5k/8/8/8/8/8/r7/7K b - - 0 1")
    ab = Analysis(
        lines=[
            EngineLine(moves=[chess.Move.from_uci("b8b1")], mate=1, depth=10),
            EngineLine(moves=[chess.Move.from_uci("a2a1")], mate=2, depth=10),
        ],
        depth=10, multipv=2,
    )
    stb = build_overlay_state(board_black, ab, cfg, "black")
    check(stb["eval"] == "M1", "mate chip M1")
    check(stb["arrows"][0]["from"] == chess.B8 and stb["arrows"][0]["to"] == chess.B1, "best arrow maps Rb1")
    check(stb["arrows"][0]["quality"] == "Great", f"unique mate labelled Great ({stb['arrows'][0]['quality']})")

    print("ALL QUALITY TESTS PASSED")


if __name__ == "__main__":
    main()
