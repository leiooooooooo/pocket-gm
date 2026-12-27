"""Synthetic chess.com-style board renderer for vision tests (not used at runtime)."""
from __future__ import annotations

import random
from pathlib import Path

import chess
import numpy as np
from PIL import Image, ImageDraw

PIECES_DIR = Path(__file__).resolve().parent.parent / "bot" / "assets" / "pieces"

# Light/dark square RGB for a few familiar chess.com board themes.
THEMES: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {
    "green": ((235, 236, 208), (119, 149, 86)),      # chess.com green
    "brown": ((239, 203, 160), (190, 104, 53)),      # chess.com brown/wood
    "blue": ((222, 227, 230), (140, 162, 173)),      # chess.com blue
    "dark": ((125, 135, 150), (70, 80, 95)),         # custom dark
    "light": ((245, 245, 245), (200, 200, 200)),     # low contrast
}

_CACHE: dict[tuple[str, str, int, int], Image.Image] = {}


def _piece_image(piece_set: str, code: str, w: int, h: int) -> Image.Image:
    key = (piece_set, code, w, h)
    img = _CACHE.get(key)
    if img is None:
        im = Image.open(PIECES_DIR / piece_set / f"{code}.png").convert("RGBA")
        img = im.resize((w, h), Image.LANCZOS)
        _CACHE[key] = img
    return img


def _bounds(index: int, size: int) -> int:
    return int(round(index * size / 8.0))


def render_board(
    board: chess.Board,
    pixel_size: int = 480,
    orientation: str = "white",
    piece_set: str = "neo",
    theme: str = "green",
    last_move: chess.Move | None = None,
    check_square: int | None = None,
    hover_or_selected: int | None = None,
    legal_dots: list[int] | None = None,
    seed: int = 1,
) -> np.ndarray:
    """Render a board crop (BGR) roughly like chess.com.

    orientation is the colour displayed at the bottom of the image.
    """
    width = pixel_size
    height = pixel_size
    light, dark = THEMES[theme]
    bg = Image.new("RGB", (width, height), light)
    draw = ImageDraw.Draw(bg, "RGBA")
    rng = random.Random(seed)
    cell = width / 8.0

    def view_xy(sq: int) -> tuple[int, int]:
        f = chess.square_file(sq)
        r = chess.square_rank(sq)
        if orientation == "white":
            return f, 7 - r
        return 7 - f, r

    # chess.com tints the squares of the last move; castling also tints the rook.
    highlighted: set[int] = set()
    if last_move is not None:
        highlighted.update((last_move.from_square, last_move.to_square))
        king = board.piece_at(last_move.to_square)
        df = chess.square_file(last_move.to_square) - chess.square_file(last_move.from_square)
        if king is not None and king.piece_type == chess.KING and abs(df) == 2:
            rank = chess.square_rank(last_move.to_square)
            rook_from, rook_to = (7, 5) if df > 0 else (0, 3)
            highlighted.update((chess.square(rook_from, rank), chess.square(rook_to, rank)))

    for sq in chess.SQUARES:
        c, r = view_xy(sq)
        x0, y0 = _bounds(c, width), _bounds(r, height)
        x1, y1 = _bounds(c + 1, width) - 1, _bounds(r + 1, height) - 1
        col = light if (c + r) % 2 == 0 else dark
        draw.rectangle([x0, y0, x1, y1], fill=col)
        if sq in highlighted:
            draw.rectangle([x0, y0, x1, y1], fill=(246, 246, 105, 150))
        if check_square is not None and check_square == sq:
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            for frac, alpha in ((0.50, 40), (0.44, 55), (0.38, 70), (0.32, 70)):
                rad = cell * frac
                draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(255, 40, 40, alpha))
        if hover_or_selected is not None and hover_or_selected == sq:
            draw.rectangle([x0, y1 - int(cell * 0.16), x1, y1], fill=(255, 255, 90, 170))
            draw.rectangle([x0, y0, x1, y0 + int(cell * 0.10)], fill=(255, 255, 90, 90))
    if legal_dots:
        for sq in legal_dots:
            c, r = view_xy(sq)
            cx = _bounds(c, width) + cell * 0.5
            cy = _bounds(r, height) + cell * 0.5
            rad = cell * 0.16
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(20, 20, 20, 70))

    img = bg
    for sq, piece in board.piece_map().items():
        c, r = view_xy(sq)
        x0, y0 = _bounds(c, width), _bounds(r, height)
        x1, y1 = _bounds(c + 1, width), _bounds(r + 1, height)
        code = ("w" if piece.color == chess.WHITE else "b") + piece.symbol().lower()
        pim = _piece_image(piece_set, code, max(1, x1 - x0), max(1, y1 - y0))
        img.paste(pim, (x0, y0), pim)

    # Mild sensor-like blur/noise so tests are not perfectly crisp.
    arr = np.array(img)[:, :, ::-1].copy()
    if seed:
        noise = np.random.default_rng(seed).normal(0.0, 1.2, arr.shape)
        arr = np.clip(arr.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    return arr


def make_desktop(
    width: int = 1920,
    height: int = 1080,
    board: chess.Board | None = None,
    board_xy: tuple[int, int] = (240, 150),
    board_size: int = 800,
    orientation: str = "white",
    piece_set: str = "bases",
    theme: str = "brown",
    background: tuple[int, int, int] = (38, 36, 34),
    last_move: chess.Move | None = None,
    extra_boards: list[tuple[chess.Board, int, int, int, str, str, str]] | None = None,
) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    """Compose a fake desktop with a board at (x, y).

    extra_boards items: (board, x, y, size, orientation, piece_set, theme).
    Returns (desktop_bgr, (x, y, size, size)).
    """
    desk = np.full((height, width, 3), background, np.uint8)
    rng = np.random.default_rng(7)
    # A few false checker-ish UI decorations.
    for i in range(40):
        x = int(rng.integers(0, max(1, width - 120)))
        y = int(rng.integers(0, max(1, height - 30)))
        col = tuple(int(v) for v in rng.integers(30, 200, 3))
        desk[y:y + 12, x:x + int(rng.integers(20, 110))] = col
    # Fake "browser toolbar" strip.
    desk[0:56, :] = (44, 42, 40)
    for i in range(6):
        desk[18:38, 20 + i * 120: 100 + i * 120] = (70, 68, 66)

    board = board or chess.Board()
    img = render_board(
        board, pixel_size=board_size, orientation=orientation, piece_set=piece_set,
        theme=theme, last_move=last_move,
    )
    bx, by = board_xy
    desk[by:by + board_size, bx:bx + board_size] = img
    for (eb, ex, ey, esize, eori, eset, etheme) in (extra_boards or []):
        eimg = render_board(eb, pixel_size=esize, orientation=eori, piece_set=eset, theme=etheme)
        desk[ey:ey + esize, ex:ex + esize] = eimg
    return desk, (bx, by, board_size, board_size)
