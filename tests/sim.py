"""Shared simulation helpers for worker and UI tests.

``FakeDesktop`` implements the same capture-backend protocol as
``bot.capture.DesktopCapture``: a simulated chess.com window (or a bare
desktop in screen mode) holding a live-rendered board.
"""
from __future__ import annotations

import copy
import random
import sys
import threading
import time
from pathlib import Path

import chess
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from bot.capture import WindowInfo
from bot.config import AppConfig, BoardRect
from synth import render_board

ENGINE = ROOT / "bin" / "stockfish.exe"


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)
    print("  ok:", msg)


class Sig:
    def __init__(self) -> None:
        self.calls = []
        self.lock = threading.Lock()

    def emit(self, value=None) -> None:
        with self.lock:
            self.calls.append(value)

    def last(self):
        with self.lock:
            return self.calls[-1] if self.calls else None

    def snapshot(self):
        with self.lock:
            return list(self.calls)


class FakeBridge:
    def __init__(self) -> None:
        self.status = Sig()
        self.log = Sig()
        self.overlay = Sig()
        self.frame = Sig()
        self.paused = Sig()
        self.finished = Sig()


class SimpleStore:
    def __init__(self, cfg: AppConfig):
        self.cfg = cfg
        self._lock = threading.Lock()

    def snapshot(self) -> AppConfig:
        with self._lock:
            return copy.deepcopy(self.cfg)

    def update(self, **kw) -> None:
        with self._lock:
            for k, v in kw.items():
                setattr(self.cfg, k, v)

    def resolve_engine(self) -> Path:
        return ENGINE


def wait_until(predicate, timeout: float, label: str) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError(f"timeout waiting for: {label}")


def compose_desktop(
    size: tuple[int, int],
    board_img: np.ndarray | None = None,
    board_xy: tuple[int, int] = (0, 0),
    seed: int = 7,
) -> np.ndarray:
    """Fake UI frame: background with toolbar, random bars and an optional board."""
    width, height = size
    desk = np.full((height, width, 3), (38, 36, 34), np.uint8)
    rng = np.random.default_rng(seed)
    for _ in range(30):
        x = int(rng.integers(0, max(1, width - 130)))
        y = int(rng.integers(0, max(1, height - 30)))
        col = tuple(int(v) for v in rng.integers(40, 190, 3))
        desk[y:y + 10, x:x + int(rng.integers(20, 110))] = col
    desk[0:48, :] = (46, 44, 42)
    for i in range(5):
        desk[14:34, 18 + i * 110:96 + i * 110] = (72, 70, 68)
    if board_img is not None:
        bx, by = board_xy
        bh, bw = board_img.shape[:2]
        desk[by:by + bh, bx:bx + bw] = board_img
    return desk


