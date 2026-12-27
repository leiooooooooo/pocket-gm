"""Plain-English reasons for the suggested move, read from the position itself.

Everything said here is checked on the board or taken from the engine's own line.
When there is no clear tactical or positional point, it says so instead of guessing.
"""
from __future__ import annotations

from functools import lru_cache

import chess

from .engine import EngineLine
from .quality import line_value, material, see_capture

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 100}
CENTRE = (chess.D4, chess.E4, chess.D5, chess.E5)
SLIDERS = (chess.BISHOP, chess.ROOK, chess.QUEEN)
NOTHING_SPECIAL = "The engine's top choice. No single tactic stands out."
THEIRS = "The bot's"

MAX_TACTICS = 2
STEADY_DEPTH = 14      # scores have settled enough to call something the only move
# Scores in pawns, for the side to move.
WINNING = 2.0          # at least this is winning
HOLDING = 0.7          # no worse than minus this is still fine
LOSING = 1.5           # minus this or worse is clearly worse


def _name(board: chess.Board, square: int) -> str:
    return f"{chess.piece_name(board.piece_type_at(square))} on {chess.square_name(square)}"


def _best_capture_gain(board: chess.Board, square: int) -> float:
    """Most material the side to move can net by capturing on ``square``."""
    return max((see_capture(board, m) for m in board.legal_moves
                if (chess.square(chess.square_file(m.to_square), chess.square_rank(m.from_square))
                    if board.is_en_passant(m) else m.to_square) == square), default=0.0)


def _in_danger(board: chess.Board, square: int, by: chess.Color) -> bool:
    """Could ``by`` win material on ``square`` if it were their turn?"""
    probe = board.copy(stack=False)
    if probe.turn != by:
        probe.turn = by
        probe.ep_square = None
    return _best_capture_gain(probe, square) > 0


def _threatened(board: chess.Board, after: chess.Board, move: chess.Move) -> list[int]:
    """Enemy pieces the moved piece now attacks that are a real threat to win."""
    us = board.turn
    mover = after.piece_type_at(move.to_square)
    out = []
    pin = after.pin(us, move.to_square)
    for sq in after.attacks(move.to_square) & pin:
        piece = after.piece_at(sq)
        if piece is None or piece.color == us or piece.piece_type == chess.PAWN:
            continue
        if piece.piece_type == chess.KING:
            continue
        if VALUE[piece.piece_type] > VALUE[mover] or not after.attackers(not us, sq):
            out.append(sq)
    return sorted(out, key=lambda s: -VALUE[after.piece_type_at(s)])


def _best_reply(after: chess.Board) -> float:
    """Most material the opponent can win back anywhere on the board."""
    return max((see_capture(after, m) for m in after.legal_moves if after.is_capture(m)), default=0.0)


def _is_recapture(board: chess.Board, move: chess.Move) -> bool:
    if not board.move_stack or board.peek().to_square != move.to_square:
        return False
    before = board.copy(stack=1)
    return before.is_capture(before.pop())


def _new_threat(board: chess.Board, after: chess.Board) -> str:
    """What the mover would do next if the opponent passed, when that is new."""
    if after.is_check() or after.is_game_over():
        return ""
    probe = after.copy(stack=False)
    probe.push(chess.Move.null())
    for m in probe.legal_moves:
        nxt = probe.copy(stack=False)
        nxt.push(m)
        if nxt.is_checkmate():
            return "Threatens checkmate on the next move."
    for m in probe.legal_moves:
        if probe.is_capture(m) and not probe.is_en_passant(m) and see_capture(probe, m) >= 2 and see_capture(board, m) < 2:
            return f"Threatens to win the {_name(probe, m.to_square)}."
    return ""


def _later_gain(board: chess.Board, line: EngineLine) -> float:
    """Material won by the end of the engine's line, counted only at a quiet point."""
    b = board.copy(stack=False)
    us = board.turn
    start = material(b, us)
    gain = 0.0
    for move in line.moves[:8]:
        if move not in b.legal_moves:
            break
        b.push(move)
        quiet = not any(see_capture(b, m) > 0 for m in b.legal_moves if b.is_capture(m))
        quiet = quiet and not any(m.promotion for m in b.legal_moves)
        if quiet and not b.is_check():
            gain = material(b, us) - start
    return gain


