"""Live screen analyzer worker: auto-locate board -> capture -> recognise -> track -> analyse.

It only reads the screen and draws quality arrows for whichever side is to move.  When the
position changes (a move, undo, new game, or a different board on screen) it re-syncs and
analyses again.  It never touches the mouse.
"""
from __future__ import annotations

import threading
import time
import traceback
from dataclasses import dataclass

import chess
import numpy as np

from .boardlocator import locate_boards
from .capture import DesktopCapture
from .config import AppConfig, BoardRect, COLOR_BLACK, COLOR_WHITE
from .engine import (
    Analysis,
    EngineLine,
    StockfishEngine,
    format_score,
    pv_to_san,
)
from .explain import explain_parts
from .learn import FILE_NAME as LEARNED_FILE
from .quality import POSITIVE_QUALITIES, classify_move_quality
from .vision import BoardVision, Recognition, board_from_recognition

REPLY_COLOR = "#f43f5e"
CONTINUATION_COLOR = "#38bdf8"

LOOKING = "Looking for the chess board..."
LOOKING_HINT = LOOKING + " If it is open, start a new game so pocket-gm can learn your pieces."
LOOKING_HINT_AFTER = 8             # searches without a result before the hint
FIRST_TIME = "First time: start a new bot game so pocket-gm can learn your pieces."

LOOK_RETRY_SECONDS = 0.5
LOCATE_CANDIDATES = 4              # rectangles checked by recognition per image
MAX_CHESS_WINDOWS = 3              # windows whose title mentions "chess"
MAX_OTHER_WINDOWS = 3              # other visible top-level windows probed
BAD_FRAMES_RELOCATE = 4            # consecutive unclear frames before searching again
STABLE_FRAMES = 2                  # identical frames needed to accept a move
RESYNC_STABLE_FRAMES = 3           # identical frames needed to jump to a new position
FIRST_ARROWS_SECONDS = 0.25         # publish early results after this long...
FIRST_ARROWS_DEPTH = 10            # ...or as soon as this depth is complete
ARROW_UPDATE_SECONDS = 0.40        # minimum gap between refinements of the arrows
PIECE_IN_HAND_SECONDS = 5.0         # a piece missing for longer is a real change


@dataclass
class BoardBinding:
    """Where the board is on screen and how to capture it."""

    screen: BoardRect
    kind: str                       # "window" or "screen"
    hwnd: int | None = None
    local: BoardRect | None = None  # board rect inside the window image
    win_origin: tuple[int, int] | None = None
    win_size: tuple[int, int] | None = None
    contrast: float = 0.0
    piece_set: str = ""
    orientation: str = COLOR_WHITE
    mean_iou: float = 0.0
    piece_count: int = 0


class BoardLost(RuntimeError):
    """The located board can no longer be captured (window moved/closed/hidden)."""


# --- pure helpers (also used by tests) -----------------------------------

def find_move_for_placement(board: chess.Board, placement_fen: str) -> chess.Move | None:
    """Find a legal move from board that produces exactly this piece placement."""
    for mv in board.legal_moves:
        b = board.copy(stack=False)
        b.push(mv)
        if b.board_fen() == placement_fen:
            return mv
    return None


def find_two_ply(board: chess.Board, placement_fen: str) -> tuple[chess.Move, chess.Move] | None:
    """Find a move and a reply that together produce this placement (a very fast bot)."""
    for first in board.legal_moves:
        after = board.copy(stack=False)
        after.push(first)
        reply = find_move_for_placement(after, placement_fen)
        if reply is not None:
            return first, reply
    return None


def repair_turn(board: chess.Board) -> None:
    """The side that just gave check cannot be the one to move (Stockfish crashes on that)."""
    if board.status() & chess.STATUS_OPPOSITE_CHECK:
        board.turn = not board.turn


def is_drawn_by_rule(game: chess.Board) -> bool:
    """Draws chess.com declares by itself, which python-chess only lets players claim."""
    return game.is_repetition(3) or game.is_fifty_moves()


def explain_change(game: chess.Board, fen: str) -> tuple[chess.Board, chess.Move] | None:
    """(corrected game, move) when the last move, or the assumed side to move, was wrong."""
    if game.move_stack:                      # hovered over a legal square, dropped elsewhere
        before = game.copy()
        last = before.pop()
        mv = find_move_for_placement(before, fen)
        return (before, mv) if mv is not None and mv.from_square == last.from_square else None
    other = game.copy()                      # joined mid-game and guessed the wrong side
    other.turn = not other.turn
    other.ep_square = None
    mv = find_move_for_placement(other, fen) if other.is_valid() else None
    return (other, mv) if mv is not None else None


