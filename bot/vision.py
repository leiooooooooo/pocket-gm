"""Piece recognition from board screenshots using built-in piece-set templates.

Every square is turned into a foreground silhouette: the square's own colour is
estimated from its four corners and pixels that differ from it (Lab distance)
are foreground.  The mask is compared against the silhouettes of many built-in
chess.com piece sets by IoU; the set with the best average match on the
occupied squares decides the shape of each piece.  White vs black is then
decided by comparing the square's grey pattern with both colour variants of
that piece.

Foreground thresholds are evaluated as a small series per square (low threshold
for flat, low-contrast themes; higher thresholds for wood-grain textures); the
threshold that yields the best silhouette match wins for each square.

Orientation ("which colour sits at the bottom of the board") is inferred from
the position itself: home-rank pieces and pawn direction vote for one side.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import chess
import cv2
import numpy as np
from PIL import Image

from .config import COLOR_BLACK, COLOR_WHITE, BoardRect

PIECES_DIR = Path(__file__).resolve().parent / "assets" / "pieces"
PIECE_CODES = tuple("PNBRQK")
SHAPES = "PNBRQK"
TEMPLATE_SIZE = 64
_CROP_OFFSET = 8  # (80 - 64) // 2

INSET_FRAC = 0.10
CORNER_PATCH_FRAC = 0.10

# Foreground Lab-distance thresholds tried on every square, smallest first.
THRESHOLDS: tuple[float, ...] = (6.0, 10.0, 14.0, 18.0)

OCCUPIED_AREA = 220        # foreground pixels (of 4096) needed for a piece square
OCCUPIED_IOU = 0.50        # silhouette IoU needed to accept a square as a piece
LOW_PIECE_IOU = 0.80       # silhouette IoU below this = low confidence
MIN_WEAK_CONTRAST = 40.0   # Lab contrast a weak silhouette match needs (wood grain stays below ~25)
LOW_SHAPE_MARGIN = 0.05    # gap to the second-best silhouette
LOW_COLOR_MARGIN = 8.0     # |mad_white - mad_black| below this = low confidence
MIN_PLAUSIBLE_IOU = 0.70   # mean silhouette IoU a plausible board must reach
# Learned templates fit their own piece set at 0.91 or better, and any other set at 0.84
# or worse, so a board with different pieces is rejected instead of misread.
LEARNED_PREFIX = "learned"
MIN_LEARNED_IOU = 0.87

_KERNEL3 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


def _fill_holes(mask_u8: np.ndarray) -> np.ndarray:
    """Fill enclosed zero regions of a 0/255 uint8 mask."""
    h, w = mask_u8.shape
    ff = np.zeros((h + 2, w + 2), np.uint8)
    ff[1:-1, 1:-1] = mask_u8
    fill = ff.copy()
    cv2.floodFill(fill, np.zeros((h + 4, w + 4), np.uint8), (0, 0), 255)
    holes = cv2.bitwise_not(fill)
    out = cv2.bitwise_or(ff, holes)
    return out[1:-1, 1:-1]


@dataclass
class PieceSet:
    name: str
    shape_masks: np.ndarray      # (6, 4096) float32 silhouette templates for IoU
    shape_areas: np.ndarray      # (6,) float32
    white_gray: np.ndarray       # (6, 64, 64) float32
    white_mask: np.ndarray       # (6, 64, 64) bool
    black_gray: np.ndarray       # (6, 64, 64) float32
    black_mask: np.ndarray       # (6, 64, 64) bool


def _load_rgba_inner(path: Path) -> np.ndarray:
    im = Image.open(path).convert("RGBA").resize((80, 80), Image.LANCZOS)
    arr = np.array(im)
    return arr[_CROP_OFFSET:_CROP_OFFSET + TEMPLATE_SIZE, _CROP_OFFSET:_CROP_OFFSET + TEMPLATE_SIZE]


def _shape_mask(inner: np.ndarray) -> np.ndarray:
    mask = (inner[:, :, 3] > 70).astype(np.uint8) * 255
    mask = _fill_holes(mask)
    return mask > 127


def _color_template(inner: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gray = cv2.cvtColor(inner[:, :, :3], cv2.COLOR_RGB2GRAY).astype(np.float32)
    opaque = inner[:, :, 3] > 140
    eroded = cv2.erode(opaque.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
    if int(eroded.sum()) < 200:
        eroded = opaque
    if int(eroded.sum()) == 0:
        eroded = np.ones_like(opaque, dtype=bool)
    return gray, eroded


class TemplateLibrary:
    """Known piece sets: PNGs in ``bot/assets/pieces/<name>/`` (optional) and learned ones."""

    def __init__(self, directory: Path | None = None, names: list[str] | None = None):
        self.directory = Path(directory) if directory is not None else PIECES_DIR
        self.sets: dict[str, PieceSet] = {}
        found = sorted(p.name for p in self.directory.iterdir() if p.is_dir()) if self.directory.is_dir() else []
        for name in (found if names is None else names):
            piece_set = self._load_set(name)
            if piece_set is not None:
                self.sets[name] = piece_set
        self.names = sorted(self.sets)

    @classmethod
    def from_sets(cls, sets: list[PieceSet]) -> "TemplateLibrary":
        library = cls(names=[])
        for piece_set in sets:
            library.add(piece_set)
        return library

    def add(self, piece_set: PieceSet) -> None:
        self.sets[piece_set.name] = piece_set
        self.names = sorted(self.sets)

    def _load_set(self, name: str) -> PieceSet | None:
        folder = self.directory / name
        if not folder.is_dir():
            return None
        try:
            shape_masks: list[np.ndarray] = []
            white_gray: list[np.ndarray] = []
            white_mask: list[np.ndarray] = []
            black_gray: list[np.ndarray] = []
            black_mask: list[np.ndarray] = []
            for code in PIECE_CODES:
                w_inner = _load_rgba_inner(folder / f"w{code.lower()}.png")
                b_inner = _load_rgba_inner(folder / f"b{code.lower()}.png")
                shape_masks.append(_shape_mask(w_inner).ravel().astype(np.float32))
                wg, wm = _color_template(w_inner)
                bg, bm = _color_template(b_inner)
                white_gray.append(wg)
                white_mask.append(wm)
                black_gray.append(bg)
                black_mask.append(bm)
        except Exception:
            return None
        shape = np.stack(shape_masks).astype(np.float32)  # (6, 4096)
        return PieceSet(
            name=name,
            shape_masks=shape,
            shape_areas=shape.sum(axis=1).astype(np.float32),
            white_gray=np.stack(white_gray).astype(np.float32),
            white_mask=np.stack(white_mask),
            black_gray=np.stack(black_gray).astype(np.float32),
            black_mask=np.stack(black_mask),
        )


@lru_cache(maxsize=4)
def get_library(directory: str | None = None) -> TemplateLibrary:
    return TemplateLibrary(Path(directory) if directory else None)


@dataclass
class _CellBase:
    """Threshold-independent per-square inputs."""

    dist2: np.ndarray       # (h, w) squared Lab distance from the square colour
    inner_bgr: np.ndarray   # inner crop of the square (BGR)
    rgb: np.ndarray         # inner crop resized to 64x64 BGR
    inset_y: int
    inset_x: int

    @property
    def contrast(self) -> float:
        """How strongly the square's most distinct pixels differ from its colour."""
        h, w = self.dist2.shape
        inner = self.dist2[self.inset_y:h - self.inset_y, self.inset_x:w - self.inset_x]
        return float(np.sqrt(np.percentile(inner, 95)))