def _quiet_point(board: chess.Board, after: chess.Board, move: chess.Move) -> str:
    """What a move without tactics improves, when that can be counted on the board."""
    us, them = board.turn, not board.turn
    piece = board.piece_type_at(move.from_square)
    square, file = move.to_square, chess.square_file(move.to_square)
    if not after.is_check():
        probe = after.copy(stack=False)
        probe.push(chess.Move.null())
        for m in probe.legal_moves:
            if (probe.piece_type_at(m.to_square) == chess.PAWN and m.promotion is None
                    and see_capture(probe, m) >= 1 and see_capture(board, m) < 1):
                return f"Threatens to win the {_name(probe, m.to_square)}."
    if piece == chess.PAWN:
        rank = chess.square_rank(square)
        blockers = [p for p in after.pieces(chess.PAWN, them) if abs(chess.square_file(p) - file) <= 1
                    and (chess.square_rank(p) > rank if us == chess.WHITE else chess.square_rank(p) < rank)]
        return "" if blockers else "Advances a passed pawn: no enemy pawn can stop it."
    if piece == chess.ROOK and file != chess.square_file(move.from_square):
        def pawns(f: int, color: chess.Color) -> bool:
            return bool(after.pieces(chess.PAWN, color) & chess.BB_FILES[f])
        if not pawns(file, us) and pawns(chess.square_file(move.from_square), us):
            kind = "a half-open" if pawns(file, them) else "an open"
            return f"Puts the rook on {kind} file, where it has more room."
    if piece == chess.KING:
        heavy = sum(VALUE[p.piece_type] for p in after.piece_map().values()
                    if p.piece_type not in (chess.PAWN, chess.KING))
        nearer = (min(chess.square_distance(square, c) for c in CENTRE)
                  < min(chess.square_distance(move.from_square, c) for c in CENTRE))
        return "Brings the king toward the centre, where it is stronger in the endgame." if heavy <= 14 and nearer else ""
    reach, had = len(after.attacks(square)), len(board.attacks(move.from_square))
    if reach >= had + 3:
        return f"Puts the {chess.piece_name(piece)} on a more active square: it now covers {reach} squares instead of {had}."
    return ""


def _point(board: chess.Board, line: EngineLine, owner: str) -> str:
    move = line.moves[0]
    us, them = board.turn, not board.turn
    piece = board.piece_type_at(move.from_square)
    after = board.copy(stack=False)
    after.push(move)

    if after.is_checkmate():
        return "Checkmate."
    if after.is_stalemate():
        return "Stalemate: the game is a draw."
    if line.mate is not None and line.mate > 0:
        return f"Forces checkmate in {line.mate}."

    safe = _best_capture_gain(after, move.to_square) <= 0
    threats = _threatened(board, after, move) if safe else []

    if board.is_capture(move):
        victim = chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
        what = f"the {chess.piece_name(victim)} on {chess.square_name(move.to_square)}"
        bonus = VALUE[move.promotion] - 1 if move.promotion else 0
        if _is_recapture(board, move):
            return f"Recaptures {what}."
        net = VALUE[victim] + bonus - _best_capture_gain(after, move.to_square)
        if not any(m.to_square == move.to_square for m in after.legal_moves):
            return f"Takes {what} for free." if _best_reply(after) < VALUE[victim] else f"Takes {what}."
        if net > 0:
            if _best_reply(after) >= VALUE[victim] + bonus:
                return f"Takes {what}."
            return f"Takes {what} and comes out ahead in the exchange."
        if net == 0:
            return f"Trades on {chess.square_name(move.to_square)}, taking {what}."
    if move.promotion:
        return f"Promotes the pawn to a {chess.piece_name(move.promotion)}."
    taken = 0
    if board.is_capture(move):
        taken = VALUE[chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)]
    if taken - _best_capture_gain(after, move.to_square) < 0:
        if not board.is_check() and _in_danger(board, move.from_square, them):
            return f"The {chess.piece_name(piece)} was already under attack. The engine rates this best."
        check = "Gives check and offers" if after.is_check() else "Offers"
        return f"{check} material. The engine still rates this best."
    if after.is_check():
        if threats:
            return f"Gives check and also attacks the {_name(after, threats[0])}."
        return "Gives check."
    if board.is_castling(move):
        return "Castles: the king gets safer and the rook comes into play."
    if len(threats) >= 2:
        return f"Fork: attacks the {_name(after, threats[0])} and the {_name(after, threats[1])}."
    if board.is_check():
        return f"Gets {owner} king out of check."
    if piece not in (chess.PAWN, chess.KING) and safe and _in_danger(board, move.from_square, them):
        end = "away" if after.is_attacked_by(them, move.to_square) or _best_reply(after) >= 2 else "to safety"
        return f"Moves {owner} attacked {chess.piece_name(piece)} {end}."
    if safe:
        for sq, p in board.piece_map().items():
            if (p.color == us and sq != move.from_square and p.piece_type not in (chess.PAWN, chess.KING)
                    and _in_danger(board, sq, them) and not _in_danger(after, sq, them)):
                return f"Protects {owner} {_name(after, sq)}, which was under attack."
    if threats:
        return f"Attacks the {_name(after, threats[0])}."

    back_rank = 0 if us == chess.WHITE else 7
    if safe and piece in (chess.KNIGHT, chess.BISHOP) and board.fullmove_number <= 20 and move.from_square in (
            chess.square(f, back_rank) for f in ((1, 6) if piece == chess.KNIGHT else (2, 5))):
        return f"Develops {owner} {chess.piece_name(piece)} so it joins the game."
    if safe and piece == chess.PAWN and move.to_square in CENTRE:
        return "Takes space in the centre."
    if _later_gain(board, line) >= 2:
        return "Wins material a few moves later."
    threat = _new_threat(board, after)
    if threat:
        return threat
    return (_quiet_point(board, after, move) if safe else "") or NOTHING_SPECIAL


