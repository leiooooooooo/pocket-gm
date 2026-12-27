"""Move explanations must be true of the position they describe."""
from __future__ import annotations

import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]

import chess

from bot.engine import EngineLine
from bot.explain import explain


def say(fen: str, *pv: str, cp: int | None = 0, mate: int | None = None, mine: bool = True) -> str:
    board = chess.Board(fen)
    b, moves = board.copy(), []
    for san in pv:
        moves.append(b.push_san(san))
    return explain(board, [EngineLine(moves=moves, score_cp=None if mate is not None else cp, mate=mate)], mine)


def check(text: str, want: str, label: str) -> None:
    if want not in text:
        raise AssertionError(f"{label}: {text!r}")
    print("  ok:", label, "->", text.replace("\n", " | "))


def refuse(text: str, banned: str, label: str) -> None:
    if banned in text:
        raise AssertionError(f"{label}: {text!r}")
    print("  ok:", label, "->", text.replace("\n", " | "))


def compare(fen: str, best: tuple[str, int | None, int | None], second: tuple[str, int | None, int | None] | None,
            mine: bool = True, final: bool = True, depth: int = 0) -> str:
    board = chess.Board(fen)
    lines = [EngineLine([board.parse_san(san)], cp, mate, depth) for san, cp, mate in filter(None, (best, second))]
    return explain(board, lines, mine, final)


def tactics() -> None:
    print("== tactics ==")
    check(say("4k3/8/2n5/8/8/8/4B3/4K3 w - - 0 1", "Bb5"), "Pins the knight on c6 to the king", "pin to the king")
    refuse(say("4k3/3p4/2n5/8/8/8/4B3/4K3 w - - 0 1", "Bb5"), "Pins", "a pawn in between: no pin")
    refuse(say("4k3/8/p1n5/8/8/8/4B3/4K3 w - - 0 1", "Bb5"), "Pins", "the pinning piece can be taken: no pin")
    refuse(say("4k3/8/2n5/1B6/8/8/8/4K3 w - - 0 1", "Kd2"), "Pins", "a pin that was already there is not news")
    check(say("3qk3/4p3/5n2/8/8/8/3P4/2B1K3 w - - 0 1", "Kf1"), "", "quiet move")
    check(say("3qk3/8/5n2/8/8/8/8/2B1K3 w - - 0 1", "Bg5"), "Pins the knight on f6 to the queen on d8", "pin to the queen")
    refuse(say("3bk3/8/5n2/8/8/8/8/2B1K3 w - - 0 1", "Bg5"), "Pins", "nothing valuable behind: no pin")
    check(say("8/8/8/q2k4/8/8/8/1K5R w - - 0 1", "Rh5+"), "Skewer: attacks the king on d5, with the queen on a5 behind it", "skewer")
    refuse(say("8/8/8/p2k4/8/8/8/1K5R w - - 0 1", "Rh5+"), "Skewer", "only a pawn behind: no skewer")
    check(say("4k3/8/8/8/4N3/8/8/K3R3 w - - 0 1", "Nc5+"), "Discovered check from the rook on e1", "discovered check")
    refuse(say("4k3/8/8/8/4N3/8/8/K3R3 w - - 0 1", "Nf6+"), "Gives check", "the same thing is not said twice")
    check(say("4k3/8/8/8/4N3/8/8/K3R3 w - - 0 1", "Nf6+"), "Double check", "double check")
    refuse(say("5k2/8/8/8/8/8/8/4K2R w K - 0 1", "O-O+"), "Discovered", "castling with check is not a discovered check")
    check(say("3q3k/8/8/8/3N4/8/8/2KR4 w - - 0 1", "Nb3"), "Uncovers an attack on the queen on d8 from the rook on d1", "discovered attack")
    refuse(say("3r3k/2p5/8/8/3N4/8/8/K2R4 w - - 0 1", "Nb3"), "Uncovers", "the uncovered rook can simply be taken")
    check(say("6k1/8/2n5/4b3/3P4/8/8/2R1R1K1 w - - 0 1", "Rxc6"), "Removes the only defender of the bishop on e5", "removing the defender")
    refuse(say("6k1/6b1/2n5/4b3/3P4/8/8/2R1R1K1 w - - 0 1", "Rxc6"), "Removes", "another piece still defends it")
    check(say("k2r4/8/8/8/8/8/5PPP/B5K1 w - - 0 1", "h3"), "Stops the bot from giving checkmate", "stops a mate")
    check(say("k2r4/8/8/8/8/8/5PPP/B5K1 w - - 0 1", "h3", mine=False), "Stops you from giving checkmate", "bot stops our mate")
    refuse(say("k2r4/8/8/8/8/8/5PPP/B5K1 w - - 0 1", "Bb2"), "Stops", "the mate is still there")