def _cell_base(cell_bgr: np.ndarray) -> _CellBase:
    h, w = cell_bgr.shape[:2]
    if h < 8 or w < 8:
        raise ValueError("board crop is too small")
    patch = max(3, int(round(min(h, w) * CORNER_PATCH_FRAC)))
    corners = np.concatenate(
        [
            cell_bgr[:patch, :patch].reshape(-1, 3),
            cell_bgr[:patch, -patch:].reshape(-1, 3),
            cell_bgr[-patch:, :patch].reshape(-1, 3),
            cell_bgr[-patch:, -patch:].reshape(-1, 3),
        ]
    )
    bg = np.median(corners, axis=0).astype(np.uint8)
    lab = cv2.cvtColor(cell_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    bg_lab = cv2.cvtColor(bg.reshape(1, 1, 3), cv2.COLOR_BGR2LAB).astype(np.float32).ravel()
    dist2 = ((lab - bg_lab) ** 2).sum(axis=2)

    iy = int(round(h * INSET_FRAC))
    ix = int(round(w * INSET_FRAC))
    inner = cell_bgr[iy:h - iy, ix:w - ix]
    if inner.size == 0 or inner.shape[0] < 8 or inner.shape[1] < 8:
        raise ValueError("board crop is too small")
    rgb = cv2.resize(np.ascontiguousarray(inner), (TEMPLATE_SIZE, TEMPLATE_SIZE), interpolation=cv2.INTER_AREA)
    return _CellBase(dist2=dist2, inner_bgr=inner, rgb=np.ascontiguousarray(rgb), inset_y=iy, inset_x=ix)


def _mask_for(base: _CellBase, threshold: float) -> np.ndarray:
    fg = (base.dist2 > threshold * threshold).astype(np.uint8) * 255
    inner = np.ascontiguousarray(fg[base.inset_y:base.dist2.shape[0] - base.inset_y, base.inset_x:base.dist2.shape[1] - base.inset_x])
    mask = cv2.resize(inner, (TEMPLATE_SIZE, TEMPLATE_SIZE), interpolation=cv2.INTER_AREA)
    mask = (mask > 100).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _KERNEL3)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _KERNEL3)
    mask = _fill_holes(mask)
    return mask > 127


