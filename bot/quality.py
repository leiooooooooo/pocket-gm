"""Chess.com-style move-quality labels computed from engine lines.

The quality of a candidate move is judged relative to the best line:

* **Brilliant** - the best move offers a real material sacrifice (the opponent
  can win material with a capture yet the evaluation is still not losing).
* **Great** - the move is clearly the only good one (big gap to the second
  best line) and is not a sacrifice.
* **Best** - the top engine move (or another line that is practically equal).
* **Excellent / Good** - small losses compared with the best line.
* **Inaccuracy / Mistake / Blunder** - progressively larger losses.

Scores are expected from the point of view of the side to move (as returned by
``StockfishEngine.analyse`` for the side whose turn it is).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import chess

from .engine import EngineLine

# chess.com-inspired badge palette.
QUALITY_COLORS: dict[str, str] = {
    "Brilliant": "#26c2a3",
    "Great": "#5c8bb0",
    "Best": "#81b64c",
    "Excellent": "#96bc4b",
    "Good": "#96af8b",
    "Inaccuracy": "#f7c631",
    "Mistake": "#ffa459",
    "Blunder": "#fa412d",
}

# Qualities worth advertising as suggestions, best-first.
POSITIVE_QUALITIES: tuple[str, ...] = ("Brilliant", "Great", "Best", "Excellent", "Good")
ALL_QUALITIES: tuple[str, ...] = (
    "Brilliant",
    "Great",
    "Best",
    "Excellent",
    "Good",
    "Inaccuracy",
    "Mistake",
    "Blunder",
)

PIECE_VALUES: dict[int, float] = {
    chess.PAWN: 1.0,
    chess.KNIGHT: 3.0,
    chess.BISHOP: 3.0,
    chess.ROOK: 5.0,
    chess.QUEEN: 9.0,
    chess.KING: 100.0,
}

# A sacrifice must give up at least this much material compared with before the move.
SACRIFICE_MIN_LOSS = 1.5
# The best move must not be losing for a sacrifice to count as Brilliant.
BRILLIANT_MIN_SCORE = -0.5
# Gap (in pawns) to the second-best line needed for "Great".
GREAT_GAP = 1.0
# A unique forced mate (no other mating line) also counts as "only move".
MATE_GAP_PLIES = 2
# Eval-loss thresholds for the remaining quality bands (pawns).
EXCELLENT_MAX = 0.25
GOOD_MAX = 0.55
INACCURACY_MAX = 1.0
MISTAKE_MAX = 2.0
BEST_TOLERANCE = 0.05


@dataclass
class MoveQuality:
    label: str
    color: str
    loss: float          # eval lost compared with the best line, in pawns
    score: float         # this line's eval (pawns, mate-aware)
    sacrifice: bool = False


def quality_text_color(hex_color: str) -> str:
    """Readable dark or light text colour for a quality badge background."""
    try:
        c = hex_color.lstrip("#")
        r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:
        return "#f8fafc"
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#06121f" if lum >= 150.0 else "#f8fafc"


def score_to_pawns(cp: int | None, mate: int | None) -> float:
    """Convert an engine score (side-to-move POV) into pawns, mate-aware.

    Forced mates sit just above +10 / below -10 so they dominate ordinary
    evaluations while two mates of different length stay close together.
    """
    if mate is not None:
        dist = min(abs(int(mate)), 20)
        bonus = (20 - dist) * 0.01
        return 10.0 + bonus if mate > 0 else -(10.0 + bonus)
    if cp is None:
        return 0.0
    return max(-10.0, min(10.0, float(cp) / 100.0))


def line_value(line: EngineLine) -> float:
    return score_to_pawns(line.score_cp, line.mate)


def material(board: chess.Board, color: chess.Color) -> float:
    """Net material in pawns from ``color``'s point of view."""
    total = 0.0
    for piece in board.piece_map().values():
        val = PIECE_VALUES[piece.piece_type]
        total += val if piece.color == color else -val
    return total


def _least_valuable_capture(board: chess.Board, square: int, color: chess.Color) -> chess.Move | None:
    best: chess.Move | None = None
    best_val = 1e9
    for mv in board.legal_moves:
        if mv.to_square != square or mv.from_square == square:
            continue
        if not board.is_capture(mv):
            continue
        piece = board.piece_at(mv.from_square)
        if piece is None or piece.color != color:
            continue
        val = PIECE_VALUES[piece.piece_type]
        if piece.piece_type == chess.KING:
            val = 50.0
        if val < best_val:
            best_val = val
            best = mv
    return best