class SimulatedApp:
    """Holds the 'real' board, bot replies, and maps mouse drags to moves."""

    def __init__(
        self,
        screen_rect: BoardRect,
        color: str = "white",
        bot_seed: int = 99,
        bot_delay: float = 0.18,
        reply_in_drag: bool = False,
        piece_set: str = "neo",
        theme: str = "green",
    ):
        self.lock = threading.Lock()
        self.screen_rect = screen_rect
        self.color = color
        self.piece_set = piece_set
        self.theme = theme
        self.board = chess.Board()
        self.last_move: chess.Move | None = None
        self.drags: list[tuple[int, int]] = []
        self.bot_moves = 0
        self._stop = threading.Event()
        self._bot_paused = threading.Event()
        self._rng = random.Random(bot_seed)
        self._bot_delay = bot_delay
        self._reply_in_drag = reply_in_drag
        self._thr = threading.Thread(target=self._bot_loop, daemon=True, name="FakeBot")
        self._thr.start()

    def set_screen_rect(self, rect: BoardRect) -> None:
        with self.lock:
            self.screen_rect = rect

    def pause_bot(self) -> None:
        self._bot_paused.set()

    def resume_bot(self) -> None:
        self._bot_paused.clear()

    def fen(self) -> str:
        with self.lock:
            return self.board.board_fen()

    def ply(self) -> int:
        with self.lock:
            return self.board.ply()

    def snapshot_board(self) -> chess.Board:
        with self.lock:
            return self.board.copy(stack=False)

    def render_board_img(self, pixel_size: int) -> np.ndarray:
        with self.lock:
            return render_board(
                self.board,
                pixel_size=pixel_size,
                orientation=self.color,
                piece_set=self.piece_set,
                theme=self.theme,
                last_move=self.last_move,
            )

    def play_move(self, move: chess.Move) -> None:
        """Simulate the human making a move directly on the board (no mouse drag)."""
        with self.lock:
            self.board.push(move)
            self.last_move = move

    def mutate(self, fn) -> None:
        """Change the simulated board directly (e.g. an unreachable position)."""
        with self.lock:
            fn(self.board)

    def _bot_loop(self) -> None:
        while not self._stop.is_set():
            time.sleep(self._bot_delay)
            if self._bot_paused.is_set():
                continue
            with self.lock:
                self._maybe_bot_reply_locked()

    def _maybe_bot_reply_locked(self) -> None:
        if self.board.is_game_over() or self.board.turn == (
            chess.WHITE if self.color == "white" else chess.BLACK
        ):
            return
        moves = list(self.board.legal_moves)
        if not moves:
            return
        self.board.push(self._rng.choice(moves))
        self.last_move = self.board.peek()
        self.bot_moves += 1

    def grab(self, rect: BoardRect) -> np.ndarray:
        return self.render_board_img(rect.w)

    def drag(self, from_xy, to_xy, rng) -> None:
        with self.lock:
            rect = self.screen_rect
        cw = rect.w / 8.0
        ch = rect.h / 8.0
        col1 = int((from_xy[0] - rect.x) // cw)
        row1 = int((from_xy[1] - rect.y) // ch)
        col2 = int((to_xy[0] - rect.x) // cw)
        row2 = int((to_xy[1] - rect.y) // ch)
        col1 = max(0, min(7, col1))
        row1 = max(0, min(7, row1))
        col2 = max(0, min(7, col2))
        row2 = max(0, min(7, row2))
        sq_from = rect.view_to_square(row1, col1, self.color)
        sq_to = rect.view_to_square(row2, col2, self.color)
        time.sleep(0.03)
        with self.lock:
            move = None
            for mv in self.board.legal_moves:
                if mv.from_square == sq_from and mv.to_square == sq_to:
                    move = mv  # default promotion (queen) is first in python-chess order
                    break
            if move is not None:
                self.board.push(move)
                self.last_move = move
                self.drags.append((sq_from, sq_to))
                if self._reply_in_drag:
                    self._maybe_bot_reply_locked()

    def close(self) -> None:
        self._stop.set()
        self._thr.join(timeout=1.0)


class FakeDesktop:
    """Capture backend whose window / screen shows a live-simulated board."""

    def __init__(
        self,
        app: SimulatedApp,
        board_local: BoardRect,
        frame_rect: BoardRect | None = None,
        mode: str = "window",
        hwnd: int = 0x20DC8,
        title: str = "Play Chess Online Against the Computer - Chess.com - Google Chrome",
        decoys: list[WindowInfo] | None = None,
        decoy_images: dict[int, np.ndarray] | None = None,
    ):
        self.app = app
        self.board_local = board_local
        self.mode = mode
        self.frame_size = (board_local.x + board_local.w + 140, board_local.y + board_local.h + 90)
        if frame_rect is None:
            frame_rect = BoardRect(0, 0, self.frame_size[0], self.frame_size[1])
        self.frame_rect = frame_rect
        self.hwnd = hwnd
        self.title = title
        self.decoys = list(decoys or [])
        self.decoy_images = dict(decoy_images or {})
        self.windows_open = True
        self.covered = False
        self.closed = False
        self.capture_calls = 0
        self.virtual_calls = 0
        self._lock = threading.Lock()
        self._update_app_rect()

    def _update_app_rect(self) -> None:
        with self._lock:
            fr = self.frame_rect
            loc = self.board_local
        self.app.set_screen_rect(BoardRect(fr.x + loc.x, fr.y + loc.y, loc.w, loc.h))

    @property
    def screen_board(self) -> BoardRect:
        fr = self.frame_rect
        loc = self.board_local
        return BoardRect(fr.x + loc.x, fr.y + loc.y, loc.w, loc.h)

    def move_window(self, x: int, y: int) -> None:
        with self._lock:
            self.frame_rect = BoardRect(x, y, self.frame_rect.w, self.frame_rect.h)
        self._update_app_rect()

    def resize_window(self, new_board_local: BoardRect) -> None:
        with self._lock:
            self.board_local = new_board_local
            self.frame_size = (new_board_local.x + new_board_local.w + 140, new_board_local.y + new_board_local.h + 90)
            self.frame_rect = BoardRect(self.frame_rect.x, self.frame_rect.y, self.frame_size[0], self.frame_size[1])
        self._update_app_rect()

    def _render_frame(self) -> np.ndarray:
        loc = self.board_local
        board_img = self.app.render_board_img(loc.w)
        return compose_desktop(self.frame_size, board_img, (loc.x, loc.y))

    # --- backend protocol ---
    def virtual_rect(self) -> BoardRect:
        return self.frame_rect

    def enumerate_windows(self) -> list[WindowInfo]:
        if self.mode != "window" or not self.windows_open:
            return []
        wins = list(self.decoys)
        wins.append(
            WindowInfo(
                hwnd=self.hwnd,
                rect=self.frame_rect,
                title=self.title,
                pid=4242,
                class_name="Chrome_WidgetWin_1",
                z=len(wins) + 1,
            )
        )
        return wins

    def capture_window(self, hwnd: int):
        self.capture_calls += 1
        if self.mode != "window" or not self.windows_open:
            return None
        if int(hwnd) == self.hwnd:
            return self._render_frame(), self.frame_rect
        if int(hwnd) in self.decoy_images:
            for w in self.decoys:
                if w.hwnd == int(hwnd):
                    return self.decoy_images[int(hwnd)], w.rect
        return None

    def window_rect(self, hwnd: int) -> BoardRect | None:
        if self.mode != "window" or not self.windows_open or int(hwnd) != self.hwnd:
            return None
        return self.frame_rect

    def is_covered(self, hwnd: int, rect: BoardRect) -> bool:
        return self.covered

    def grab_virtual(self) -> np.ndarray:
        self.virtual_calls += 1
        if self.mode == "screen":
            return self._render_frame()
        # In window mode the bare screen shows no board.
        return compose_desktop(self.frame_size)

    def grab_rect(self, rect: BoardRect) -> np.ndarray:
        return self.app.grab(rect)

    def close(self) -> None:
        self.closed = True


def make_screen_desktop(app: SimulatedApp, board_local: BoardRect = BoardRect(150, 80, 400, 400), origin=(0, 0)) -> FakeDesktop:
    """FakeDesktop in screen mode: no windows, board visible on the virtual desktop."""
    desk = FakeDesktop(app, board_local, frame_rect=BoardRect(origin[0], origin[1], board_local.x + board_local.w + 140, board_local.y + board_local.h + 90), mode="screen")
    return desk