def quiet_moves() -> None:
    print("== quiet moves ==")
    check(say("4k3/5ppp/8/8/8/8/P4PPP/R5K1 w - - 0 1", "Rd1"), "an open file", "open file")
    check(say("4k3/3p1ppp/8/8/8/8/P4PPP/R5K1 w - - 0 1", "Rd1"), "a half-open file", "half-open file")
    check(say("4k3/7p/8/P7/8/8/8/4K3 w - - 0 1", "a6"), "passed pawn", "passed pawn")
    refuse(say("4k3/1p6/8/P7/8/8/8/4K3 w - - 0 1", "a6"), "passed", "a pawn on the next file can stop it")
    check(say("4k3/7p/8/8/8/8/P7/4K3 w - - 0 1", "Ke2"), "toward the centre", "king in the endgame")
    refuse(say("rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2", "Ke2"), "centre", "not in the opening")
    check(say("4k3/8/8/4p3/8/8/8/R3K3 w - - 0 1", "Ra5"), "Threatens to win the pawn on e5", "pawn threat")
    refuse(say("4k3/8/3p4/4p3/8/8/8/R3K3 w - - 0 1", "Ra5"), "Threatens", "the pawn is defended")


def only_moves() -> None:
    print("== only move ==")
    start = chess.STARTING_FEN
    check(compare("7k/8/8/8/8/8/6q1/7K w - - 0 1", ("Kxg2", 0, None), None), "only legal move", "one legal move")
    refuse(compare(start, ("e4", 30, None), None), "nly", "no second line: no claim")
    check(compare(start, ("e4", 0, None), ("d4", None, -3)), "lets the bot force checkmate", "others get mated")
    check(compare(start, ("e4", 0, None), ("d4", None, -3), mine=False), "lets you force checkmate", "bot's only move")
    check(compare(start, ("e4", 0, None), ("d4", -300, None)), "Only good move: anything else leaves you clearly worse", "only holding move")
    check(compare(start, ("e4", 0, None), ("d4", -300, None), mine=False), "leaves the bot clearly worse", "bot's holding move")
    check(compare(start, ("e4", 300, None), ("d4", 50, None)), "Only winning move", "only winning move")
    refuse(compare(start, ("e4", 900, None), ("d4", 700, None)), "Only", "both win: not an only move")
    refuse(compare(start, ("e4", 30, None), ("d4", 20, None)), "nly", "equal moves: not an only move")
    check(compare(start, ("e4", None, 3), ("d4", 500, None)), "only forced checkmate", "one mating move")
    refuse(compare(start, ("e4", None, 3), ("d4", None, 5)), "only", "two mating moves")
    refuse(compare(start, ("e4", 0, None), ("d4", -300, None), final=False, depth=8), "Only", "early in the search: not yet")
    check(compare(start, ("e4", 0, None), ("d4", -300, None), final=False, depth=20), "Only good move", "deep enough")

    print("== reply and standing ==")
    check(say(start, "e4", "e5", "Nf3"), "The bot's best reply is e5, then Nf3.", "reply and follow-up")
    check(say(start, "e4", "e5", mine=False), "Your best reply is e5.", "our reply to the bot")
    check(say(start, "e4", cp=300), "You are clearly better", "we are better")
    check(say(start, "e4", cp=300, mine=False), "The bot is clearly better", "the bot is better")
    check(say(start, "e4", cp=-900), "The bot is winning", "we are losing")