def cell_features(cell_bgr: np.ndarray, threshold: float = 14.0) -> tuple[np.ndarray, np.ndarray]:
    """Return (foreground mask bool 64x64, inner BGR crop uint8 64x64x3)."""
    base = _cell_base(cell_bgr)
    return _mask_for(base, threshold), base.rgb


def cell_feature_series(
    cell_bgr: np.ndarray,
    thresholds: tuple[float, ...] = THRESHOLDS,
) -> tuple[list[np.ndarray], np.ndarray]:
    """Return ([mask bool 64x64 per threshold], inner BGR crop uint8 64x64x3)."""
    base = _cell_base(cell_bgr)
    return [_mask_for(base, t) for t in thresholds], base.rgb


@dataclass
class Recognition:
    """Everything read from one board crop."""

    placement_fen: str
    board: chess.Board
    symbols: dict[int, str | None]
    scores: dict[int, float]
    margins: dict[int, float]
    color_margins: dict[int, float]
    thresholds: dict[int, float]
    min_piece_score: float
    low_confidence: list[int]
    piece_set: str
    mean_iou: float
    orientation: str            # colour sitting at the bottom of the board image
    orientation_vote: float
    orientation_reason: str
    piece_count: int
    plausible: bool
    set_scores: dict[str, float] = field(default_factory=dict)

    @property
    def white_to_move(self) -> bool:
        return self.board.turn == chess.WHITE


@dataclass
class _Cell:
    row: int
    col: int
    masks: list[np.ndarray]     # per threshold (64, 64) bool
    rgb: np.ndarray             # (64, 64, 3) uint8 BGR
    contrast: float             # Lab contrast of the most distinct pixels


def _cell_bounds(size: int, index: int) -> tuple[int, int]:
    return int(round(index * size / 8.0)), int(round((index + 1) * size / 8.0))


def _split_board(board_bgr: np.ndarray, thresholds: tuple[float, ...]) -> list[_Cell]:
    h, w = board_bgr.shape[:2]
    cells: list[_Cell] = []
    for row in range(8):
        y0, y1 = _cell_bounds(h, row)
        for col in range(8):
            x0, x1 = _cell_bounds(w, col)
            base = _cell_base(board_bgr[y0:y1, x0:x1])
            masks = [_mask_for(base, t) for t in thresholds]
            cells.append(_Cell(row=row, col=col, masks=masks, rgb=base.rgb, contrast=base.contrast))
    return cells