def is_piece_in_hand(tracked: chess.Board, seen: chess.Board) -> bool:
    """True when the screen looks like the tracked position with one piece lifted.

    One square has lost its piece and any other difference sits under the floating
    piece, which can disturb at most a 2x2 block of squares.  Callers must first
    rule out positions explained by a real move.
    """
    before, now = tracked.piece_map(), seen.piece_map()
    changed = [sq for sq in chess.SQUARES if before.get(sq) != now.get(sq)]
    if not changed or len(changed) > 5:
        return False
    for origin in changed:
        if origin not in before or origin in now:
            continue
        rest = [sq for sq in changed if sq != origin]
        if not rest:
            return True
        files = [chess.square_file(sq) for sq in rest]
        ranks = [chess.square_rank(sq) for sq in rest]
        if max(files) - min(files) <= 1 and max(ranks) - min(ranks) <= 1:
            return True
    return False


def rewind_to(game: chess.Board, placement_fen: str) -> chess.Board | None:
    """The tracked game one or two plies back, if that is what the screen shows.

    Covers take-backs, and a piece that hovered over a legal square (which looks
    like a played move) before being put back.
    """
    earlier = game.copy()
    for _ in range(min(2, len(earlier.move_stack))):
        earlier.pop()
        if earlier.board_fen() == placement_fen:
            return earlier
    return None


def white_win_share(line: EngineLine, side_to_move: chess.Color) -> float:
    """Evaluation as White's expected score (0..1) for the evaluation bar."""
    if line.mate is not None:
        mover = 1.0 if line.mate > 0 else 0.0
    else:
        mover = 1.0 / (1.0 + 10.0 ** (-(line.score_cp or 0) / 400.0))
    return mover if side_to_move == chess.WHITE else 1.0 - mover


def result_text(game: chess.Board) -> str:
    outcome = game.outcome(claim_draw=False)
    if outcome is None:
        if is_drawn_by_rule(game):
            reason = "Threefold Repetition" if game.is_repetition(3) else "Fifty Moves"
            return f"Game over - {reason} (1/2-1/2, Draw)"
        return "Game over"
    term = str(outcome.termination).split(".")[-1].replace("_", " ").title()
    res = outcome.result()
    if res == "1-0":
        winner = "White wins"
    elif res == "0-1":
        winner = "Black wins"
    else:
        winner = "Draw"
    return f"Game over - {term} ({res}, {winner})"


def describe_analysis(board: chess.Board, analysis: Analysis, max_lines: int = 3) -> str:
    """Human-readable analysis summary with move-quality labels."""
    qualities = classify_move_quality(board, analysis.lines)
    parts: list[str] = []
    for line, q in zip(analysis.lines[:max_lines], qualities[:max_lines]):
        san = pv_to_san(board, line.moves, 8)
        parts.append(f"{q.label} {format_score(line)} {san}".strip())
    return f"depth {analysis.depth} | " + "  ||  ".join(parts)


def move_in_words(board: chess.Board, move: chess.Move) -> str:
    """"Nf3" as "knight to f3", for people who do not read chess notation."""
    if board.is_castling(move):
        return f"castle {'kingside' if chess.square_file(move.to_square) > 4 else 'queenside'}"
    verb = "takes on" if board.is_capture(move) else "to"
    text = f"{chess.piece_name(board.piece_type_at(move.from_square))} {verb} {chess.square_name(move.to_square)}"
    return text + (f", becomes a {chess.piece_name(move.promotion)}" if move.promotion else "")


