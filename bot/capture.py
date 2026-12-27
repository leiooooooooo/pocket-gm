"""Screen and window capture helpers.

Two capture paths are provided:

* :class:`ScreenCapture` - fast desktop grabs with ``mss``.  Coordinates are
  absolute virtual-desktop pixels (negative on monitors left/above the main
  one).
* :func:`capture_window_bgr` - grabs a single top-level window with the Win32
  ``PrintWindow(PW_RENDERFULLCONTENT)`` call.  This returns the window's own
  pixels even when it is partly covered by other windows (including our arrow
  overlay), which is what the auto-detecting tracker prefers.

The app marks itself per-monitor DPI aware before Qt starts and the target
machine runs at 100% scaling, so Qt, mss, Win32 and mouse coordinates share
one physical pixel space.
"""
from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass

import numpy as np

from .config import BoardRect

PW_RENDERFULLCONTENT = 2
DWMWA_CLOAKED = 14

try:
    from mss import MSS as _MssClass  # newer mss releases
except Exception:  # pragma: no cover - older mss
    import mss as _mss_mod
    _MssClass = _mss_mod.mss


class ScreenCapture:
    def __init__(self) -> None:
        self._sct = _MssClass()
        self.monitors = self._sct.monitors
        self.virtual = dict(self._sct.monitors[0])

    def close(self) -> None:
        try:
            self._sct.close()
        except Exception:
            pass

    def virtual_rect(self) -> BoardRect:
        # Read again every time: monitors can be plugged in or change resolution.
        left, top, width, height = (ctypes.windll.user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        if width > 0 and height > 0:
            self.virtual = {"left": left, "top": top, "width": width, "height": height}
        v = self.virtual
        return BoardRect(int(v["left"]), int(v["top"]), int(v["width"]), int(v["height"]))

    def grab_virtual_bgr(self) -> np.ndarray:
        """Full virtual desktop as a BGR uint8 array."""
        raw = np.asarray(self._sct.grab(self.virtual))
        return np.ascontiguousarray(raw[:, :, :3])

    def grab_rect_bgr(self, rect: BoardRect) -> np.ndarray:
        """Grab an absolute screen rectangle as BGR uint8."""
        region = {
            "left": int(rect.x),
            "top": int(rect.y),
            "width": int(rect.w),
            "height": int(rect.h),
        }
        raw = np.asarray(self._sct.grab(region))
        return np.ascontiguousarray(raw[:, :, :3])


# --------------------------------------------------------------------------
# Win32 window capture
# --------------------------------------------------------------------------

@dataclass
class WindowInfo:
    hwnd: int
    rect: BoardRect        # window rectangle in virtual-screen coordinates
    title: str
    pid: int
    class_name: str = ""
    z: int = 0             # enumeration order; 0 = topmost in z-order


class _Win32:
    """Lazy ctypes bindings for the handful of Win32 calls used here."""

    _instance: "_Win32 | None" = None

    def __init__(self) -> None:
        from ctypes import wintypes

        self.wintypes = wintypes

        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", wintypes.DWORD),
                ("biWidth", wintypes.LONG),
                ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD),
            ]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

        self.RECT = RECT
        self.BITMAPINFO = BITMAPINFO
        self.BITMAPINFOHEADER = BITMAPINFOHEADER

        u = ctypes.WinDLL("user32", use_last_error=True)
        g = ctypes.WinDLL("gdi32", use_last_error=True)
        try:
            dwm = ctypes.WinDLL("dwmapi", use_last_error=True)
        except OSError:  # pragma: no cover
            dwm = None
        self.u, self.g, self.dwm = u, g, dwm

        hwnd = ctypes.c_void_p
        u.GetWindowRect.argtypes = [hwnd, ctypes.POINTER(RECT)]
        u.GetWindowRect.restype = wintypes.BOOL
        u.GetWindowDC.argtypes = [hwnd]
        u.GetWindowDC.restype = ctypes.c_void_p
        u.ReleaseDC.argtypes = [hwnd, ctypes.c_void_p]
        u.ReleaseDC.restype = ctypes.c_int
        u.PrintWindow.argtypes = [hwnd, ctypes.c_void_p, wintypes.UINT]
        u.PrintWindow.restype = wintypes.BOOL
        u.IsWindow.argtypes = [hwnd]
        u.IsWindow.restype = wintypes.BOOL
        u.IsWindowVisible.argtypes = [hwnd]
        u.IsWindowVisible.restype = wintypes.BOOL
        u.IsIconic.argtypes = [hwnd]
        u.IsIconic.restype = wintypes.BOOL
        u.GetWindowTextLengthW.argtypes = [hwnd]
        u.GetWindowTextLengthW.restype = ctypes.c_int
        u.GetWindowTextW.argtypes = [hwnd, wintypes.LPWSTR, ctypes.c_int]
        u.GetWindowTextW.restype = ctypes.c_int
        u.GetClassNameW.argtypes = [hwnd, wintypes.LPWSTR, ctypes.c_int]
        u.GetClassNameW.restype = ctypes.c_int
        u.GetWindowThreadProcessId.argtypes = [hwnd, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, hwnd, wintypes.LPARAM)
        u.EnumWindows.argtypes = [self.EnumProc, wintypes.LPARAM]
        u.EnumWindows.restype = wintypes.BOOL
        u.GetWindow.argtypes = [hwnd, wintypes.UINT]
        u.GetWindow.restype = ctypes.c_void_p
        u.WindowFromPoint.argtypes = [wintypes.POINT]
        u.WindowFromPoint.restype = ctypes.c_void_p
        u.GetAncestor.argtypes = [hwnd, wintypes.UINT]
        u.GetAncestor.restype = ctypes.c_void_p

        g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        g.CreateCompatibleDC.restype = ctypes.c_void_p
        g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        g.CreateCompatibleBitmap.restype = ctypes.c_void_p
        g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        g.SelectObject.restype = ctypes.c_void_p
        g.DeleteObject.argtypes = [ctypes.c_void_p]
        g.DeleteObject.restype = wintypes.BOOL
        g.DeleteDC.argtypes = [ctypes.c_void_p]
        g.DeleteDC.restype = wintypes.BOOL
        g.GetDIBits.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.UINT,
            ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ]
        g.GetDIBits.restype = ctypes.c_int
        if dwm is not None:
            dwm.DwmGetWindowAttribute.argtypes = [hwnd, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
            dwm.DwmGetWindowAttribute.restype = ctypes.c_long

    @classmethod
    def get(cls) -> "_Win32 | None":
        if sys.platform != "win32":
            return None
        if cls._instance is None:
            try:
                cls._instance = cls()
            except Exception:
                return None
        return cls._instance


def get_window_rect(hwnd: int) -> BoardRect | None:
    """Window rectangle in virtual-screen coordinates, or None."""
    w = _Win32.get()
    if w is None or not hwnd:
        return None
    rc = w.RECT()
    if not w.u.GetWindowRect(ctypes.c_void_p(int(hwnd)), ctypes.byref(rc)):
        return None
    return BoardRect(int(rc.left), int(rc.top), int(rc.right - rc.left), int(rc.bottom - rc.top))


def window_exists(hwnd: int) -> bool:
    w = _Win32.get()
    if w is None or not hwnd:
        return False
    return bool(w.u.IsWindow(ctypes.c_void_p(int(hwnd))))


def capture_window_bgr(hwnd: int, rect: BoardRect | None = None) -> np.ndarray | None:
    """Render a top-level window into a BGR image using PrintWindow.

    ``rect`` may pass a just-queried window rectangle; the captured image is
    always that rectangle's size.  Returns None when the window cannot be
    captured (closed, minimized, or the capture returned nothing useful).
    """
    w = _Win32.get()
    if w is None or not hwnd:
        return None
    if not w.u.IsWindow(ctypes.c_void_p(int(hwnd))):
        return None
    if w.u.IsIconic(ctypes.c_void_p(int(hwnd))):
        return None
    if rect is None:
        rect = get_window_rect(hwnd)
    if rect is None:
        return None
    width, height = rect.w, rect.h
    if width < 16 or height < 16 or width > 12000 or height > 12000:
        return None

    hwnd_c = ctypes.c_void_p(int(hwnd))
    hdc_win = w.u.GetWindowDC(hwnd_c)
    if not hdc_win:
        return None
    mem_dc = None
    bmp = None
    old = None
    try:
        mem_dc = w.g.CreateCompatibleDC(hdc_win)
        bmp = w.g.CreateCompatibleBitmap(hdc_win, width, height)
        if not mem_dc or not bmp:
            return None
        old = w.g.SelectObject(mem_dc, bmp)
        ok = bool(w.u.PrintWindow(hwnd_c, mem_dc, PW_RENDERFULLCONTENT))
        if not ok:
            ok = bool(w.u.PrintWindow(hwnd_c, mem_dc, 0))
        if not ok:
            return None
        bmi = w.BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(w.BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down rows
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        buf = ctypes.create_string_buffer(width * height * 4)
        rows = w.g.GetDIBits(mem_dc, bmp, 0, height, buf, ctypes.byref(bmi), 0)
        if rows != height:
            return None
        arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4)
        return np.ascontiguousarray(arr[:, :, :3])
    finally:
        try:
            if old and mem_dc:
                w.g.SelectObject(mem_dc, old)
        except Exception:
            pass
        if bmp:
            w.g.DeleteObject(bmp)
        if mem_dc:
            w.g.DeleteDC(mem_dc)
        w.u.ReleaseDC(hwnd_c, hdc_win)


def enumerate_windows(exclude_pid: int | None = None) -> list[WindowInfo]:
    """Visible top-level windows in z-order (topmost first).

    Skips minimized, cloaked and tiny windows and, when given, windows owned by
    ``exclude_pid`` (used to ignore our own control window and overlay).
    """
    w = _Win32.get()
    if w is None:
        return []
    u = w.u
    wt = w.wintypes
    if exclude_pid is None:
        exclude_pid = os.getpid()
    found: list[WindowInfo] = []
    order = 0

    @w.EnumProc
    def _cb(hwnd, _lparam):
        nonlocal order
        if not hwnd:
            return True
        h = ctypes.c_void_p(int(hwnd))
        order += 1
        try:
            if not u.IsWindowVisible(h) or u.IsIconic(h):
                return True
            pid = wt.DWORD(0)
            u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            if int(pid.value) == int(exclude_pid):
                return True
            if w.dwm is not None:
                cloaked = wt.DWORD(0)
                hr = w.dwm.DwmGetWindowAttribute(h, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
                if hr == 0 and cloaked.value:
                    return True
            rect = get_window_rect(int(hwnd))
            if rect is None or rect.w < 200 or rect.h < 200:
                return True
            tlen = u.GetWindowTextLengthW(h)
            title = ""
            if tlen > 0:
                buf = ctypes.create_unicode_buffer(tlen + 2)
                u.GetWindowTextW(h, buf, tlen + 2)
                title = buf.value
            cbuf = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(h, cbuf, 256)
            found.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    rect=rect,
                    title=title,
                    pid=int(pid.value),
                    class_name=cbuf.value,
                    z=order,
                )
            )
        except Exception:
            return True
        return True

    try:
        u.EnumWindows(_cb, 0)
    except Exception:
        pass
    return found


