"""Find the Towers of Babble window, capture it, and map 1456x819 design coords to screen."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass

from PIL import Image, ImageGrab

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Physical-pixel coordinates everywhere (screenshots, SetCursorPos, tk geometry).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
except Exception:  # pragma: no cover - older Windows
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

DESIGN_W, DESIGN_H = 1456, 819
PROCESS_NAME = "towersofbabble.exe"


@dataclass
class GameWindow:
    hwnd: int
    left: int
    top: int
    width: int
    height: int

    last_native: Image.Image | None = None

    def native_crop(self, box: tuple[float, float, float, float]) -> Image.Image | None:
        """Crop a design-space box from the last full-resolution capture."""
        if self.last_native is None:
            return None
        k = self.last_native.width / DESIGN_W
        return self.last_native.crop(tuple(int(v * k) for v in box))

    @property
    def sx(self) -> float:
        return self.width / DESIGN_W

    @property
    def sy(self) -> float:
        return self.height / DESIGN_H

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Design coords (1456x819 client area) -> absolute screen pixels."""
        return round(self.left + x * self.sx), round(self.top + y * self.sy)

    def capture(self) -> Image.Image:
        """Client area, resized to the 1456x819 design resolution.

        Uses PrintWindow so the game is captured even when other windows
        (including this overlay) cover it; falls back to a screen grab.
        """
        img = _print_window(self.hwnd)
        if img is not None:
            img = _crop_letterbox(img, self)
            self.last_native = img  # full resolution, for tiny HUD text
        else:
            img = ImageGrab.grab(
                bbox=(self.left, self.top, self.left + self.width, self.top + self.height),
                all_screens=True,
            )
        if img.size != (DESIGN_W, DESIGN_H):
            img = img.resize((DESIGN_W, DESIGN_H), Image.LANCZOS)
        return img

    def is_foreground(self) -> bool:
        return user32.GetForegroundWindow() == self.hwnd

    def focus(self) -> None:
        user32.SetForegroundWindow(self.hwnd)


gdi32 = ctypes.windll.gdi32


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD),
    ]


def _print_window(hwnd: int) -> Image.Image | None:
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right, r.bottom
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    mem = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        # PW_CLIENTONLY | PW_RENDERFULLCONTENT: works for DirectX windows on Win 8.1+
        if not user32.PrintWindow(hwnd, mem, 1 | 2):
            return None
        bi = _BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(bi)
        bi.biWidth, bi.biHeight = w, -h
        bi.biPlanes, bi.biBitCount = 1, 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bi), 0)
        img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
        # An all-black frame means the capture failed (e.g. exclusive fullscreen).
        if img.getbbox() is None:
            return None
        return img
    finally:
        gdi32.SelectObject(mem, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(hwnd, hdc)


def _crop_letterbox(img: Image.Image, g: "GameWindow") -> Image.Image:
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(g.hwnd, ctypes.byref(pt))
    ox, oy = g.left - pt.x, g.top - pt.y
    if (ox, oy) == (0, 0) and img.size == (g.width, g.height):
        return img
    return img.crop((ox, oy, ox + g.width, oy + g.height))


def _process_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1].lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def _find_hwnd() -> int | None:
    found: list[int] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if _process_name(pid.value) == PROCESS_NAME:
            r = wt.RECT()
            user32.GetClientRect(hwnd, ctypes.byref(r))
            if r.right - r.left > 200:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return found[0] if found else None


def find_game() -> GameWindow | None:
    hwnd = _find_hwnd()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    w, h = r.right - r.left, r.bottom - r.top
    # Letterbox guard: the game renders 16:9; if the client is wider/taller, centre it.
    target = DESIGN_W / DESIGN_H
    left, top = pt.x, pt.y
    if h and abs(w / h - target) > 0.01:
        if w / h > target:
            nw = round(h * target)
            left += (w - nw) // 2
            w = nw
        else:
            nh = round(w / target)
            top += (h - nh) // 2
            h = nh
    return GameWindow(hwnd, left, top, w, h)
