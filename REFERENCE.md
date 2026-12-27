# Reference and design notes

Primary external reference for architecture ideas:

- **"Undetectable by design: the code behind the cheaters"**
  https://www.chess.com/blog/Jordi641/undetectable-by-design-the-code-behind-the-cheaters

The article describes a browser chess-cheating extension. This project targets chess.com **bot
games** (in the browser or the chess.com desktop app) and borrows only the neutral, non-evasive
architecture ideas; the anti-detection techniques are intentionally out of scope.

## What was taken from the reference

| Reference concept | How it appears in pocket-gm |
|---|---|
| Local chess engine evaluating the current position | `bot/engine.py` drives Stockfish 19 locally over UCI with MultiPV candidate lines (up to 5) and configurable depth and time caps. |
| Reading the game state rather than touching the game's internals | `bot/capture.py` + `bot/boardlocator.py` + `bot/vision.py` find the board and read every piece purely from pixels; a `python-chess` legal-move state tracker follows the game. |
| chess.com-style move quality feedback | `bot/quality.py` assigns Brilliant / Great / Best / Excellent / Good to engine candidates by sound-sacrifice detection (static exchange evaluation) and loss thresholds, with chess.com's familiar badge colours. Worse lines are filtered out before reaching the overlay. |
| Move explanations | `bot/explain.py` says what the best move does. Tactics (pins, skewers, discovered and double checks, uncovered attacks, removed defenders, mate threats) are checked on the board and only named when the move creates them. "Only move" compares the best two engine lines, and waits for depth 14 or the end of the search. |
| Showing the engine's calculation (best move + follow-up) | `bot/overlay.py` draws a click-through topmost overlay at the auto-detected board rectangle: solid arrows with quality pills for candidates, dashed arrows with numbered circles for the principal-variation continuation, and an eval/PV chip. |

## What was deliberately NOT implemented

These features from the article are anti-detection / evasion mechanisms and are excluded:

- Fake productivity UI or fake work windows to disguise the tool.
- Hiding the tool from screen sharing (e.g. `setContentProtection` / `WDA_EXCLUDEFROMCAPTURE`).
- Hiding or spoofing extension/browser/console artifacts, log/console hijacking, self-destructing
  page hooks, or interfering with the host program's devtools/protocol.
- XOR-obfuscated or otherwise hidden network endpoints, or obfuscation intended to evade review
  or detection.
- Any tampering with chess.com's desktop app or website, network traffic, process memory or
  anti-cheat.

The app is visible on screen share like any normal window. It only shows
suggestions and never plays a move. It is meant for transparent use against bots
only.

## Fair-play and risk note

Automating play against chess.com bots can still violate chess.com's Terms of Service and risks
account action. Use the app at your own discretion in bot games, or for private study of your own
play. Do not use it in rated, human, or arena games.

## Feature notes

- **Live screen analyzer** (`bot/worker.py`, `bot/mainwindow.py`): the worker is a continuous
  screen watcher, not a one-game player. It starts automatically when the main window opens
  (`MainWindow(..., autostart=True)` queues `_on_start`), searches for the board every 0.5 s until
  one is bound, and then keeps reading the screen. Each stable frame is recognised and compared
  with the tracked game:
  - the same placement is a no-op;
  - a placement reachable by exactly one legal move from the tracked game (`_apply_played_move`)
    advances the game (either colour's move, including the bot's reply, with or without the
    last-move highlight);
  - a placement reachable by two plies (a very fast bot reply between captures) pushes both moves;
  - anything else that stays stable for
    `RESYNC_STABLE_FRAMES = 3` frames is adopted as the new position via `_resync_to`
    (`board_from_recognition`), logged as `Board re-synced: ...`, and analysed afresh. This covers
    undo, New Game/Rematch, a jump into an ongoing game and a different board appearing on screen.
    The analyzer never pauses on an unfamiliar position because it is only reading pixels.
  Every position is analysed once per `(placement, side to move)`; the overlay is emitted with the
  side-to-move score/PV, and in analyzer-only mode the loop returns before any input code, so the
  mouse is never touched (there is no code that moves it). Status strings reflect
  the state: `Looking for the chess board...`, `Board found - White at the bottom, White to move
  (805x805).`, `Calculating (Black to move)...`, `Analysis ready (White to move): Best +0.31
  1. e4 ...`, `Board re-synced - ...`, `Stopped.`
- **Side-to-move inference from chess.com highlights** (`bot/vision.py`): when a position is
  adopted (bind or re-sync) and it is not the standard start, `highlighted_cells` finds tinted
  squares by taking each square's top-corner median BGR (inset to avoid the coordinate border and
  pieces) and comparing it with the median of same-parity squares on the whole board - no theme
  palette is needed. `infer_turn_from_highlights` accepts 2-4 flagged cells with at least one
  occupied square, requires every occupied flagged square to hold the same colour, and returns
  the opposite colour as the side to move. Castling highlights (king + rook from/to squares) are
  handled naturally as four flagged squares. If nothing is flagged or colours disagree, the
  bottom-of-board colour is used as fallback. The standard starting position is always White to
  move. At bind time vision also infers the orientation automatically
  (`BoardVision.recognise(board)` with `orientation=None`); if the placement cannot be read
  plausibly the binding is rejected.
