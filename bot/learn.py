"""Learns what the pieces look like from a board showing the starting position.

In the starting position every piece's place is known, so one look at a new game
gives a template of each piece.  That is why no piece images ship with the app.
"""
from __future__ import annotations

from pathlib import Path

import chess
import cv2
import numpy as np

from .vision import (
    OCCUPIED_AREA, SHAPES, TEMPLATE_SIZE, THRESHOLDS, BoardVision, PieceSet, TemplateLibrary, _split_board,
)

FILE_NAME = "learned_pieces.npz"
MAX_LEARNED = 12
START = chess.Board().board_fen()
MIN_AGREEMENT = 0.72        # how alike the copies of one piece must look
MIN_BRIGHTNESS_GAP = 12.0   # White's pieces must be clearly lighter than Black's
MIN_VERIFIED_SCORE = 0.80
_FIELDS = ("shape_masks", "white_gray", "white_mask", "black_gray", "black_mask")


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    return float((a & b).sum()) / max(1.0, float((a | b).sum()))


def _agreement(masks: list[np.ndarray]) -> float:
    vote = np.mean(masks, axis=0) >= 0.5
    return min(_iou(m, vote) for m in masks)


def learn_piece_set(board_bgr: np.ndarray, name: str = "learned") -> PieceSet | None:
    """Templates from a starting-position board, or None if it is not clearly one."""
    try:
        cells = _split_board(board_bgr, THRESHOLDS)
    except (ValueError, cv2.error):
        return None
    grid = [cells[r * 8:r * 8 + 8] for r in range(8)]
    levels = range(len(THRESHOLDS))
    # The four middle rows must be empty and the outer rows full at some threshold.
    usable = [
        k for k in levels
        if all(c.masks[k].sum() >= OCCUPIED_AREA for r in (0, 1, 6, 7) for c in grid[r])
        and sum(c.masks[k].sum() >= OCCUPIED_AREA for r in (2, 3, 4, 5) for c in grid[r]) <= 1
    ]
    if not usable:
        return None

    def tone(rows: tuple[int, int]) -> float:
        values = []
        for r in rows:
            for c in grid[r]:
                gray = cv2.cvtColor(c.rgb, cv2.COLOR_BGR2GRAY)
                values.append(float(gray[c.masks[usable[0]]].mean()))
        return float(np.mean(values))

    bottom, top = tone((6, 7)), tone((0, 1))
    if abs(bottom - top) < MIN_BRIGHTNESS_GAP:
        return None
    white_bottom = bottom > top
    queen, king = (3, 4) if white_bottom else (4, 3)
    columns = {"N": (1, 6), "B": (2, 5), "R": (0, 7), "Q": (queen,), "K": (king,)}
    white_rows = (6, 7) if white_bottom else (1, 0)     # pawn row, back row
    black_rows = (1, 0) if white_bottom else (6, 7)

    out: dict[str, list[np.ndarray]] = {f: [] for f in _FIELDS}
    kernel = np.ones((3, 3), np.uint8)
    for shape in SHAPES:
        def pick(rows):
            return grid[rows[0]] if shape == "P" else [grid[rows[1]][c] for c in columns[shape]]

        white, black = pick(white_rows), pick(black_rows)
        scored = [(_agreement([c.masks[k] for c in white + black]), -k) for k in usable]
        score, neg = max(scored)
        if score < MIN_AGREEMENT:
            return None
        k = -neg
        out["shape_masks"].append(np.mean([c.masks[k] for c in white + black], axis=0) >= 0.5)
        for colour, group in (("white", white), ("black", black)):
            grays = [cv2.cvtColor(c.rgb, cv2.COLOR_BGR2GRAY).astype(np.float32) for c in group]
            mask = np.mean([c.masks[k] for c in group], axis=0) >= 0.5
            inner = cv2.erode(mask.astype(np.uint8), kernel).astype(bool)
            out[f"{colour}_gray"].append(np.median(grays, axis=0).astype(np.float32))
            out[f"{colour}_mask"].append(inner if inner.sum() >= 200 else mask)
    piece_set = _build(name, {f: np.stack(v) for f, v in out.items()})

    # Reading the same picture back with only these templates must give the start position.
    rec = BoardVision(TemplateLibrary.from_sets([piece_set])).recognise(board_bgr)
    if not rec.plausible or rec.placement_fen != START or rec.min_piece_score < MIN_VERIFIED_SCORE:
        return None
    return piece_set


def _build(name: str, data: dict[str, np.ndarray]) -> PieceSet:
    shape = data["shape_masks"].reshape(6, TEMPLATE_SIZE * TEMPLATE_SIZE).astype(np.float32)
    data = {f: data[f].reshape(6, TEMPLATE_SIZE, TEMPLATE_SIZE) for f in _FIELDS[1:]}
    return PieceSet(
        name=name, shape_masks=shape, shape_areas=shape.sum(axis=1),
        white_gray=data["white_gray"].astype(np.float32), white_mask=data["white_mask"].astype(bool),
        black_gray=data["black_gray"].astype(np.float32), black_mask=data["black_mask"].astype(bool),
    )


def load_learned(path: Path) -> list[PieceSet]:
    sets: list[PieceSet] = []
    try:
        with np.load(path, allow_pickle=False) as raw:
            for i in range(int(raw["count"])):
                try:
                    sets.append(_build(f"learned-{i + 1:02d}", {f: raw[f"{f}_{i}"] for f in _FIELDS}))
                except Exception:
                    continue        # one damaged set does not cost the others
    except Exception:
        pass            # missing or damaged: simply learn again
    return sets


def save_learned(path: Path, sets: list[PieceSet]) -> None:
    data = {"count": np.array(len(sets))}
    for i, ps in enumerate(sets):
        for f in _FIELDS:
            data[f"{f}_{i}"] = getattr(ps, f)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp.npz")
    np.savez_compressed(tmp, **data)
    tmp.replace(path)