def _orientation_vote(view: list[str | None]) -> tuple[float, str]:
    """Vote on which colour sits at the bottom of the image.

    Positive vote = White at bottom, negative = Black at bottom.
    view[i] is the symbol on view row i//8, column i%8 (row 0 = top).
    """
    home = 0   # white on the bottom two rows + black on the top two rows
    cross = 0  # white on top + black on bottom
    for i, sym in enumerate(view):
        if sym is None:
            continue
        row = i // 8
        bottom = row >= 6
        top = row <= 1
        if not (bottom or top):
            continue
        is_white = sym.isupper()
        if bottom:
            if is_white:
                home += 1
            else:
                cross += 1
        else:  # top
            if is_white:
                cross += 1
            else:
                home += 1
    home_vote = float(home - cross)

    white_rows = [i // 8 for i, s in enumerate(view) if s == "P"]
    black_rows = [i // 8 for i, s in enumerate(view) if s == "p"]
    pawn_vote = 0.0
    if white_rows and black_rows:
        pawn_vote = float(np.mean(white_rows) - np.mean(black_rows))

    vote = home_vote + 1.5 * pawn_vote
    if home_vote != 0.0 or pawn_vote != 0.0:
        reason = f"home ranks {home_vote:+.0f}, pawns {pawn_vote:+.2f}"
    else:
        reason = "no orientation clues"
    return vote, reason


class BoardVision:
    """Recognises pieces on a board crop using the built-in template library."""

    def __init__(
        self,
        library: TemplateLibrary | None = None,
        thresholds: tuple[float, ...] = THRESHOLDS,
        learned_path: Path | None = None,
    ):
        self.library = library or get_library()
        self.thresholds = tuple(thresholds)
        self.learned_path = learned_path
        if learned_path is not None:
            from .learn import load_learned

            known = list(self.library.sets.values())
            self.library = TemplateLibrary.from_sets(known + load_learned(learned_path))

    def learn(self, board_bgr: np.ndarray) -> Recognition | None:
        """Learn the pieces if this board shows the starting position, and read it."""
        from .learn import MAX_LEARNED, learn_piece_set, save_learned

        piece_set = learn_piece_set(board_bgr)
        if piece_set is None:
            return None
        learned = [s for n, s in self.library.sets.items() if n.startswith(LEARNED_PREFIX)]
        others = [s for n, s in self.library.sets.items() if not n.startswith(LEARNED_PREFIX)]
        learned = (learned + [piece_set])[-MAX_LEARNED:]
        for i, item in enumerate(learned):
            item.name = f"{LEARNED_PREFIX}-{i + 1:02d}"
        self.library = TemplateLibrary.from_sets(others + learned)
        if self.learned_path is not None:
            try:
                save_learned(self.learned_path, learned)
            except OSError:
                pass        # still works for this session
        return self.recognise(board_bgr)

    @property
    def piece_sets(self) -> list[str]:
        return list(self.library.names)

    def recognise(self, board_bgr: np.ndarray, orientation: str | None = None) -> Recognition:
        """Read the position from a board crop.

        orientation: "white"/"black" to force which colour is at the bottom,
        or None to infer it from the position.
        """
        if board_bgr is None or board_bgr.size == 0:
            raise ValueError("empty board image")
        cells = _split_board(board_bgr, self.thresholds)
        k_count = len(self.thresholds)
        n = len(cells)
        # (64, K, 4096) silhouette masks and (64, K) areas.
        masks = np.stack(
            [np.stack([c.masks[k].ravel() for k in range(k_count)]).astype(np.float32) for c in cells]
        )
        areas = masks.sum(axis=2)

        best_name = ""
        best_mean = -1.0
        best_iou = None
        best_top = None
        best_k = None
        set_scores: dict[str, float] = {}
        for name in self.library.names:
            ps = self.library.sets[name]
            inter = masks @ ps.shape_masks.T                      # (64, K, 6)
            union = ps.shape_areas[None, None, :] + areas[:, :, None] - inter
            iou = inter / np.maximum(union, 1.0)                  # (64, K, 6)
            top_k = iou.max(axis=2)                               # (64, K)
            top = top_k.max(axis=1)                               # (64,)
            k_best = top_k.argmax(axis=1)                         # (64,)
            occ = (top >= OCCUPIED_IOU) & (areas[np.arange(n), k_best] >= OCCUPIED_AREA)
            mean = float(top[occ].mean()) if occ.any() else 0.0
            set_scores[name] = mean
            if mean > best_mean + 1e-9:
                best_mean = mean
                best_name = name
                best_iou = iou
                best_top = top
                best_k = k_best
        if best_iou is None or best_top is None or best_k is None:
            raise RuntimeError("no piece templates available")
        ps = self.library.sets[best_name]

        view: list[str | None] = [None] * n
        scores = np.zeros(n, dtype=np.float32)
        margins = np.zeros(n, dtype=np.float32)
        color_margins = np.zeros(n, dtype=np.float32)
        used_threshold = np.zeros(n, dtype=np.float32)
        for i, cell in enumerate(cells):
            top_val = float(best_top[i])
            k = int(best_k[i])
            area = float(areas[i, k])
            if top_val < OCCUPIED_IOU or area < OCCUPIED_AREA:
                continue
            # Wood grain can form a blob vaguely shaped like a piece at the lowest
            # threshold; a real piece is either a good match or clearly visible.
            if top_val < LOW_PIECE_IOU and cell.contrast < MIN_WEAK_CONTRAST:
                continue
            used_threshold[i] = float(self.thresholds[k])
            row_iou = best_iou[i, k]
            order = np.argsort(row_iou)[::-1]
            shape_k = int(order[0])
            second = float(row_iou[int(order[1])]) if len(order) > 1 else 0.0
            gray = cv2.cvtColor(cell.rgb, cv2.COLOR_BGR2GRAY).astype(np.float32)
            wm = ps.white_mask[shape_k]
            bm = ps.black_mask[shape_k]
            if not wm.any():
                wm = np.ones_like(wm, dtype=bool)
            if not bm.any():
                bm = np.ones_like(bm, dtype=bool)
            mad_w = float(np.abs(gray[wm] - ps.white_gray[shape_k][wm]).mean())
            mad_b = float(np.abs(gray[bm] - ps.black_gray[shape_k][bm]).mean())
            is_white = mad_w < mad_b
            shape = SHAPES[shape_k]
            view[i] = shape if is_white else shape.lower()
            scores[i] = top_val
            margins[i] = top_val - second
            color_margins[i] = abs(mad_w - mad_b)

        vote, reason = _orientation_vote(view)
        if orientation in (COLOR_WHITE, COLOR_BLACK):
            chosen = orientation
            reason = f"forced {orientation}"
        elif vote > 0.5:
            chosen = COLOR_WHITE
        elif vote < -0.5:
            chosen = COLOR_BLACK
        else:
            chosen = COLOR_WHITE
            reason = f"ambiguous ({reason}), default white"

        board = chess.Board(None)
        symbols: dict[int, str | None] = {}
        score_map: dict[int, float] = {}
        margin_map: dict[int, float] = {}
        color_map: dict[int, float] = {}
        threshold_map: dict[int, float] = {}
        low_conf: list[int] = []
        min_score = 1.0
        for i, cell in enumerate(cells):
            sq = BoardRect.view_to_square(cell.row, cell.col, chosen)
            sym = view[i]
            symbols[sq] = sym
            score_map[sq] = float(scores[i])
            margin_map[sq] = float(margins[i])
            color_map[sq] = float(color_margins[i])
            threshold_map[sq] = float(used_threshold[i])
            if sym is None:
                continue
            board.set_piece_at(sq, chess.Piece.from_symbol(sym))
            min_score = min(min_score, float(scores[i]))
            if (
                scores[i] < LOW_PIECE_IOU
                or margins[i] < LOW_SHAPE_MARGIN
                or color_margins[i] < LOW_COLOR_MARGIN
            ):
                low_conf.append(sq)
        piece_count = len(board.piece_map())
        if piece_count == 0:
            min_score = 0.0
        plausible = _is_plausible(board, best_mean, piece_count)
        if best_name.startswith(LEARNED_PREFIX) and best_mean < MIN_LEARNED_IOU:
            plausible = False
        return Recognition(
            placement_fen=board.board_fen(),
            board=board,
            symbols=symbols,
            scores=score_map,
            margins=margin_map,
            color_margins=color_map,
            thresholds=threshold_map,
            min_piece_score=float(min_score),
            low_confidence=sorted(low_conf),
            piece_set=best_name,
            mean_iou=float(best_mean),
            orientation=chosen,
            orientation_vote=float(vote),
            orientation_reason=reason,
            piece_count=piece_count,
            plausible=plausible,
            set_scores=set_scores,
        )


def _is_plausible(board: chess.Board, mean_iou: float, piece_count: int) -> bool:
    """Sanity checks that reject random UI rectangles that happen to look alternating."""
    if mean_iou < MIN_PLAUSIBLE_IOU or piece_count < 2 or piece_count > 32:
        return False
    if len(board.pieces(chess.KING, chess.WHITE)) != 1:
        return False
    if len(board.pieces(chess.KING, chess.BLACK)) != 1:
        return False
    pieces = list(board.piece_map().values())
    for colour in (chess.WHITE, chess.BLACK):
        if len(board.pieces(chess.PAWN, colour)) > 8:
            return False
        if sum(1 for p in pieces if p.color == colour) > 16:
            return False
    if board.pawns & (chess.BB_RANK_1 | chess.BB_RANK_8):
        return False
    return True


def initial_board_from_recognition(rec: Recognition, our_color: str) -> chess.Board:
    """Build a playable board from a recognition (used when starting mid-game).

    Castling rights are inferred from king/rook home squares; side to move is
    set to ``our_color``.  For the standard starting position the regular
    ``chess.Board()`` is returned unchanged.
    """
    if rec.placement_fen == chess.Board().board_fen():
        # A fresh standard game: full castling rights and White to move,
        # whichever colour sits at the bottom of the board.
        return chess.Board()
    board = chess.Board(None)
    board.set_board_fen(rec.placement_fen)
    board.turn = chess.WHITE if our_color == COLOR_WHITE else chess.BLACK
    castling = ""
    if board.piece_at(chess.E1) == chess.Piece.from_symbol("K"):
        if board.piece_at(chess.H1) == chess.Piece.from_symbol("R"):
            castling += "K"
        if board.piece_at(chess.A1) == chess.Piece.from_symbol("R"):
            castling += "Q"
    if board.piece_at(chess.E8) == chess.Piece.from_symbol("k"):
        if board.piece_at(chess.H8) == chess.Piece.from_symbol("r"):
            castling += "k"
        if board.piece_at(chess.A8) == chess.Piece.from_symbol("r"):
            castling += "q"
    board.set_castling_fen(castling or "-")
    board.ep_square = None
    board.halfmove_clock = 0
    board.fullmove_number = 1
    return board


# RGB distance from the same-parity median square colour that marks a highlighted square.
HIGHLIGHT_MIN_DIST = 26.0


def _top_corner_rgb(cell_bgr: np.ndarray) -> np.ndarray:
    """Median BGR of a cell's top two corner patches (kept free of pieces)."""
    h, w = cell_bgr.shape[:2]
    patch = max(2, int(round(min(h, w) * CORNER_PATCH_FRAC)))
    corners = np.concatenate(
        [
            cell_bgr[:patch, :patch].reshape(-1, 3),
            cell_bgr[:patch, -patch:].reshape(-1, 3),
        ]
    )
    return np.median(corners, axis=0).astype(np.float32)


def highlighted_cells(board_bgr: np.ndarray) -> list[tuple[int, int]]:
    """View cells (row, col) whose square background is tinted (e.g. last move).

    Every cell is compared with the median colour of the other squares of the
    same checkerboard parity, so a chess.com last-move highlight stands out on
    any board theme without knowing its palette.
    """
    if board_bgr is None or board_bgr.size == 0:
        return []
    h, w = board_bgr.shape[:2]
    cells: list[tuple[int, int, np.ndarray]] = []
    for row in range(8):
        y0, y1 = _cell_bounds(h, row)
        for col in range(8):
            x0, x1 = _cell_bounds(w, col)
            cells.append((row, col, _top_corner_rgb(board_bgr[y0:y1, x0:x1])))
    parity = np.array([(row + col) % 2 for row, col, _ in cells])
    colours = np.stack([rgb for _, _, rgb in cells])
    medians = {p: np.median(colours[parity == p], axis=0) for p in (0, 1)}
    out: list[tuple[int, int]] = []
    for (row, col, rgb), p in zip(cells, parity):
        if float(np.linalg.norm(rgb - medians[int(p)])) >= HIGHLIGHT_MIN_DIST:
            out.append((row, col))
    return out


def infer_turn_from_highlights(board_bgr: np.ndarray, rec: Recognition) -> chess.Color | None:
    """Infer the side to move from the highlighted last-move squares.

    chess.com tints the squares of the move just played. When 2-4 highlighted
    cells are visible and every highlighted occupied square holds a piece of
    the mover's colour (the destination, plus king/rook for castling), the
    side to move is the opposite colour. Returns None when ambiguous.
    """
    try:
        cells = highlighted_cells(board_bgr)
    except Exception:
        return None
    if not (2 <= len(cells) <= 4):
        return None
    colours: set[bool] = set()
    occupied = 0
    for row, col in cells:
        square = BoardRect.view_to_square(row, col, rec.orientation)
        symbol = rec.symbols.get(square)
        if not symbol:
            continue
        occupied += 1
        colours.add(symbol.isupper())
    if occupied == 0 or len(colours) != 1:
        return None
    return not colours.pop()


def board_from_recognition(
    rec: Recognition,
    fallback_color: str,
    crop: np.ndarray | None = None,
) -> tuple[chess.Board, str]:
    """Playable board from a recognition plus a best-effort side-to-move inference.

    The standard starting position is always White to move. For any other
    position the turn is taken from the last-move highlight when it can be read
    reliably, otherwise it falls back to ``fallback_color`` (the side at the
    bottom of the board). Returns ``(board, source)``.
    """
    board = initial_board_from_recognition(rec, fallback_color)
    if rec.placement_fen == chess.Board().board_fen():
        return board, "standard start"
    if crop is not None:
        turn = infer_turn_from_highlights(crop, rec)
        if turn is not None:
            board.turn = turn
            return board, "last-move highlight"
    return board, ""