def _line_ups(b: chess.Board, us: chess.Color) -> dict[tuple[str, int, int], int]:
    """Pins and skewers by ``us``: (kind, front square, square behind) -> our piece."""
    them = not us
    found: dict[tuple[str, int, int], int] = {}
    for slider, piece in b.piece_map().items():
        if piece.color != us or piece.piece_type not in SLIDERS:
            continue
        cost = VALUE[piece.piece_type]
        allowed = b.pin(us, slider)
        for front in b.attacks(slider) & b.occupied_co[them]:
            beyond = [q for q in chess.SquareSet(chess.ray(slider, front))
                      if front in chess.SquareSet(chess.between(slider, q)) and b.piece_at(q)]
            if not beyond:
                continue
            behind = min(beyond, key=lambda q: chess.square_distance(front, q))
            if b.color_at(behind) != them:
                continue
            first, second = b.piece_type_at(front), b.piece_type_at(behind)
            if first == chess.PAWN or second == chess.PAWN:
                continue
            if second == chess.KING:
                found["pin", front, behind] = slider
            elif front not in allowed:
                continue  # our own piece is pinned, so it threatens nothing here
            elif VALUE[first] < VALUE[second]:
                if cost < VALUE[second]:
                    found["pin", front, behind] = slider
            elif first == chess.KING or VALUE[first] > cost:
                guards = b.attackers(them, behind) - chess.SquareSet([front])
                if VALUE[second] > cost or not guards:
                    found["skewer", front, behind] = slider
    return found


def _mates(b: chess.Board) -> bool:
    """Can the side to move give checkmate right now?"""
    for m in b.legal_moves:
        if b.gives_check(m):
            b.push(m)
            mate = b.is_checkmate()
            b.pop()
            if mate:
                return True
    return False


def _tactics(board: chess.Board, move: chess.Move, mine: bool) -> list[str]:
    """Tactical points the move creates, strongest first. Each is proven on the board."""
    us, them = board.turn, not board.turn
    after = board.copy(stack=False)
    after.push(move)
    out: list[str] = []
    named: set[int] = set()

    def safe(square: int) -> bool:
        return _best_capture_gain(after, square) <= 0

    checkers = after.checkers()
    hidden = [] if board.is_castling(move) else [s for s in checkers if s != move.to_square]
    if len(checkers) >= 2:
        out.append("Double check: the king has to move.")
    elif hidden:
        out.append(f"Discovered check from the {_name(after, hidden[0])}.")

    old = _line_ups(board, us)
    for (kind, front, behind), slider in _line_ups(after, us).items():
        if (kind, front, behind) in old or front in named or not safe(slider):
            continue
        named.add(front)
        if kind == "pin":
            to = "king" if after.piece_type_at(behind) == chess.KING else _name(after, behind)
            out.append(f"Pins the {_name(after, front)} to the {to}.")
        else:
            out.append(f"Skewer: attacks the {_name(after, front)}, with the {_name(after, behind)} behind it.")

    if not board.is_castling(move):
        for slider, piece in after.piece_map().items():
            if piece.color != us or slider == move.to_square or piece.piece_type not in SLIDERS:
                continue
            opened = (after.attacks(slider) - board.attacks(slider)) & after.pin(us, slider)
            for sq in opened & after.occupied_co[them]:
                target = after.piece_type_at(sq)
                if (target in (chess.PAWN, chess.KING) or sq in named
                        or move.from_square not in chess.SquareSet(chess.between(slider, sq))):
                    continue
                if (VALUE[target] > VALUE[piece.piece_type] or not after.attackers(them, sq)) and safe(slider):
                    named.add(sq)
                    out.append(f"Uncovers an attack on the {_name(after, sq)} from the {_name(after, slider)}.")

    if board.is_capture(move) and not board.is_en_passant(move):
        guard = chess.SquareSet([move.to_square])
        for sq in board.attacks(move.to_square) & board.occupied_co[them]:
            if (board.piece_type_at(sq) not in (chess.PAWN, chess.KING) and board.attackers(them, sq) == guard
                    and not after.attackers(them, sq) and after.attackers(us, sq)):
                out.append(f"Removes the only defender of the {_name(after, sq)}.")
                break

    if not board.is_check():
        passed = board.copy(stack=False)
        passed.push(chess.Move.null())
        if _mates(passed) and not _mates(after):
            out.append(f"Stops {'the bot' if mine else 'you'} from giving checkmate next move.")

    threat = _new_threat(board, after)
    if threat:
        out.append(threat)
    return out