def build_overlay_state(
    board: chess.Board,
    analysis: Analysis,
    cfg: AppConfig,
    our_color: str,
    rev: int = 0,
    final: bool = True,
) -> dict:
    """Convert engine analysis into quality-coloured arrows.

    Candidate arrows (group 0) are labelled with chess.com-style qualities
    (Brilliant / Great / Best / Excellent / Good) and coloured with the matching
    palette.  Only positive-quality moves are suggested.  The best line's
    continuation is drawn as dashed reply/plan arrows (groups 1..N).
    """
    qualities = classify_move_quality(board, analysis.lines)
    arrows: list[dict] = []
    lines: list[dict] = []
    legal = set(board.legal_moves)
    limit = max(1, min(int(cfg.show_top_n), len(analysis.lines)))
    shown = 0
    for idx in range(limit):
        line = analysis.lines[idx]
        q = qualities[idx]
        if not line.moves:
            continue
        mv = line.moves[0]
        if mv not in legal:
            continue
        if q.label not in POSITIVE_QUALITIES:
            # Lines are best-first, so once a line is below "Good" every
            # later line is too: never advertise worse moves.
            break
        is_best = shown == 0
        try:
            san = board.san(mv)
        except Exception:
            san = mv.uci()
        arrows.append(
            {
                "from": mv.from_square,
                "to": mv.to_square,
                "color": q.color,
                "width": 1.0 if is_best else 0.80,
                "dashed": False,
                "label": q.label,
                "quality": q.label,
                "kind": "best" if is_best else "alt",
                "group": 0,
                "loss": round(float(q.loss), 2),
                "sacrifice": bool(q.sacrifice),
                "san": san,
            }
        )
        lines.append(
            {
                "san": san,
                "quality": q.label,
                "color": q.color,
                "eval": format_score(line),
                "pv": pv_to_san(board, line.moves, 8),
            }
        )
        shown += 1

    best_line = analysis.lines[0]
    cont_plies = max(0, int(cfg.show_pv_plies))
    for j in range(1, min(len(best_line.moves), cont_plies + 1)):
        mv = best_line.moves[j]
        opponent_reply = (j % 2) == 1
        arrows.append(
            {
                "from": mv.from_square,
                "to": mv.to_square,
                "color": REPLY_COLOR if opponent_reply else CONTINUATION_COLOR,
                "width": 0.70,
                "dashed": True,
                "label": str(j + 1),
                "kind": "reply" if opponent_reply else "plan",
                "group": j,
            }
        )

    eval_text = format_score(best_line)
    parts = explain_parts(board, analysis.lines, (board.turn == chess.WHITE) == (our_color == COLOR_WHITE), final)
    best_move = best_line.moves[0] if best_line.moves and best_line.moves[0] in legal else None
    pv_san = pv_to_san(board, best_line.moves, max(2, min(10, 1 + cont_plies)))
    best_quality = qualities[0].label if qualities else "Best"
    return {
        "rev": int(rev),
        "arrows": arrows,
        "eval": eval_text,
        "pv": pv_san,
        "chip": bool(cfg.show_eval_chip),
        "opacity": float(cfg.arrow_opacity),
        "depth": int(analysis.depth),
        "best_quality": best_quality,
        "best_piece": board.piece_type_at(best_move.from_square) if best_move else None,
        "best_words": move_in_words(board, best_move) if best_move else "",
        "lines": lines,
        "explain": "\n".join(filter(None, parts)),
        "explain_parts": parts,
        "turn": COLOR_WHITE if board.turn == chess.WHITE else COLOR_BLACK,
        "white_share": white_win_share(best_line, board.turn),
        "key": board.fen(),
        "color": our_color,
    }


# --- worker ---------------------------------------------------------------