class DesktopCapture:
    """Default live-desktop capture backend used by the play worker.

    Window frames come from ``PrintWindow`` (clean, unobstructed by our
    overlay); the whole virtual desktop is grabbed with ``mss`` as fallback.
    """

    def __init__(self, exclude_pid: int | None = None):
        self.screen = ScreenCapture()
        self.exclude_pid = os.getpid() if exclude_pid is None else int(exclude_pid)

    def virtual_rect(self) -> BoardRect:
        return self.screen.virtual_rect()

    def enumerate_windows(self) -> list[WindowInfo]:
        return enumerate_windows(self.exclude_pid)

    def window_rect(self, hwnd: int) -> BoardRect | None:
        """Current rectangle of a usable window; None once closed or minimised."""
        w = _Win32.get()
        if w is None or not window_exists(hwnd):
            return None
        if w.u.IsIconic(ctypes.c_void_p(int(hwnd))):
            return None  # minimised windows still report a rect near -32000
        return get_window_rect(int(hwnd))

    def is_covered(self, hwnd: int, rect: BoardRect) -> bool:
        """True when other windows hide most of ``rect`` of this window.

        Our arrow overlay is click-through, so hit-testing looks past it.
        """
        w = _Win32.get()
        if w is None:
            return False
        hidden = 0
        for fx, fy in ((0.5, 0.5), (0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)):
            point = w.wintypes.POINT(int(rect.x + rect.w * fx), int(rect.y + rect.h * fy))
            top = w.u.WindowFromPoint(point)
            root = w.u.GetAncestor(ctypes.c_void_p(top), 2) if top else None  # GA_ROOT
            hidden += root != int(hwnd)
        return hidden >= 3

    def capture_window(self, hwnd: int) -> tuple[np.ndarray, BoardRect] | None:
        """Return ``(image_bgr, window_rect)`` for a window, or None."""
        rect = get_window_rect(int(hwnd))
        if rect is None:
            return None
        img = capture_window_bgr(int(hwnd), rect)
        if img is None or img.shape[0] != rect.h or img.shape[1] != rect.w:
            return None
        return img, rect

    def grab_virtual(self) -> np.ndarray:
        """Whole desktop, with our own control window blanked out.

        The control window shows a live copy of the board; without this the
        desktop search could lock on to that copy instead of the real game.
        """
        img = self.screen.grab_virtual_bgr()
        origin = self.screen.virtual_rect()
        for info in enumerate_windows(exclude_pid=0):
            if info.pid != self.exclude_pid:
                continue
            x0, y0 = max(0, info.rect.x - origin.x), max(0, info.rect.y - origin.y)
            x1, y1 = info.rect.x + info.rect.w - origin.x, info.rect.y + info.rect.h - origin.y
            if x1 > x0 and y1 > y0:
                img[y0:y1, x0:x1] = 0
        return img

    def grab_rect(self, rect: BoardRect) -> np.ndarray:
        return self.screen.grab_rect_bgr(rect)

    def close(self) -> None:
        try:
            self.screen.close()
        except Exception:
            pass
