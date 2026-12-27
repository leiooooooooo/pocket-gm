"""Configuration, board geometry helpers, and persistence.

The board is found automatically on screen at run time, so the configuration
only stores engine, timing and overlay preferences.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

APP_NAME = "pocket-gm"
# Both versions exist side by side; only one may watch the screen at a time.
ALL_APP_NAMES = ("pocket-gm", "pocket-gm with autoplay")

RESOURCE_DIR = Path(__file__).resolve().parent.parent      # the app's own read-only files
# Settings and learned pieces: next to the source, or in AppData for the packaged .exe.
BASE_DIR = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME
    if getattr(sys, "frozen", False) else RESOURCE_DIR
)
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = DATA_DIR / "config.json"

# Old manual-calibration artifacts that may still sit in data/.
LEGACY_TEMPLATES_NAME = "templates.npz"
_LEGACY_KEYS = ("board", "our_color", "templates_rect", "templates_color")

CELL_INSET = 0.10
TEMPLATE_SIZE = 64

COLOR_WHITE = "white"
COLOR_BLACK = "black"

MIN_BOARD_SIDE = 200
MAX_BOARD_SIDE = 2000
MAX_CANDIDATE_LINES = 5


@dataclass
class BoardRect:
    x: int
    y: int
    w: int
    h: int

    # --- geometry -----------------------------------------------------
    def as_list(self) -> list[int]:
        return [int(self.x), int(self.y), int(self.w), int(self.h)]

    def cell_box(self, row: int, col: int) -> tuple[int, int, int, int]:
        """Outer pixel box (x0, y0, x1, y1) of a cell in view coords (row from top)."""
        x0 = self.x + round(col * self.w / 8)
        x1 = self.x + round((col + 1) * self.w / 8)
        y0 = self.y + round(row * self.h / 8)
        y1 = self.y + round((row + 1) * self.h / 8)
        return x0, y0, x1, y1

    def inner_box(self, x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
        """Inset a box by CELL_INSET so the crop contains the piece, not square edges."""
        iw = int(round((x1 - x0) * CELL_INSET))
        ih = int(round((y1 - y0) * CELL_INSET))
        return x0 + iw, y0 + ih, x1 - iw, y1 - ih

    def local_center(self, square: int, our_color: str) -> tuple[float, float]:
        """Center of a python-chess square inside the board rect (local coords)."""
        file = square & 7
        rank = square >> 3
        if our_color == COLOR_WHITE:
            col, row = file, 7 - rank
        else:
            col, row = 7 - file, rank
        return ((col + 0.5) * self.w / 8.0, (row + 0.5) * self.h / 8.0)

    def screen_center(self, square: int, our_color: str) -> tuple[float, float]:
        cx, cy = self.local_center(square, our_color)
        return (self.x + cx, self.y + cy)

    @staticmethod
    def view_to_square(row: int, col: int, our_color: str) -> int:
        if our_color == COLOR_WHITE:
            file, rank = col, 7 - row
        else:
            file, rank = 7 - col, row
        return rank * 8 + file

    @staticmethod
    def square_to_view(square: int, our_color: str) -> tuple[int, int]:
        file = square & 7
        rank = square >> 3
        if our_color == COLOR_WHITE:
            return 7 - rank, file
        return rank, 7 - file


@dataclass
class AppConfig:
    engine_path: str = "bin/stockfish.exe"

    # Engine settings
    depth: int = 18
    analysis_budget: float = 2.0  # max seconds per analysis

    # Overlay
    show_top_n: int = MAX_CANDIDATE_LINES
    show_pv_plies: int = 4
    show_eval_chip: bool = True
    arrow_opacity: float = 0.85

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppConfig":
        known = {f.name for f in fields(cls)}
        base = cls()
        data: dict[str, Any] = {}
        for key in known & raw.keys():
            value, default = raw[key], getattr(base, key)
            # A hand-edited value of the wrong kind falls back to its default alone.
            try:
                if isinstance(default, bool):
                    ok = isinstance(value, bool)
                elif isinstance(default, str):
                    ok = isinstance(value, str) and bool(value.strip())
                else:
                    value = type(default)(value)
                    ok = value == value and abs(value) != float("inf")
            except (TypeError, ValueError, OverflowError):
                ok = False
            if ok:
                data[key] = value
        cfg = cls(**data)
        # Light sanitisation.
        cfg.depth = max(4, min(30, int(cfg.depth)))
        cfg.analysis_budget = max(0.05, float(cfg.analysis_budget))
        cfg.show_top_n = max(1, min(MAX_CANDIDATE_LINES, int(cfg.show_top_n)))
        cfg.show_pv_plies = max(0, min(10, int(cfg.show_pv_plies)))
        cfg.arrow_opacity = max(0.2, min(1.0, float(cfg.arrow_opacity)))
        cfg.engine_path = str(cfg.engine_path)
        return cfg


class ConfigStore:
    def __init__(self, base_dir: Path = BASE_DIR):
        self.base_dir = Path(base_dir)
        self.data_dir = self.base_dir / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "config.json"
        # Remove stale template blobs from the old manual calibration flow.
        stale = self.data_dir / LEGACY_TEMPLATES_NAME
        if stale.exists():
            try:
                stale.unlink()
            except Exception:
                pass
        self.cfg = self._load()

    def _load(self) -> AppConfig:
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    cfg = AppConfig.from_dict(raw)
                    if any(k in raw for k in _LEGACY_KEYS) or set(raw) - {f.name for f in fields(AppConfig)}:
                        self.cfg = cfg
                        self.save()
                    return cfg
            except Exception:
                pass
        return AppConfig()

    def save(self) -> None:
        try:
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.cfg.to_dict(), indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    def snapshot(self) -> AppConfig:
        return copy.deepcopy(self.cfg)

    def resolve_engine(self) -> Path:
        p = Path(self.cfg.engine_path)
        if p.is_absolute():
            return p
        own = self.base_dir / p
        return own if own.exists() else RESOURCE_DIR / p
