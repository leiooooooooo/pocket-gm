"""Entry point for pocket-gm."""
from __future__ import annotations

import os
import sys
import traceback

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


def _enable_windows_dpi_awareness() -> None:
    """Make screen capture, Qt geometry and mouse coordinates share physical pixels."""
    if sys.platform != "win32":
        return
    import ctypes

    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2. Fails harmlessly if already set.
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _install_excepthook() -> None:
    def hook(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        try:
            from bot.config import DATA_DIR

            log_path = os.path.join(DATA_DIR, "error.log")
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except Exception:
            pass
        try:
            sys.stderr.write(text)
            sys.stderr.flush()
        except Exception:
            pass

    sys.excepthook = hook


def _message(text: str) -> None:
    import ctypes

    from bot.config import APP_NAME

    ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x40040)  # information, on top


def _app_window(user, title: str):
    """Handle of our own window with this title (Explorer folders can share the name)."""
    import ctypes

    hwnd = None
    while True:
        hwnd = user.FindWindowExW(None, ctypes.c_void_p(hwnd), None, title)
        if not hwnd:
            return None
        name = ctypes.create_unicode_buffer(64)
        user.GetClassNameW(ctypes.c_void_p(hwnd), name, 64)
        if name.value.startswith("Qt"):
            return hwnd


def _already_running() -> bool:
    """Bring an existing instance to the front instead of starting a second one.

    A second copy would draw duplicate arrows and could mistake the first one's
    live view for the game.  The two versions share this lock for the same reason.
    """
    if sys.platform != "win32":
        return False
    import ctypes

    from bot.config import ALL_APP_NAMES, APP_NAME

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    # Kept open until the process exits.
    if kernel.CreateMutexW(None, False, "pocket-gm.SingleInstance") and ctypes.get_last_error() != 183:
        return False
    user = ctypes.WinDLL("user32")
    user.FindWindowExW.restype = ctypes.c_void_p
    for title in (APP_NAME, *(n for n in ALL_APP_NAMES if n != APP_NAME)):
        hwnd = _app_window(user, title)
        if hwnd is None:
            continue
        if title == APP_NAME:
            user.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
            user.SetForegroundWindow(ctypes.c_void_p(hwnd))
        else:
            _message(f'"{title}" is already open. Close it first, then open "{APP_NAME}".')
        return True
    _message("pocket-gm is already running or still starting. If you can't see it, wait a moment and try again.")
    return True


def main() -> int:
    _enable_windows_dpi_awareness()
    _install_excepthook()
    if _already_running():
        return 0

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from bot.config import APP_NAME, DATA_DIR, ConfigStore
    from bot.mainwindow import MainWindow
    from bot.theme import STYLESHEET

    if sys.platform == "win32":
        import ctypes

        # Gives the app its own taskbar button and icon instead of Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME.replace(" ", "-"))
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("pocket-gm")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)

    try:
        store = ConfigStore()
    except OSError as exc:
        _message(f"pocket-gm cannot save its settings in {DATA_DIR}.\n\n{exc}")
        return 1
    window = MainWindow(store)
    # Dock at the right edge, clear of the board on a typical chess.com page.
    area = app.primaryScreen().availableGeometry()
    window.resize(window.width(), min(window.height(), area.height() - 48))
    window.move(area.right() - window.width() - 12, area.top() + 8)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
