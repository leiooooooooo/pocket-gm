"""Engine wrapper + analysis pipeline tests (real Stockfish, MultiPV up to 5)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import chess

from bot.config import AppConfig
from bot.engine import StockfishEngine, analysis_summary, format_score, pv_to_san
from bot.quality import POSITIVE_QUALITIES, QUALITY_COLORS
from bot.worker import build_overlay_state, describe_analysis

ENGINE = ROOT / "bin" / "stockfish.exe"


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print("  ok:", msg)


def main() -> None:
    eng = StockfishEngine(ENGINE)
    try:
        # --- 1. MultiPV lines + formatting ----------------------------
        print("== multipv analysis ==")
        cfg = AppConfig(depth=12, analysis_budget=0.8, show_top_n=3, show_pv_plies=4)
        a = eng.analyse(chess.Board(), cfg, chess.WHITE)
        check(len(a.lines) == 3, "multipv=3 returns 3 lines")
        check(a.depth >= 10, f"reached depth {a.depth}")
        check(abs(a.lines[0].score_cp or 0) < 100, f"start eval reasonable: {format_score(a.lines[0])}")
        check(all(l.moves for l in a.lines), "all lines have PV moves")
        check(pv_to_san(chess.Board(), a.lines[0].moves).startswith("1. "), "PV SAN has move numbers")
        print("   ", analysis_summary(chess.Board(), a))
        summary = describe_analysis(chess.Board(), a)
        check(summary.startswith("depth ") and any(q in summary for q in POSITIVE_QUALITIES), f"quality summary: {summary[:90]}")

        cfg5 = AppConfig(depth=10, analysis_budget=0.6, show_top_n=5)
        a5 = eng.analyse(chess.Board(), cfg5, chess.WHITE)
        check(len(a5.lines) == 5, "show_top_n=5 returns 5 lines for all quality tiers")
        st5 = build_overlay_state(chess.Board(), a5, cfg5, "white", rev=3)
        cands5 = [x for x in st5["arrows"] if x["group"] == 0]
        check(cands5 and all(c["quality"] in POSITIVE_QUALITIES for c in cands5), f"all suggested candidates positive: {[c['quality'] for c in cands5]}")
        check(all(c["color"] == QUALITY_COLORS[c["quality"]] for c in cands5), "candidate arrow colours from quality palette")
        check(cands5[0]["kind"] == "best" and cands5[0]["quality"] == st5["best_quality"], "best arrow matches best_quality")

        cfg9 = AppConfig(depth=6, analysis_budget=0.3, show_top_n=9)
        a9 = eng.analyse(chess.Board(), cfg9, chess.WHITE)
        check(len(a9.lines) == 5, "engine clamps multipv to 5 even if show_top_n is larger")

        # --- 2. mate scores + POV --------------------------------------
        print("== mate scores ==")
        # Mate in 1 for White: Ra8#.
        board_mate = chess.Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
        cfg_m = AppConfig(depth=12, analysis_budget=0.8, show_top_n=3, show_pv_plies=2)
        am = eng.analyse(board_mate, cfg_m, chess.WHITE)
        check(am.lines[0].moves[0] == chess.Move.from_uci("a1a8"), "finds mate in 1 (Ra8#)")
        check(am.lines[0].mate == 1, f"mate score from White POV is +1 (got {am.lines[0].mate})")
        check(format_score(am.lines[0]) == "M1", "mate formatted M1")
        stm = build_overlay_state(board_mate, am, cfg_m, "white", 2)
        check(stm["eval"] == "M1" and stm["arrows"][0]["from"] == chess.A1 and stm["arrows"][0]["to"] == chess.A8, "overlay arrow maps Ra8 + M1 chip")
        check(stm["arrows"][0]["quality"] in ("Great", "Best"), f"mate-in-1 labelled {stm['arrows'][0]['quality']}")

        # Black POV of the same move: white mates, so black's score is -M1.
        eng._apply_options(cfg)
        info = eng.engine.analyse(board_mate, chess.engine.Limit(depth=4))["score"].pov(chess.BLACK)
        check(info.is_mate() and info.mate() == -1, "POV flip works for Black (mate=-1)")

        # --- 3. Black to move; Rb1# mates ------------------------------
        print("== Black mate in 1 ==")
        board_black = chess.Board("1r5k/8/8/8/8/8/r7/7K b - - 0 1")
        ab = eng.analyse(board_black, cfg, chess.BLACK)
        check(ab.lines[0].mate == 1, f"Black POV mate is +1 (got {ab.lines[0].mate})")
        check(ab.lines[0].moves[0].uci() == "b8b1", "finds Rb1# for Black")
        st = build_overlay_state(board_black, ab, cfg, "black", 7)
        check(st["eval"] == "M1" and st["rev"] == 7 and st["color"] == "black", "overlay chip M1, rev and colour carried")
        check(st["arrows"][0]["from"] == chess.B8 and st["arrows"][0]["to"] == chess.B1, "best arrow maps Rb1")
        check(st["arrows"][0]["quality"] in ("Great", "Best"), f"Rb1# labelled {st['arrows'][0]['quality']}")
        check(st["arrows"][0]["color"] == QUALITY_COLORS[st["arrows"][0]["quality"]], "arrow colour matches its quality")

        # --- 4. shallow search still legal ---------------------------
        print("== shallow search ==")
        cfg_low = AppConfig(depth=8, analysis_budget=0.5, show_top_n=1)
        al = eng.analyse(chess.Board(), cfg_low, chess.WHITE)
        check(al.lines[0].moves[0] in chess.Board().legal_moves, "shallow-search move is legal")
        print("   shallow eval:", format_score(al.lines[0]))

        print("ALL ENGINE TESTS PASSED")
    finally:
        eng.close()


if __name__ == "__main__":
    main()