class PlayWorker(threading.Thread):
    """Tracks and optionally plays our side of a bot game. One instance per Start."""

    def __init__(
        self,
        bridge,
        store,
        source=None,
        vision: BoardVision | None = None,
    ):
        super().__init__(daemon=True, name="PocketGMWorker")
        self.bridge = bridge
        self.store = store
        self._source = source
        self._owns_source = False
        if vision is None:
            data_dir = getattr(store, "data_dir", None)
            vision = BoardVision(learned_path=data_dir / LEARNED_FILE if data_dir else None)
        self.vision = vision

        self._stop_evt = threading.Event()
        self._pause_evt = threading.Event()
        self._pause_reason = "Paused"
        self._state_lock = threading.Lock()
        self._overlay_rev = 0
        self._last_status: str | None = None
        self._last_error_log: str | None = None
        self._current_overlay: dict | None = None
        self.engine: StockfishEngine | None = None

        self.binding: BoardBinding | None = None
        self.our_color_name: str = COLOR_WHITE
        self.our_color: chess.Color = chess.WHITE
        self.game = chess.Board()
        self.finished_game = False
        self.analysis: Analysis | None = None
        self.analyzed_fen: str | None = None
        self.analyzed_turn: chess.Color | None = None
        self.stable_fen: str | None = None
        self.stable_count = 0
        self._bad_frames = 0
        self._engine_failures = 0
        self._turn_guessed = False
        self._locate_misses = 0
        self._last_crop: np.ndarray | None = None
        self._last_rec: Recognition | None = None
        self.analyzed_settings: tuple | None = None
        self._in_hand_since: float | None = None
        self._covered = False
        self._hand_cache: tuple[str, str, bool] | None = None

    # --- control (UI thread) ---
    def stop(self) -> None:
        self._stop_evt.set()

    def pause(self, reason: str = "Paused") -> None:
        if not self._pause_evt.is_set():
            self._pause_reason = reason
            self._pause_evt.set()
            self.bridge.paused.emit(True)

    def resume(self) -> None:
        if self._pause_evt.is_set():
            self._pause_reason = "Paused"
            self._last_status = None        # the window now says "Resuming...": report again
            self._pause_evt.clear()
            self.bridge.paused.emit(False)

    def is_paused(self) -> bool:
        return self._pause_evt.is_set()

    def is_stopping(self) -> bool:
        return self._stop_evt.is_set()

    @property
    def rect(self) -> BoardRect | None:
        return self.binding.screen if self.binding is not None else None

    # --- signals/status helpers (worker thread) ---
    def _cfg(self) -> AppConfig:
        return self.store.snapshot()

    def _emit_status(self, text: str) -> None:
        with self._state_lock:
            if text == self._last_status:
                return
            self._last_status = text
        self.bridge.status.emit(text)

    def _log(self, text: str) -> None:
        self.bridge.log.emit(text)

    def _log_error_once(self, text: str) -> None:
        if text != self._last_error_log:
            self._last_error_log = text
            self._log(text)

    def _emit_overlay(self, state: dict | None) -> None:
        if not state:
            self._current_overlay = None
            self.bridge.overlay.emit({})
            return
        if self.binding is None:
            return
        self._overlay_rev += 1
        full = dict(state)
        # The state may be older than the latest settings.
        cfg = self._cfg()
        full["opacity"], full["chip"] = float(cfg.arrow_opacity), bool(cfg.show_eval_chip)
        full["rev"] = self._overlay_rev
        full["board"] = self.binding.screen.as_list()
        full["color"] = self.our_color_name
        # In screen-capture mode arrows drawn on the board would be captured too and
        # break recognition, so they are shown in the app's live view only.  The same
        # goes for a covered board: arrows must not float over another window.
        full["on_board"] = self.binding.kind == "window" and not self._covered
        if self.binding.kind != "window":
            full["hidden_reason"] = "Arrows only shown here: the game window could not be read directly"
        elif self._covered:
            full["hidden_reason"] = "Arrows hidden on the board: another window is covering it"
        self._current_overlay = dict(state)
        self.bridge.overlay.emit(full)

    def _reset_turn_state(self) -> None:
        self.analysis = None
        self.analyzed_fen = None
        self.analyzed_turn = None

    def _fault(self, reason: str) -> None:
        if not self._pause_evt.is_set():
            self._pause_reason = reason
            self._pause_evt.set()
            self.bridge.paused.emit(True)
        self._emit_status(reason)
        self._log(reason)

    def _drop_binding(self, reason: str | None = None) -> None:
        if self.binding is not None and reason:
            self._log(reason)
        self.binding = None
        self._bad_frames = 0
        self.stable_fen = None
        self.stable_count = 0
        self._last_crop = None
        self._last_rec = None
        self._reset_turn_state()
        self._emit_overlay(None)
        self.bridge.frame.emit(None)

    # --- board location & capture ---
    def _ensure_binding(self) -> bool:
        binding = self.binding
        if binding is None:
            return False
        if binding.kind != "window":
            return True
        rect = self._source.window_rect(binding.hwnd)
        if rect is None:
            self._drop_binding("Capture window closed or minimized - searching again...")
            return False
        if binding.win_size is not None and (rect.w, rect.h) != binding.win_size:
            self._drop_binding("Capture window resized - locating the board again...")
            return False
        if binding.win_origin is not None and (rect.x, rect.y) != binding.win_origin:
            dx = rect.x - binding.win_origin[0]
            dy = rect.y - binding.win_origin[1]
            binding.screen = BoardRect(
                binding.screen.x + dx, binding.screen.y + dy, binding.screen.w, binding.screen.h
            )
            binding.win_origin = (rect.x, rect.y)
            if self._current_overlay is not None:
                self._emit_overlay(self._current_overlay)
        covered = self._source.is_covered(binding.hwnd, binding.screen)
        if covered != self._covered:
            self._covered = covered
            if self._current_overlay is not None:
                self._emit_overlay(self._current_overlay)
        return True

    def _find_board(
        self,
        img: np.ndarray,
        img_rect: BoardRect,
        kind: str,
        hwnd: int | None = None,
    ) -> tuple[BoardBinding, Recognition, np.ndarray] | None:
        if img is None or img.size == 0:
            return None
        try:
            candidates = locate_boards(img, max_candidates=LOCATE_CANDIDATES)
        except Exception:
            return None
        for cand in candidates:
            r = cand.rect
            crop = img[r.y:r.y + r.h, r.x:r.x + r.w]
            if crop.shape[0] != r.h or crop.shape[1] != r.w:
                continue
            try:
                rec = self.vision.recognise(crop) if self.vision.library.sets else None
                if rec is None or not rec.plausible:
                    # Unknown pieces: a new game shows what each one looks like.
                    rec = self.vision.learn(crop)
                    if rec is not None:
                        self._log("Learned your chess pieces from the starting position.")
            except Exception:
                continue
            if rec is None or not rec.plausible:
                continue
            screen = BoardRect(img_rect.x + r.x, img_rect.y + r.y, r.w, r.h)
            binding = BoardBinding(
                screen=screen,
                kind=kind,
                hwnd=int(hwnd) if hwnd is not None else None,
                local=r if kind == "window" else None,
                win_origin=(img_rect.x, img_rect.y) if kind == "window" else None,
                win_size=(img_rect.w, img_rect.h) if kind == "window" else None,
                contrast=float(cand.contrast),
                piece_set=rec.piece_set,
                orientation=rec.orientation,
                mean_iou=float(rec.mean_iou),
                piece_count=rec.piece_count,
            )
            return binding, rec, crop
        return None

    def _accept_binding(
        self,
        binding: BoardBinding,
        rec: Recognition,
        via: str,
        crop: np.ndarray | None = None,
    ) -> None:
        tracked = self.game
        if rec.placement_fen != tracked.board_fen() and crop is not None:
            # Sparse endgames can look upside down: try the side we already know.
            again = self.vision.recognise(crop, orientation=self.our_color_name)
            if again.placement_fen == tracked.board_fen():
                rec, binding.orientation = again, self.our_color_name
        self.binding = binding
        self.our_color_name = binding.orientation
        self.our_color = chess.WHITE if binding.orientation == COLOR_WHITE else chess.BLACK
        if rec.placement_fen == tracked.board_fen():
            turn_source = "same game"        # keep castling rights, en passant and history
        else:
            self.game, turn_source = board_from_recognition(rec, binding.orientation, crop)
            self._turn_guessed = not turn_source
            repair_turn(self.game)
        self.finished_game = False
        self._bad_frames = 0
        self.stable_fen = None
        self.stable_count = 0
        self._reset_turn_state()
        self._last_crop = None
        self._last_rec = None
        if crop is not None:
            self.bridge.frame.emit(np.ascontiguousarray(crop).copy())
        side = "White" if self.our_color == chess.WHITE else "Black"
        to_move = "White" if self.game.turn == chess.WHITE else "Black"
        source_note = f" ({turn_source})" if turn_source not in ("", "standard start", "same game") else ""
        geo = binding.screen
        self._log(
            f"Board found: {geo.w}x{geo.h} at ({geo.x}, {geo.y}) via {via}; "
            f"{side} at the bottom, piece set '{binding.piece_set}', {binding.piece_count} pieces, "
            f"match {binding.mean_iou:.2f}; {to_move} to move{source_note}."
        )
        self._emit_status(f"Board found - {side} at the bottom, {to_move} to move ({geo.w}x{geo.h}).")

    def _locate(self) -> bool:
        src = self._source
        try:
            windows = list(src.enumerate_windows())
        except Exception:
            windows = []
        chess_wins = [w for w in windows if "chess" in (w.title or "").lower()]
        chess_ids = {id(w) for w in chess_wins}
        other_wins = [w for w in windows if id(w) not in chess_ids]
        probes = []
        if chess_wins and not self.vision.library.sets:
            other_wins = []     # nothing learned yet: be quick, the first bot move ends the chance
        for group, cap in ((chess_wins, MAX_CHESS_WINDOWS), (other_wins, MAX_OTHER_WINDOWS)):
            taken = 0
            for w in group:
                if taken >= cap:
                    break
                if w.rect.w < 260 or w.rect.h < 260:
                    continue
                probes.append(w)
                taken += 1
        for w in probes:
            if self._stop_evt.is_set() or self._pause_evt.is_set():
                return False
            try:
                cap = src.capture_window(w.hwnd)
            except Exception:
                cap = None
            if not cap:
                continue
            img, wrect = cap
            found = self._find_board(img, wrect, "window", w.hwnd)
            if found is not None:
                binding, rec, crop = found
                self._accept_binding(binding, rec, via=f"window '{w.title[:44]}'", crop=crop)
                return True

        # Visible desktop fallback.
        if self._stop_evt.is_set() or self._pause_evt.is_set():
            return False
        try:
            vrect = src.virtual_rect()
            img = src.grab_virtual()
        except Exception as exc:
            self._log_error_once(f"Screen capture error: {exc}")
            return False
        found = self._find_board(img, vrect, "screen", None)
        if found is not None:
            binding, rec, crop = found
            self._accept_binding(binding, rec, via="screen capture", crop=crop)
            return True
        return False

    def _grab_crop(self) -> np.ndarray:
        binding = self.binding
        if binding is None:
            raise BoardLost("no board located")
        src = self._source
        if binding.kind == "window":
            try:
                cap = src.capture_window(binding.hwnd)
            except Exception:
                cap = None
            if not cap:
                raise BoardLost("window capture failed")
            img, wrect = cap
            if binding.win_size is not None and (wrect.w, wrect.h) != binding.win_size:
                raise BoardLost("window resized")
            if binding.win_origin is not None and (wrect.x, wrect.y) != binding.win_origin:
                binding.win_origin = (wrect.x, wrect.y)
                if binding.local is not None:
                    binding.screen = BoardRect(
                        wrect.x + binding.local.x,
                        wrect.y + binding.local.y,
                        binding.local.w,
                        binding.local.h,
                    )
                if self._current_overlay is not None:
                    self._emit_overlay(self._current_overlay)
            r = binding.local
            if r is None:
                raise BoardLost("no local board rect")
            crop = img[r.y:r.y + r.h, r.x:r.x + r.w]
            if crop.shape[0] != r.h or crop.shape[1] != r.w:
                raise BoardLost("board outside captured window")
            return np.ascontiguousarray(crop)
        try:
            crop = src.grab_rect(binding.screen)
        except Exception as exc:
            raise BoardLost(f"screen grab failed: {exc}") from exc
        if crop is None or crop.shape[0] != binding.screen.h or crop.shape[1] != binding.screen.w:
            raise BoardLost("screen crop size mismatch")
        return np.ascontiguousarray(crop)

    def _detect(self) -> Recognition:
        if not self._ensure_binding():
            raise BoardLost("board binding lost")
        crop = self._grab_crop()
        if self._last_rec is not None and np.array_equal(crop, self._last_crop):
            return self._last_rec  # same picture: no need to read the pieces again
        self._last_crop = crop
        self._last_rec = None
        self.bridge.frame.emit(crop.copy())
        rec = self.vision.recognise(crop, orientation=self.our_color_name)
        toward_us = rec.orientation_vote if self.our_color == chess.WHITE else -rec.orientation_vote
        if rec.plausible and toward_us <= -12:
            raise BoardLost("the board was turned around")
        self._last_rec = rec
        return rec

    def _only_marked(self, rec: Recognition) -> bool:
        """The tracked position with a capture ring drawn round a piece or two."""
        before, now = self.game.piece_map(), rec.board.piece_map()
        changed = [sq for sq in chess.SQUARES if before.get(sq) != now.get(sq)]
        return 0 < len(changed) <= 2 and all(sq in before and sq in now for sq in changed)

    def _piece_in_hand(self, rec: Recognition) -> bool:
        """A piece is being dragged: the screen differs, but not through a move."""
        fen = rec.placement_fen
        here = self.game.fen()
        if self._hand_cache is None or self._hand_cache[:2] != (here, fen):
            held = (
                is_piece_in_hand(self.game, rec.board)
                and find_move_for_placement(self.game, fen) is None
                and rewind_to(self.game, fen) is None
                and find_two_ply(self.game, fen) is None
                and explain_change(self.game, fen) is None
            )
            self._hand_cache = (here, fen, held)
        return self._hand_cache[2]

    # --- game tracking -------------------------------------------------
    def _finish_game(self) -> None:
        if self.finished_game:
            return
        self.finished_game = True
        self._reset_turn_state()
        self._emit_overlay(None)
        text = result_text(self.game)
        self._log(f"{text}. Waiting for a new game or position change...")
        self._emit_status(text + " - waiting for a new game or position change.")

    def _apply_played_move(self, mv: chess.Move, fen: str, cfg: AppConfig) -> None:
        """Advance the tracked game after one legal move appeared on screen."""
        mover = self.game.turn
        try:
            san = self.game.san(mv)
        except Exception:
            san = mv.uci()
        self.game.push(mv)
        self._turn_guessed = False
        self._reset_turn_state()
        self._emit_overlay(None)
        self.stable_fen = fen
        self.stable_count = STABLE_FRAMES
        if mover == self.our_color:
            self._log(f"Move played: {san}")
        else:
            self._log(f"Bot: {san}")
        if self.game.is_game_over() or is_drawn_by_rule(self.game):
            self._finish_game()

    def _resync_to(self, rec: Recognition, fen: str) -> None:
        """Adopt an arbitrary new position (new game, undo, jump) as the live board."""
        binding = self.binding
        fallback = binding.orientation if binding is not None else self.our_color_name
        self.game, turn_source = board_from_recognition(rec, fallback, self._last_crop)
        self._turn_guessed = not turn_source
        repair_turn(self.game)
        self.finished_game = False
        self._reset_turn_state()
        self._emit_overlay(None)
        self.stable_fen = fen
        self.stable_count = RESYNC_STABLE_FRAMES
        side = "White" if self.game.turn == chess.WHITE else "Black"
        note = f" ({turn_source})" if turn_source else ""
        self._log(f"Board re-synced: {side} to move{note}.")
        self._emit_status(f"Board re-synced - {side} to move - analyzing...")

    # --- live analysis -------------------------------------------------
    @staticmethod
    def _search_settings(cfg: AppConfig) -> tuple:
        return (cfg.depth, cfg.analysis_budget, cfg.show_top_n, cfg.show_pv_plies)

    def _analyse_live(self, cfg: AppConfig, fen: str) -> Analysis | None:
        """Search the tracked position while still watching the board.

        Arrows appear after a fraction of a second and are refined as the search
        deepens.  Returns None when the search was abandoned because the board or
        the settings changed (or on pause/stop); stale arrows are then cleared.
        """
        side = "White" if self.game.turn == chess.WHITE else "Black"
        settings = self._search_settings(cfg)
        self._emit_status(f"Calculating ({side} to move)...")
        search = self.engine.search(self.game, cfg, self.game.turn)
        started = time.monotonic()
        last_emit: float | None = None
        shown: Analysis | None = None
        completed = False
        unclear = 0
        try:
            while True:
                search.poll()
                now = time.monotonic()
                latest = search.latest
                if search.done:
                    completed = True
                    break
                due = (
                    now - last_emit >= ARROW_UPDATE_SECONDS
                    if last_emit is not None
                    else latest is not None
                    and (latest.depth >= FIRST_ARROWS_DEPTH or now - started >= FIRST_ARROWS_SECONDS)
                )
                if due and latest is not None and latest is not shown:
                    shown, last_emit = latest, now
                    self._emit_overlay(build_overlay_state(self.game, latest, cfg, self.our_color_name, final=False))
                    self._emit_status(f"Calculating ({side} to move) - depth {latest.depth}...")
                if self._stop_evt.is_set() or self._pause_evt.is_set():
                    return None
                current = self._cfg()
                if self._search_settings(current) != settings:
                    return None
                try:
                    rec = self._detect()
                except BoardLost:
                    raise  # handled by the main loop
                except Exception as exc:
                    self._log_error_once(f"Capture/recognition error: {exc}")
                    self._stop_evt.wait(0.05)
                    continue  # one bad frame must not end the search
                unclear = 0 if rec.plausible or self._piece_in_hand(rec) or self._only_marked(rec) else unclear + 1
                if unclear >= BAD_FRAMES_RELOCATE:      # another tab or page is showing
                    self._emit_overlay(None)
                    return None
                if (
                    rec.plausible
                    and rec.placement_fen != fen
                    and not self._piece_in_hand(rec)
                ):
                    self._emit_overlay(None)
                    self.stable_fen = rec.placement_fen
                    self.stable_count = 1
                    return None
                self._stop_evt.wait(0.03)
        finally:
            if not completed:
                search.stop()
        if search.latest is None:
            raise RuntimeError("engine returned no move")
        self._emit_overlay(build_overlay_state(self.game, search.latest, cfg, self.our_color_name))
        return search.latest

    # --- main loop ---
    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # never let the worker die silently
            self._log(f"Worker error: {exc}")
            self._log(traceback.format_exc(limit=4))
            self._emit_status(f"Error: {exc}")
        finally:
            self._emit_overlay(None)
            if self.engine is not None:
                try:
                    self.engine.close()
                except Exception:
                    pass
                self.engine = None
            if self._source is not None and hasattr(self._source, "close"):
                try:
                    self._source.close()
                except Exception:
                    pass
            self._source = None
            try:
                self.bridge.finished.emit()
            except Exception:
                pass

    def _run(self) -> None:
        cfg = self._cfg()
        if hasattr(self.store, "resolve_engine"):
            engine_path = self.store.resolve_engine()
        else:
            engine_path = cfg.engine_path
        self.engine = StockfishEngine(engine_path)

        if callable(self._source):
            self._source = self._source()
            self._owns_source = True
        if self._source is None:
            self._source = DesktopCapture()
            self._owns_source = True

        self._log(
            "Engine ready. Live analyzer looking for the chess board "
            "(window capture first, screen fallback)..."
        )
        self._emit_status("Looking for the chess board...")

        was_paused = False
        while not self._stop_evt.is_set():
            if self._pause_evt.is_set():
                if not was_paused:
                    was_paused = True
                    self._emit_overlay(None)
                    self._reset_turn_state()
                    self.stable_fen = None
                    self.stable_count = 0
                self._emit_status(self._pause_reason)
                self._stop_evt.wait(0.10)
                continue
            if was_paused:
                was_paused = False
                self.stable_fen = None
                self.stable_count = 0
                self._emit_status("Running - waiting for the board...")

            cfg = self._cfg()

            # 0) Locate the board when we do not have one bound.
            if self.binding is None:
                ok = False
                try:
                    ok = self._locate()
                except Exception as exc:
                    self._log_error_once(f"Board search error: {exc}")
                if not ok:
                    self._locate_misses += 1
                    looking = LOOKING_HINT if self._locate_misses >= LOOKING_HINT_AFTER else LOOKING
                    self._emit_status(looking if self.vision.library.sets else FIRST_TIME)
                    self._stop_evt.wait(LOOK_RETRY_SECONDS)
                    continue
                self._last_error_log = None
                self._locate_misses = 0

            # 1) Capture + recognise + require consecutive identical frames.
            try:
                rec = self._detect()
            except BoardLost as exc:
                self._drop_binding(f"Lost the board view ({exc}) - searching again...")
                self._emit_status("Looking for the chess board...")
                self._stop_evt.wait(0.15)
                continue
            except Exception as exc:
                self._log_error_once(f"Capture/recognition error: {exc}")
                self._emit_status(f"Capture/recognition error: {exc}")
                self._stop_evt.wait(0.25)
                continue
            self._last_error_log = None

            # A piece being dragged is neither a new position nor a lost board.
            if not self.finished_game and self._piece_in_hand(rec):
                now = time.monotonic()
                if self._in_hand_since is None:
                    self._in_hand_since = now
                if now - self._in_hand_since < PIECE_IN_HAND_SECONDS:
                    self._bad_frames = 0
                    self.stable_fen = None
                    self.stable_count = 0
                    self._stop_evt.wait(0.05)
                    continue
            else:
                self._in_hand_since = None

            if not rec.plausible and self._only_marked(rec):
                self._stop_evt.wait(0.10)
                continue
            if not rec.plausible:
                self._bad_frames += 1
                if self._bad_frames == 1:
                    self._emit_status("Board view unclear - verifying...")
                if self._bad_frames >= BAD_FRAMES_RELOCATE:
                    self._drop_binding("Board not recognised - searching for it again...")
                    self._emit_status("Looking for the chess board...")
                self._stop_evt.wait(0.10)
                continue
            self._bad_frames = 0

            fen = rec.placement_fen
            if fen != self.stable_fen:
                self.stable_fen = fen
                self.stable_count = 1
                self._stop_evt.wait(0.06)
                continue
            self.stable_count += 1
            if self.stable_count < STABLE_FRAMES:
                self._stop_evt.wait(0.06)
                continue

            # 2) A stable board different from the tracked position.
            if fen != self.game.board_fen():
                mv = None if self.finished_game else find_move_for_placement(self.game, fen)
                if mv is not None:
                    self._apply_played_move(mv, fen, cfg)
                    continue
                fixed = None if self.finished_game else explain_change(self.game, fen)
                if fixed is not None:
                    self.game = fixed[0]
                    self._apply_played_move(fixed[1], fen, cfg)
                    continue
                pair = None
                # Two moves taken back can look like two new ones.
                if not self.finished_game and (rewind_to(self.game, fen) is None):
                    pair = find_two_ply(self.game, fen)
                if pair is not None:
                    self._apply_played_move(pair[0], fen, cfg)
                    self._apply_played_move(pair[1], fen, cfg)
                    continue
                earlier = rewind_to(self.game, fen)
                if earlier is not None:
                    self.game = earlier
                    self.finished_game = False
                    self._reset_turn_state()
                    self._emit_overlay(None)
                    self._log("Move taken back.")
                    continue
                # Live analyzer: accept the new position once it is clearly stable
                # (new game, undo, a different position on screen, mid-game start).
                if self.stable_count < RESYNC_STABLE_FRAMES:
                    self._stop_evt.wait(0.06)
                    continue
                self._resync_to(rec, fen)
                continue

            # 3) Game over: show the result and wait for the next position.
            if self.game.is_game_over() or is_drawn_by_rule(self.game):
                self._finish_game()
                self._stop_evt.wait(0.20)
                continue

            # 5) Live analysis: analyse the position on screen once per
            #    (placement, side to move) - whichever colour is to move.
            if (
                self.analyzed_fen != fen
                or self.analyzed_turn != self.game.turn
                or self.analyzed_settings != self._search_settings(cfg)
                or self.analysis is None
            ):
                try:
                    analysis = self._analyse_live(cfg, fen)
                except BoardLost as exc:
                    self._drop_binding(f"Lost the board view ({exc}) - searching again...")
                    continue
                except Exception as exc:
                    path = self.engine.path
                    self.engine.close()
                    try:
                        self.engine = StockfishEngine(path)
                    except Exception as again:
                        self._fault(f"Engine error: {again}")
                        continue
                    self._engine_failures += 1
                    if self._engine_failures >= 2:
                        self._engine_failures = 0
                        self._fault(f"Engine error: {exc}")
                    else:
                        self._log(f"Stockfish stopped ({exc}); restarted it.")
                    continue
                self._engine_failures = 0
                if analysis is None:
                    continue
                self.analyzed_settings = self._search_settings(cfg)
                self.analysis = analysis
                self.analyzed_fen = fen
                self.analyzed_turn = self.game.turn
                self._log("Analysis: " + describe_analysis(self.game, analysis))
                if self._pause_evt.is_set():
                    continue

            qualities = classify_move_quality(self.game, self.analysis.lines)
            best_q = qualities[0].label if qualities else "Best"
            best = self.analysis.lines[0]

            side = "White" if self.game.turn == chess.WHITE else "Black"
            self._emit_status(
                f"Analysis ready ({side} to move): {best_q} {format_score(best)} "
                f"{pv_to_san(self.game, best.moves, 6)}".strip()
            )
            self._stop_evt.wait(0.10)