- **Automatic board detection** (`bot/boardlocator.py`): checkerboard-parity autocorrelation on a
  downscaled grey image (separable ±1 kernel via integral images), coarse peaks per square size,
  full-resolution refinement, then coordinate descent on `(x, y, side)`. Candidate rectangles are
  ranked by contrast and each is validated by piece recognition before the worker binds to it.
- **Window-first capture** (`bot/capture.py`): `DesktopCapture` enumerates top-level windows and
  grabs chess-titled candidates first, then other large windows, with Win32
  `PrintWindow(PW_RENDERFULLCONTENT)` - so the arrow overlay or other windows covering the game do
  not block recognition. If no window works, it grabs the whole virtual desktop with `mss` (screen
  fallback). The worker tracks window origin/size each loop, shifts the overlay when the window
  moves, re-locates on resize, and falls back to screen capture if the window closes or is
  minimised.
- **Calibration-free recognition** (`bot/vision.py`): 21 chess.com piece sets are read from
  `bot/assets/pieces/` (not part of the repository) as transparent PNGs. Recognition segments each square with a corner-median
  Lab background model at several thresholds, matches cleaned foreground masks by silhouette IoU
  against every bundled template, and picks the piece set and white/black colour that fit best.
  The side at the bottom of the board is voted from home-rank pieces and pawn direction.
  Plausibility requires 2-32 pieces, exactly one king per side, ≤8 pawns and ≤16 pieces per side,
  and no pawns on the first/eighth rank. No templates are learned from the live screen and nothing
  is written to `data/templates.npz` any more.
- **Learned pieces** (`bot/learn.py`): the packaged app has no piece images. When a board cannot be
  read, a crop showing the starting position yields a template per piece, verified by reading the same
  picture back, and saved to `data/learned_pieces.npz`. Learned templates need a mean IoU of 0.87.
- **Move quality** (`bot/quality.py`): score conversion is mate-aware (mate scores sit above +10 /
  below -10 pawns). Brilliant requires a real sacrifice of ≥1.5 pawns by SEE and a best-line score
  ≥ -0.5; Great requires a ≥1.0 pawn gap to the runner-up or a unique forced mate (unless the move
  is a Brilliant sacrifice); otherwise the best line is Best. Other lines are Best within 0.05,
  Excellent within 0.25, Good within 0.55, Inaccuracy within 1.0, Mistake within 2.0, Blunder
  beyond. Only positive qualities are drawn as arrows.
- **Overlay** (`bot/overlay.py`): window flags `FramelessWindowHint | WindowStaysOnTopHint | Tool |
  WindowTransparentForInput | WindowDoesNotAcceptFocus`, translucent background, geometry set from
  the `board` field of each state. Candidate arrows are drawn first (alternates, then the thicker
  best arrow), the best one with a pill badge in its quality colour, the others with a round icon (`bot/badges.py`).
  PV continuation arrows are dashed and revealed group by group (130 ms). An optional chip shows
  the evaluation and PV in SAN. `build_overlay_state(board, analysis, cfg, our_color, rev=0)`
  passes through `rev` (animation phase for tests) and the analysis's `best_quality`/`color`.
- **Configuration** (`bot/config.py`): `ConfigStore` strips legacy/unknown keys (old manual-calibration
  and auto-play fields) and deletes legacy `data/templates.npz`.

- **Streaming analysis** (`bot/engine.py` `LiveSearch`, `bot/worker.py` `_analyse_live`): results are
  published only when every candidate line has reached the same depth. The worker keeps capturing
  during the search and abandons it when the board or a search setting changes.
- **Capture contract**: every method the worker calls on its source must exist on `DesktopCapture`,
  not only on the `FakeDesktop` test double (`tests/test_live.py` checks this).
- **Overlay visibility**: states carry `on_board`; it is false in screen-capture mode and while
  other windows cover the board. No capture-exclusion flag is used.

## Platform/version notes

- Target: chess.com bot game in a windowed/borderless browser or desktop window, Windows 10/11,
  100% display scaling. `app.py` sets per-monitor DPI awareness before Qt starts so Qt, mss,
  Win32 coordinates agree on physical pixels.
- Stack: Python 3.11, PySide6, opencv-python, numpy, python-chess, mss, Pillow; official
  Stockfish 19 Windows binary at `bin\stockfish.exe` (from the `stockfish-windows-x86-64-universal`
  release asset).
- Validation: recognition was tested on synthetic chess.com-style boards built from all 21 bundled
  piece PNGs (`tests/synth.py`), covering both orientations, highlights (including castling
  king+rook tinting and its side-to-move inference), midgames, promotions, en passant, king-only
  endings, five board themes and implausible-image rejection; the locator was tested on synthetic
  desktops of various sizes plus a real 1920x1080 chess.com capture; the worker and UI were driven
  end-to-end through a simulated chess.com window (`tests/sim.py`) with the real Stockfish engine,
  covering live analyzer autostart, re-sync on undo/new game/jump and highlight turn inference on
  re-sync. Live themed boards and animations remain a manual check.
- `run.bat` launches with `pythonw.exe`; `debug.bat` runs with a console; tests live in `tests/`.