def main() -> None:
    start = chess.STARTING_FEN
    check(say(start, "e4"), "Takes space in the centre", "centre pawn")
    check(say(start, "Nf3"), "Develops your knight", "development")
    check(say(start, "a3"), "No single tactic", "nothing to claim")
    check(say("4k3/8/8/3n4/8/8/8/3QK3 w - - 0 1", "Qxd5"), "Takes the knight on d5 for free", "free piece")
    check(say("4k3/8/4p3/3n4/4P3/8/8/4K3 w - - 0 1", "exd5"), "ahead", "winning exchange")
    check(say("r3k3/2p5/8/3N4/8/8/8/4K3 w - - 0 1", "Nxc7+"), "Takes the pawn on c7", "capture named")
    check(say("r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1", "Nc7+"), "also attacks the rook on a8", "check and attack")
    check(say("4k3/8/2r1b3/8/8/2N5/8/4K3 w - - 0 1", "Nd5"), "already under attack", "no false fork on a losing square")
    check(say("6k1/2r5/8/8/5b2/2N5/8/4K3 w - - 0 1", "Nd5"), "Fork", "fork")
    check(say("4k3/8/8/8/3r4/8/8/3QK3 w - - 0 1", "Qe2+"), "check", "check")
    check(say("6k1/5ppp/8/8/8/8/8/R5K1 w - - 0 1", "Ra8#"), "Checkmate", "mate")
    check(say("4k3/8/8/8/8/8/8/4K2R w K - 0 1", "O-O"), "Castles", "castling")
    check(say("4k3/8/8/4p3/3N4/8/8/4K3 w - - 0 1", "Nf3"), "to safety", "escape")

    check(say(start, "Nf3", mine=False), "the bot's knight", "opponent's piece is not called yours")
    check(say("4k3/8/8/4p3/3N4/8/8/4K3 w - - 0 1", "Nf3", mine=False), "the bot's attacked knight", "opponent escaping")
    check(say(start, "e4", mate=-3), "You are getting mated in 3", "being mated")
    check(say(start, "e4", mate=-3, mine=False), "The bot is getting mated in 3", "bot being mated")
    check(say("4k3/2p5/3p4/8/8/8/8/3RK3 w - - 0 1", "Rxd6"), "Offers material", "losing capture")
    check(say("r1bqkbnr/pppp1ppp/2n5/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 3", "Qh5"), "more active square", "active queen")

    check(say("rn1k3r/1p2b1pp/2pp4/p3p3/1PP1N2P/P3P3/R4PP1/2BbK2R w K - 0 18", "Kxd1"), "Takes the bishop on d1", "capture without history")
    b = chess.Board("4k3/8/8/8/6b1/8/8/3QK3 b - - 0 1")
    b.push_san("Bxd1")
    text = explain(b, [EngineLine(moves=[b.parse_san("Kxd1")], score_cp=0)])
    check(text, "Recaptures the bishop on d1", "taking back is not 'for free'")
    check(say("3qk2r/4P3/8/8/8/8/8/4K3 w - - 0 1", "exd8=Q+"), "comes out ahead", "capture with promotion")
    if "Fork" in say("6k1/8/8/2r1n3/4p3/8/3P4/4K3 w - - 0 1", "d4"):
        raise AssertionError("a pawn that can be taken en passant does not fork")
    if "Fork" in say("4r1k1/8/8/8/n7/3P4/4R3/4K3 w - - 0 1", "Re4"):
        raise AssertionError("a pinned rook does not fork")
    check(say("rnb2b1r/pp2k1pp/1q2pn2/2p1P1N1/2B2P2/8/PP1P2PP/RNBQK2R b KQ - 2 10", "Nd5"), "knight away", "still attacked: not 'to safety'")
    check(say("rn2r2k/2p1qp2/5n1p/1P6/P1p2PpP/N5Pb/1B1PB2R/RQ2K3 b Q - 0 21", "Qc5"), "Threatens checkmate", "mate threat")
    check(say("7k/6q1/7K/8/8/8/8/6R1 w - - 0 1", "Rxg7"), "Stalemate", "stalemate")

    tactics()
    quiet_moves()
    only_moves()

    rng = random.Random(3)
    for _ in range(60):
        board = chess.Board()
        for _ in range(rng.randrange(0, 90)):
            if board.is_game_over():
                break
            board.push(rng.choice(list(board.legal_moves)))
        for move in list(board.legal_moves)[:12]:
            text = explain(board, [EngineLine(moves=[move], score_cp=0)])
            if not text or len(text) > 420 or text.count("\n") > 2:
                raise AssertionError(f"{board.fen()} {move}: {text!r}")
            after = board.copy()
            after.push(move)
            for name in re.findall(r"Pins the \w+ on (\w\d) to the king", text):
                if not after.is_pinned(after.turn, chess.parse_square(name)):
                    raise AssertionError(f"false pin: {board.fen()} {move}: {text!r}")
            if "Double check" in text and len(after.checkers()) != 2:
                raise AssertionError(f"false double check: {board.fen()} {move}")
    print("  ok: every move in random positions gets a few short sentences")
    print("ALL EXPLAIN TESTS PASSED")


if __name__ == "__main__":
    main()
