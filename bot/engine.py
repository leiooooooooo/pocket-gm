"""Local Stockfish wrapper using python-chess."""
from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

import chess
import chess.engine

from .config import AppConfig


class EngineNotAvailable(RuntimeError):
    pass


@dataclass
class EngineLine:
    moves: list[chess.Move]
    score_cp: int | None = None
    mate: int | None = None
    depth: int = 0


@dataclass
class Analysis:
    lines: list[EngineLine]
    depth: int = 0
    multipv: int = 1


def format_score(line: EngineLine) -> str:
    if line.mate is not None:
        if line.mate > 0:
            return f"M{line.mate}"
        return f"-M{abs(line.mate)}"
    if line.score_cp is not None:
        cp = line.score_cp
        if cp == 0:
            return "0.00"
        return f"{cp / 100.0:+.2f}"
    return "0.00"


def pv_to_san(board: chess.Board, moves: list[chess.Move], max_plies: int = 10) -> str:
    b = board.copy(stack=False)
    legal_pv: list[chess.Move] = []
    for mv in moves[:max_plies]:
        if mv not in b.legal_moves:
            break
        legal_pv.append(mv)
        b.push(mv)
    if not legal_pv:
        return ""
    try:
        return board.variation_san(legal_pv)
    except Exception:
        return " ".join(board.san(m) if m in board.legal_moves else m.uci() for m in legal_pv)


def analysis_summary(board: chess.Board, analysis: Analysis, max_lines: int = 3, max_plies: int = 10) -> str:
    parts = []
    for line in analysis.lines[:max_lines]:
        san = pv_to_san(board, line.moves, max_plies)
        parts.append(f"{format_score(line)} {san}".strip())
    return f"depth {analysis.depth} | " + "  ||  ".join(parts)


def _line_from_info(info: dict, our_color: chess.Color) -> EngineLine:
    cp = mate = None
    score = info.get("score")
    if score is not None:
        pov = score.pov(our_color)
        if pov.is_mate():
            mate = pov.mate()
        else:
            cp = pov.score()
    return EngineLine(moves=list(info["pv"]), score_cp=cp, mate=mate, depth=int(info.get("depth", 0)))


class LiveSearch:
    """A running search that can be polled for improving results and stopped early.

    Results are only published once every candidate line has reached the same
    depth, so move-quality labels never compare scores from different depths.
    """

    def __init__(self, result, multipv: int, our_color: chess.Color):
        self._result = result
        self._multipv = multipv
        self._color = our_color
        self._partial: dict[int, dict] = {}
        self.latest: Analysis | None = None
        self.done = False

    def poll(self) -> bool:
        """Consume pending engine output. Returns True when ``latest`` improved."""
        improved = False
        try:
            while not self.done and not self._result.would_block():
                info = self._result.next()
                if info is None:
                    self.done = True
                    break
                if not info.get("pv") or info.get("lowerbound") or info.get("upperbound"):
                    continue
                self._partial[int(info.get("multipv", 1))] = info
                infos = [self._partial.get(i) for i in range(1, self._multipv + 1)]
                if any(i is None for i in infos) or len({i.get("depth") for i in infos}) != 1:
                    continue
                self.latest = self._build(infos)
                improved = True
        except chess.engine.EngineError as exc:
            raise EngineNotAvailable(f"Engine analysis failed: {exc}") from exc
        if self.done and self.latest is None and self._partial:
            # Stopped before one full depth completed: use what there is.
            self.latest = self._build([self._partial[k] for k in sorted(self._partial)])
            improved = True
        return improved

    def _build(self, infos: list[dict]) -> Analysis:
        lines = [_line_from_info(i, self._color) for i in infos]
        return Analysis(lines=lines, depth=max(ln.depth for ln in lines), multipv=len(lines))

    def stop(self) -> None:
        try:
            self._result.stop()
        except chess.engine.EngineError:
            pass


class StockfishEngine:
    def __init__(self, path: Path | str):
        p = Path(path)
        if not p.exists():
            raise EngineNotAvailable(f"Stockfish not found at {p}")
        try:
            # Without this flag Windows opens a console window for the engine when the
            # app itself has none (run.bat uses pythonw), covering the board.
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self.engine = chess.engine.SimpleEngine.popen_uci(str(p), creationflags=flags)
        except Exception as exc:
            raise EngineNotAvailable(f"Could not start Stockfish: {exc}") from exc
        self.path = str(p)

    def close(self) -> None:
        try:
            self.engine.quit()
        except Exception:
            try:
                self.engine.close()
            except Exception:
                pass

    def _apply_options(self, cfg: AppConfig) -> None:
        options: dict[str, object] = {
            "Threads": max(1, min(6, os.cpu_count() or 2)),
            "Hash": 256,
        }
        try:
            self.engine.configure(options)
        except chess.engine.EngineError:
            pass  # the engine's defaults work too

    def search(self, board: chess.Board, cfg: AppConfig, our_color: chess.Color) -> LiveSearch:
        """Start a search and return immediately; poll the result for updates."""
        self._apply_options(cfg)
        legal_count = board.legal_moves.count()
        if legal_count <= 0:
            raise EngineNotAvailable("No legal moves in the position")
        # Up to five candidate lines so the overlay can label every candidate, and
        # at least two, because an "only move" needs something to compare with.
        multi = min(max(2, min(int(cfg.show_top_n), 5)), legal_count)
        limit = chess.engine.Limit(depth=max(1, int(cfg.depth)), time=max(0.05, float(cfg.analysis_budget)))
        try:
            result = self.engine.analysis(board, limit, multipv=multi)
        except chess.engine.EngineError as exc:
            raise EngineNotAvailable(f"Engine analysis failed: {exc}") from exc
        return LiveSearch(result, multi, our_color)

    def analyse(self, board: chess.Board, cfg: AppConfig, our_color: chess.Color) -> Analysis:
        """Blocking analysis: run a search to its limit and return the final result."""
        search = self.search(board, cfg, our_color)
        while not search.done:
            search.poll()
            if not search.done:
                time.sleep(0.005)
        if search.latest is None:
            raise EngineNotAvailable("Engine returned no move")
        return search.latest
