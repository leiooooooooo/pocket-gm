<p align="center"><img src="docs/logo.png" width="280" alt="pocket-gm logo"></p>

# pocket-gm

A Windows app that watches a chess.com **bot game** on your screen, works out the best moves with
Stockfish on your own PC, and draws them as arrows on the board.

> **Bot games only.** Using this against people is cheating and can get your account closed.
> The app has no features for hiding from chess.com, and it never moves your mouse.

## Features

- **Finds the board by itself:** no calibration. It reads the pieces and which side you're playing.
- **Live arrows:** suggestions update after every move, take-back or new game.
- **Move labels:** the best move is named on the board; the others get a small icon (Brilliant, Great, Best, Excellent, Good).
- **In-app view:** a copy of the board, an evaluation bar, the best move in words, and the other good moves.
- **Move explanations:** why the best move is good, in plain words. It points out tactics (forks, pins, skewers,
  discovered attacks, mate threats), says when there is only one good move, and gives the expected reply.
- **Suggestions only:** the app reads the screen and draws arrows. It never moves your mouse.

## Install

1. Download **pocket-gm.zip** from the **Releases** section of this page.
2. Right-click it and choose **Extract All**.
3. Open the `pocket-gm` folder and double-click **pocket-gm.exe**.

That's it: Stockfish and everything else is included. Windows 10 or 11, 64-bit.

Windows may say it doesn't recognise the app, because it isn't code-signed. Choose
**More info > Run anyway** if you downloaded it from here.

## Use

1. Open pocket-gm.
2. Start a **new** bot game at `chess.com/play/computer` and keep the board visible. The first time,
   pocket-gm learns what your pieces look like from the starting position, then remembers them.
3. Follow the arrows. The thickest one is the best move; dashed arrows show what may come next.

| Setting | Default | What it does |
|---|---|---|
| Thinking depth | 18 ply | How far ahead Stockfish looks |
| Time limit | 2 s | Longest search per position |
| Suggested moves | 5 | How many moves to show |
| Follow-up arrows | 4 ply | Dashed arrows after the best move |
| Arrow strength | 85% | How solid the arrows are |

## Troubleshooting

| Problem | Fix |
|---|---|
| It asks for a new bot game | It hasn't seen your pieces yet, or you changed your piece style. Start a new game |
| Stuck on "Looking for the chess board" | Make sure the board is visible and not minimised, with Windows display scaling at 100% |
| It never learns your pieces | A few styles blend into the board, such as Neon on green. Pick another piece or board style in chess.com |
| No arrows on the board | Another window may be covering it. The app's own view still shows them |
| Wrong side to move | Happens when joining mid-game. It corrects itself after the next move |

Settings and learned pieces are saved in `%LOCALAPPDATA%\pocket-gm` (or in `data` when run from source).

## Development

You need [Python 3.11](https://www.python.org/downloads/). Double-click `run.bat`: the first start
installs the packages and Stockfish. `debug.bat` runs the app with a console, and `build.ps1` makes
the release zip.

Design notes are in [REFERENCE.md](REFERENCE.md). Each file in `tests/` runs on its own. The tests
draw boards with chess.com's piece images, which aren't included: they go in
`bot/assets/pieces/<set>/` as `wk.png`, `wq.png` ... `bp.png`. The app doesn't need them.

## License

GPL-3.0, see [LICENSE](LICENSE). Other software used is listed in [THIRD-PARTY.md](THIRD-PARTY.md).
Not affiliated with chess.com.