def _only_move(board: chess.Board, lines: list[EngineLine], mine: bool) -> str:
    """Say so when the other moves lead to a clearly worse result, not just a lower score."""
    if board.legal_moves.count() == 1:
        return "It is the only legal move."
    if len(lines) < 2 or lines[0].mate is not None and lines[0].mate < 0:
        return ""
    best, second = lines[0], lines[1]
    a, b = line_value(best), line_value(second)
    if second.mate is not None and second.mate < 0:
        return f"Only move: anything else lets {'the bot' if mine else 'you'} force checkmate."
    if best.mate is not None:
        return "" if second.mate is not None else "It is the only forced checkmate the engine found."
    if a >= -HOLDING and b <= -LOSING:
        return f"Only good move: anything else leaves {'you' if mine else 'the bot'} clearly worse."
    if a >= WINNING and b < WINNING / 2:
        return "Only winning move: anything else lets the advantage slip."
    if a - b >= 1.5:
        return "It is much better than any other move."
    return ""


def _next_moves(board: chess.Board, line: EngineLine, mine: bool) -> str:
    """The reply the engine expects and the follow-up it plans."""
    b, names = board.copy(stack=False), []
    for move in line.moves[:3]:
        if move not in b.legal_moves:
            break
        names.append(b.san(move))
        b.push(move)
    if len(names) < 2:
        return ""
    text = f"{THEIRS if mine else 'Your'} best reply is {names[1]}"
    return text + (f", then {names[2]}." if len(names) > 2 else ".")


def _standing(line: EngineLine, mine: bool) -> str:
    if line.mate is not None or line.score_cp is None:
        return ""
    score = line_value(line) if mine else -line_value(line)
    if abs(score) < 0.7:
        return "The game is about even."
    how = "slightly better" if abs(score) < 2 else "clearly better" if abs(score) < 5 else "winning"
    return f"{'You are' if score > 0 else 'The bot is'} {how}."


@lru_cache(maxsize=256)
def _cached_tactics(fen: str, uci: str, mine: bool) -> tuple[str, ...]:
    return tuple(_tactics(chess.Board(fen), chess.Move.from_uci(uci), mine))


def explain(board: chess.Board, lines: list[EngineLine], mine: bool = True, final: bool = True) -> str:
    """All of ``explain_parts`` as text, one part per line."""
    return "\n".join(filter(None, explain_parts(board, lines, mine, final)))


def explain_parts(
    board: chess.Board, lines: list[EngineLine], mine: bool = True, final: bool = True,
) -> tuple[str, str, str]:
    """What the best line does: (why it is good, only move, what comes next).

    The first part has the point of the move and its tactics, the second says
    whether it is the only good move, the third has the expected reply and who
    is better.  Any part can be empty.

    ``mine`` is False when the side to move is the opponent's, so that nothing
    of theirs is called "your".  While the search is still running (``final`` is
    False) "only move" waits for ``STEADY_DEPTH``, because early scores jump.
    """
    if not lines or not lines[0].moves or lines[0].moves[0] not in board.legal_moves:
        return "", "", ""
    best = lines[0]
    if best.mate is not None and best.mate < 0:
        who = "You are" if mine else "The bot is"
        return f"{who} getting mated in {abs(best.mate)}. This holds out longest.", "", ""
    point = _point(board, best, "your" if mine else "the bot's")
    if point.startswith(("Checkmate.", "Stalemate")):
        return point, "", ""

    tactics = []
    for text in _cached_tactics(board.fen(), best.moves[0].uci(), mine):
        target = text.rstrip(".").rsplit("the ", 1)[-1]
        if text != point and not (text.startswith("Threatens to win") and target in " ".join([point, *tactics])):
            tactics.append(text)
    tactics = tactics[:MAX_TACTICS]
    only = _only_move(board, lines, mine) if final or best.depth >= STEADY_DEPTH else ""
    said = " ".join(tactics)
    if tactics and (point == NOTHING_SPECIAL
                    or point == "Gives check." and ("Double check" in said or "Discovered check" in said or "Skewer: attacks the king" in said)
                    or point.startswith(("Attacks the ", "Threatens to win the "))
                    and point.rstrip(".").rsplit("the ", 1)[-1] in said):
        point = ""  # the tactic already says it
    elif only and point == NOTHING_SPECIAL:
        point = "The engine's top choice."
    return (" ".join(filter(None, [point, *tactics])), only,
            " ".join(filter(None, [_next_moves(board, best, mine), _standing(best, mine)])))
