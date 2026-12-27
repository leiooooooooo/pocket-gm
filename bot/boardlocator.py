"""Automatic chess board location in screenshots.

The board is found from the checkerboard pattern itself: on an 8x8 board the
light and dark squares alternate, so summing the pixels with a +-1 checkerboard
sign pattern cancels everything except the light/dark contrast.

  1. Coarse scan: the screenshot is downscaled and scored for every plausible
     square size with a separable +-1 kernel built from integral images. The
     strongest peaks are kept as candidates.
  2. Refinement: each candidate is polished at full resolution by coordinate
     descent on (x, y, side) maximising the same alternating contrast.
  3. Candidates are deduplicated, thresholded and returned best-first.

Nothing here knows about chess.com, window layouts or themes; the caller
validates a candidate by recognising the pieces on it.
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import BoardRect

DOWNSCALE = 4
MIN_SIDE_PX = 200      # smallest board (8 squares) worth looking for
MAX_SIDE_PX = 2000     # largest board (8 squares) worth looking for
MIN_CONTRAST = 4.0     # refined (light-dark)/2 in gray levels needed to accept
PEAKS_PER_SIZE = 2
DEFAULT_CANDIDATES = 6

# Steps for (x, y, side).  Correcting the size while keeping an edge or the centre in
# place needs several of them to change together; one at a time gets stuck a few pixels off.
REFINE_MOVES = ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, -2), (1, 1, -1), (1, 0, -1), (0, 1, -1))


@dataclass
class LocatedBoard:
    """A candidate board rectangle in image pixel coordinates."""

    rect: BoardRect
    contrast: float        # refined (light-dark)/2 in gray levels
    coarse: float = 0.0    # coarse score before refinement


def _gray_f32(img_bgr: np.ndarray) -> np.ndarray:
    if img_bgr.ndim == 2:
        return img_bgr.astype(np.float32)
    return cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)


def _coarse_score(gray: np.ndarray, square: int) -> np.ndarray | None:
    """Alternating light/dark score for every top-left corner at this square size.

    Returns a (H-8s+1, W-8s+1) float64 map; |value| is (light-dark)/2 in gray
    levels averaged over the 64 cells. None when the square size does not fit.
    """
    h, w = gray.shape
    span = 8 * square
    if w <= span or h <= span:
        return None
    cw = w - span + 1
    ch = h - span + 1

    # Horizontal alternating sum of column block sums, for every row.
    ix = np.zeros((h, w + 1), dtype=np.float64)
    np.cumsum(gray, axis=1, dtype=np.float64, out=ix[:, 1:])
    hh = np.zeros((h, cw), dtype=np.float64)
    for i in range(8):
        xa = i * square
        xb = xa + square
        block = ix[:, xb:xb + cw] - ix[:, xa:xa + cw]
        if i & 1:
            hh -= block
        else:
            hh += block

    # Vertical alternating sum of those row results.
    iy = np.zeros((h + 1, cw), dtype=np.float64)
    np.cumsum(hh, axis=0, out=iy[1:])
    score = np.zeros((ch, cw), dtype=np.float64)
    for j in range(8):
        ya = j * square
        yb = ya + square
        block = iy[yb:yb + ch] - iy[ya:ya + ch]
        if j & 1:
            score -= block
        else:
            score += block
    score /= float(64 * square * square)
    return score


def _box_contrast(integral: np.ndarray, x0: int, y0: int, side: int) -> float:
    """(light-dark)/2 of the 8x8 box using exact cell means."""
    if side <= 0:
        return 0.0
    offs = np.array([int(round(i * side / 8.0)) for i in range(9)], dtype=np.int64)
    xs = x0 + offs
    ys = y0 + offs
    sub = integral[np.ix_(ys, xs)]
    cells = sub[1:, 1:] - sub[:-1, 1:] - sub[1:, :-1] + sub[:-1, :-1]
    signs = np.ones((8, 8), dtype=np.float64)
    signs[1::2, :] *= -1.0
    signs[:, 1::2] *= -1.0
    total = float((cells * signs).sum())
    return abs(total) / (float(side) * float(side))


def _refine(
    integral: np.ndarray,
    img_w: int,
    img_h: int,
    x0: int,
    y0: int,
    side: int,
    search: int,
) -> tuple[tuple[int, int, int], float]:
    """Coordinate descent on (x, y, side) within +-search of the coarse guess."""
    lo_x, hi_x = x0 - search, x0 + search
    lo_y, hi_y = y0 - search, y0 + search
    lo_s, hi_s = side - search, side + search
    lo_x = max(0, lo_x)
    lo_y = max(0, lo_y)
    hi_s = min(hi_s, img_w, img_h)

    def valid(cx: int, cy: int, cs: int) -> bool:
        return (
            lo_x <= cx <= hi_x
            and lo_y <= cy <= hi_y
            and lo_s <= cs <= hi_s
            and cx >= 0
            and cy >= 0
            and cx + cs <= img_w
            and cy + cs <= img_h
        )

    vals = [x0, y0, side]
    best = _box_contrast(integral, x0, y0, side)
    for step in (8, 4, 2, 1):
        for _ in range(12):
            improved = False
            for move in REFINE_MOVES:
                for delta in (-step, step):
                    cand = [v + delta * m for v, m in zip(vals, move)]
                    if not valid(cand[0], cand[1], cand[2]):
                        continue
                    score = _box_contrast(integral, cand[0], cand[1], cand[2])
                    if score > best + 1e-9:
                        best = score
                        vals = cand
                        improved = True
            if not improved:
                break
    return (vals[0], vals[1], vals[2]), best


def _coarse_peaks(
    img_bgr: np.ndarray,
    min_contrast: float,
) -> list[tuple[float, int, int, int]]:
    """Return (score, x, y, square) coarse peaks in full-resolution pixels."""
    g = DOWNSCALE
    h, w = img_bgr.shape[:2]
    small = cv2.resize(img_bgr, (max(1, w // g), max(1, h // g)), interpolation=cv2.INTER_AREA)
    gray = _gray_f32(small)
    s_min = max(3, int(np.ceil(MIN_SIDE_PX / g / 8.0)))
    s_max = int(MAX_SIDE_PX / g // 8)
    peaks: list[tuple[float, int, int, int]] = []
    for square in range(s_min, s_max + 1):
        score = _coarse_score(gray, square)
        if score is None:
            continue
        work = np.abs(score)
        if work.size == 0:
            continue
        for _ in range(PEAKS_PER_SIZE):
            idx = int(np.argmax(work))
            val = float(work.flat[idx])
            if val < min_contrast:
                break
            y, x = divmod(idx, work.shape[1])
            peaks.append((val, x * g, y * g, square * g * 8))
            r = 4 * square
            y0 = max(0, y - r)
            y1 = min(work.shape[0], y + r + 1)
            x0 = max(0, x - r)
            x1 = min(work.shape[1], x + r + 1)
            work[y0:y1, x0:x1] = 0.0
    peaks.sort(key=lambda item: item[0], reverse=True)
    return peaks


def locate_boards(
    img_bgr: np.ndarray,
    max_candidates: int = DEFAULT_CANDIDATES,
    min_contrast: float = MIN_CONTRAST,
) -> list[LocatedBoard]:
    """Find candidate chess boards in a BGR screenshot, best first."""
    if img_bgr is None or img_bgr.size == 0 or img_bgr.ndim < 2:
        return []
    img_h, img_w = img_bgr.shape[:2]
    if img_h < MIN_SIDE_PX or img_w < MIN_SIDE_PX:
        return []
    g = DOWNSCALE
    # Convert once for the full-resolution refinement integral image.
    gray = _gray_f32(img_bgr).astype(np.float64)
    integral = np.zeros((img_h + 1, img_w + 1), dtype=np.float64)
    np.cumsum(np.cumsum(gray, axis=0), axis=1, out=integral[1:, 1:])

    raw = _coarse_peaks(img_bgr, min_contrast=min(min_contrast, 2.0))
    if not raw:
        return []

    # Deduplicate coarse guesses before the (more expensive) refinement.
    seeds: list[tuple[float, int, int, int]] = []
    for val, x, y, side in raw:
        # The coarse side is a multiple of 8*DOWNSCALE; snap it to a board side.
        side = max(MIN_SIDE_PX, min(MAX_SIDE_PX, int(round(side / 8.0)) * 8))
        if x + side > img_w:
            x = max(0, img_w - side)
        if y + side > img_h:
            y = max(0, img_h - side)
        if side >= img_w or side >= img_h:
            side = min(side, img_w - 1, img_h - 1)
        cx, cy = x + side / 2.0, y + side / 2.0
        dup = False
        for _v, sx, sy, ss in seeds:
            scx, scy = sx + ss / 2.0, sy + ss / 2.0
            if abs(cx - scx) < 0.45 * max(side, ss) and abs(cy - scy) < 0.45 * max(side, ss):
                dup = True
                break
        if not dup:
            seeds.append((val, x, y, side))
        if len(seeds) >= max(max_candidates * 2, 8):
            break

    out: list[LocatedBoard] = []
    for coarse, x, y, side in seeds:
        search = 2 * side
        (rx, ry, rs), contrast = _refine(integral, img_w, img_h, x, y, side, search)
        if contrast < min_contrast or rs < MIN_SIDE_PX:
            continue
        rect = BoardRect(rx, ry, rs, rs)
        merged = False
        for i, prev in enumerate(out):
            p = prev.rect
            ix0 = max(p.x, rect.x)
            iy0 = max(p.y, rect.y)
            ix1 = min(p.x + p.w, rect.x + rect.w)
            iy1 = min(p.y + p.h, rect.y + rect.h)
            inter = max(0, ix1 - ix0) * max(0, iy1 - iy0)
            union = p.w * p.h + rect.w * rect.h - inter
            if union > 0 and inter / union > 0.3:
                merged = True
                if contrast > out[i].contrast:
                    out[i] = LocatedBoard(rect=rect, contrast=contrast, coarse=coarse)
                break
        if not merged:
            out.append(LocatedBoard(rect=rect, contrast=contrast, coarse=coarse))

    out.sort(key=lambda b: b.contrast, reverse=True)
    return out[:max(1, int(max_candidates))]


def locate_board(
    img_bgr: np.ndarray,
    min_contrast: float = MIN_CONTRAST,
) -> LocatedBoard | None:
    """Best candidate board, or None."""
    found = locate_boards(img_bgr, max_candidates=1, min_contrast=min_contrast)
    return found[0] if found else None