def see_capture(board: chess.Board, move: chess.Move, depth: int = 0) -> float:
    """Approximate static exchange evaluation: material the mover nets with ``move``.

    The piece that just captured on the target square is assumed to be
    recaptured by the cheapest legal attacker, and so on.  Value is in pawns
    and never negative (the mover can decline a bad recapture).
    """
    if depth > 12 or move not in board.legal_moves:
        return 0.0
    mover = board.piece_at(move.from_square)
    if mover is None:
        return 0.0
    victim = board.piece_at(move.to_square)
    gain = PIECE_VALUES[victim.piece_type] if victim is not None else 0.0
    if board.is_en_passant(move):
        gain = PIECE_VALUES[chess.PAWN]
    if move.promotion is not None:
        gain += PIECE_VALUES[move.promotion] - PIECE_VALUES[chess.PAWN]
    after = board.copy(stack=False)
    after.push(move)
    reply = _least_valuable_capture(after, move.to_square, not mover.color)
    if reply is None:
        return gain
    continuation = see_capture(after, reply, depth + 1)
    return max(0.0, gain - continuation)


def _left_hanging(board: chess.Board, move: chess.Move) -> float:
    """Material the opponent can win with one capture after ``move``, in pawns."""
    us, before = board.turn, material(board, board.turn)
    after = board.copy(stack=False)
    after.push(move)
    if after.is_game_over():
        return 0.0
    worst = max((see_capture(after, c) for c in after.legal_moves if after.is_capture(c)), default=0.0)
    return before - (material(after, us) - worst) if worst > 0 else 0.0


@lru_cache(maxsize=512)
def _is_sacrifice(fen: str, uci: str) -> bool:
    board, move = chess.Board(fen), chess.Move.from_uci(uci)
    limit = SACRIFICE_MIN_LOSS - 1e-9
    if _left_hanging(board, move) < limit:
        return False
    # Losing material that no move could save is not a sacrifice.
    return any(_left_hanging(board, m) < limit for m in board.legal_moves if m != move)


def is_sacrifice(board: chess.Board, move: chess.Move) -> bool:
    """True when the move leaves material on the table that another move would keep.

    Cached, because the same position is labelled again on every search update.
    """
    return move in board.legal_moves and _is_sacrifice(board.fen(), move.uci())


def classify_move_quality(
    board: chess.Board,
    lines: list[EngineLine],
) -> list[MoveQuality]:
    """Classify every engine line for the side to move, best line first."""
    if not lines:
        return []
    values = [line_value(line) for line in lines]
    best = values[0]
    gap = (best - values[1]) if len(values) > 1 else float("inf")
    unique_mate = (
        lines[0].mate is not None
        and lines[0].mate > 0
        and len(lines) > 1
        and (
            lines[1].mate is None
            or lines[1].mate < 0
            or abs(int(lines[1].mate) - int(lines[0].mate)) * 2 >= MATE_GAP_PLIES
        )
    )
    out: list[MoveQuality] = []
    for i, line in enumerate(lines):
        loss = max(0.0, best - values[i])
        sacrifice = False
        if i == 0:
            mv = line.moves[0] if line.moves else None
            if mv is not None and mv in board.legal_moves:
                sacrifice = is_sacrifice(board, mv)
            if sacrifice and best >= BRILLIANT_MIN_SCORE:
                label = "Brilliant"
            elif (len(values) > 1 and gap >= GREAT_GAP) or unique_mate:
                label = "Great"
            else:
                label = "Best"
        elif loss <= BEST_TOLERANCE + 1e-9:
            label = "Best"
        elif loss <= EXCELLENT_MAX + 1e-9:
            label = "Excellent"
        elif loss <= GOOD_MAX + 1e-9:
            label = "Good"
        elif loss <= INACCURACY_MAX + 1e-9:
            label = "Inaccuracy"
        elif loss <= MISTAKE_MAX + 1e-9:
            label = "Mistake"
        else:
            label = "Blunder"
        out.append(
            MoveQuality(
                label=label,
                color=QUALITY_COLORS[label],
                loss=round(float(loss), 4),
                score=round(float(values[i]), 3),
                sacrifice=bool(sacrifice),
            )
        )
    return out
