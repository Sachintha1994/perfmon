"""Colour the native Windows title bar to match PerfMon's current style.

Uses the Desktop Window Manager (dwmapi.dll, part of Windows):
- Windows 10 1809+ / 11: immersive dark mode (dark title bar, light text).
- Windows 11 (build 22000+): exact caption, text and border colours.
Everywhere else (older Windows, Linux tests) every call is a harmless no-op.
The window keeps its normal frame, so Snap, resize, maximise and the system
buttons all keep working exactly as before.
"""
import ctypes
import os
import re
import sys

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_USE_IMMERSIVE_DARK_MODE_OLD = 19  # Windows 10 1809 – 1909
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36

SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER = 0x1, 0x2, 0x4
SWP_NOACTIVATE, SWP_FRAMECHANGED, SWP_ASYNCWINDOWPOS = 0x10, 0x20, 0x4000

# the default style (Aurora, dark): used before the page has told us its colours
DEFAULT = {"bg": "#060814", "fg": "#eef1ff", "dark": True}

_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")
_hwnd = None


def parse_hex(value):
    """'#1a2b3c' -> (0x1a, 0x2b, 0x3c); anything else -> None."""
    m = _HEX.match(str(value or "").strip())
    if not m:
        return None
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def colorref(rgb):
    """Windows COLORREF is 0x00BBGGRR."""
    r, g, b = rgb
    return r | (g << 8) | (b << 16)


def _supported():
    return sys.platform == "win32" and hasattr(ctypes, "windll")


def _build():
    try:
        return sys.getwindowsversion().build
    except Exception:
        return 0


def find_window(title):
    """HWND of this process's top-level window with exactly this title (visible or not)."""
    global _hwnd
    if not _supported():
        return None
    user32 = ctypes.windll.user32
    if _hwnd and user32.IsWindow(_hwnd):
        return _hwnd
    pid = os.getpid()
    found = []
    proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def cb(hwnd, _):
        owner = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(owner))
        if owner.value == pid:
            n = user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(ctypes.c_void_p(hwnd), buf, n + 1)
            if buf.value == title:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(proc(cb), None)
    _hwnd = found[0] if found else None
    return _hwnd


def _set(hwnd, attr, value):
    v = ctypes.c_int(value)
    return ctypes.windll.dwmapi.DwmSetWindowAttribute(
        ctypes.c_void_p(hwnd), ctypes.c_uint(attr), ctypes.byref(v), ctypes.sizeof(v)) == 0


def apply(title, bg=None, fg=None, dark=None):
    """Colour the title bar of the window called `title`. Returns True if anything was applied.
    bg/fg are '#rrggbb' strings; bad values fall back to the default style."""
    if not _supported():
        return False
    bg_rgb = parse_hex(bg) or parse_hex(DEFAULT["bg"])
    fg_rgb = parse_hex(fg) or parse_hex(DEFAULT["fg"])
    if dark is None:  # guess from the background's brightness
        r, g, b = bg_rgb
        dark = (0.299 * r + 0.587 * g + 0.114 * b) < 128
    hwnd = find_window(title)
    if not hwnd:
        return False
    try:
        ok = _set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, int(bool(dark))) \
            or _set(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE_OLD, int(bool(dark)))
        if _build() >= 22000:  # Windows 11: exact colours
            ok = _set(hwnd, DWMWA_CAPTION_COLOR, colorref(bg_rgb)) or ok
            ok = _set(hwnd, DWMWA_TEXT_COLOR, colorref(fg_rgb)) or ok
            ok = _set(hwnd, DWMWA_BORDER_COLOR, colorref(bg_rgb)) or ok
        # make Windows 10 repaint the frame now (async: never blocks on the GUI thread)
        ctypes.windll.user32.SetWindowPos(
            ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
            SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_ASYNCWINDOWPOS)
    except Exception:
        return False
    return ok
