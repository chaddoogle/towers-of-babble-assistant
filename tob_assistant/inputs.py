"""Low-level mouse/keyboard via SendInput, with the game's input quirks built in.

Quirk: the game often ignores a plain click. A reliable click is
press -> move 1-4 px -> release.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import random
import time

user32 = ctypes.windll.user32

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0001, 0x0002, 0x0004
MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_VIRTUALDESK = 0x8000, 0x4000
KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE = 0x0002, 0x0008
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _U(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _U)]


def _send(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _mouse(flags: int, dx: int = 0, dy: int = 0) -> INPUT:
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx, dy, 0, flags, 0, 0)
    return i


def move(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def cursor() -> tuple[int, int]:
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def click(x: int, y: int, wiggle: int | None = None, hold: float = 0.06) -> None:
    """Press, nudge 1-4 px, release: the click style the game reliably accepts."""
    move(x, y)
    time.sleep(0.04)
    _send(_mouse(MOUSEEVENTF_LEFTDOWN))
    time.sleep(hold / 2)
    d = wiggle if wiggle is not None else random.randint(1, 4)
    move(x + d, y)
    time.sleep(hold / 2)
    _send(_mouse(MOUSEEVENTF_LEFTUP))
    time.sleep(0.05)


def _key(vk: int, up: bool = False) -> INPUT:
    scan = user32.MapVirtualKeyW(vk, 0)
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(vk, scan, KEYEVENTF_KEYUP if up else 0, 0, 0)
    return i


def tap(vk: int, delay: float = 0.03) -> None:
    _send(_key(vk))
    time.sleep(delay)
    _send(_key(vk, up=True))
    time.sleep(delay)


VK_RETURN, VK_BACK, VK_ESCAPE = 0x0D, 0x08, 0x1B


class UserInputWatcher:
    """Calls on_user_input() when the *user* presses a key or a mouse button.

    Uses low-level hooks, whose events carry an "injected" flag, so the bot's own
    SendInput clicks/keys are ignored. Mouse movement is ignored too (watching is fine).
    """

    WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
    WM_KEYDOWN, WM_SYSKEYDOWN = 0x0100, 0x0104
    MOUSE_DOWNS = {0x0201, 0x0204, 0x0207, 0x020B}  # left/right/middle/x button down
    LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01

    class KBD(ctypes.Structure):
        _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class MSLL(ctypes.Structure):
        _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]

    def __init__(self, on_user_input, ignore_vks: set[int] | None = None):
        import threading
        self.on_user_input = on_user_input
        self.ignore_vks = ignore_vks or set()
        self._tid = 0
        HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
        user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
        user32.CallNextHookEx.restype = ctypes.c_ssize_t
        user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
        user32.SetWindowsHookExW.restype = wt.HHOOK

        def kb(n, wp, lp):
            if n == 0 and wp in (self.WM_KEYDOWN, self.WM_SYSKEYDOWN):
                k = ctypes.cast(lp, ctypes.POINTER(self.KBD)).contents
                if not (k.flags & self.LLKHF_INJECTED) and k.vkCode not in self.ignore_vks:
                    self._fire("key")
            return user32.CallNextHookEx(None, n, wp, lp)

        def ms(n, wp, lp):
            if n == 0 and wp in self.MOUSE_DOWNS:
                m = ctypes.cast(lp, ctypes.POINTER(self.MSLL)).contents
                if not (m.flags & self.LLMHF_INJECTED):
                    self._fire("click")
            return user32.CallNextHookEx(None, n, wp, lp)

        self._procs = (HOOKPROC(kb), HOOKPROC(ms))  # keep references alive
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _fire(self, what: str) -> None:
        try:
            self.on_user_input(what)
        except Exception:
            pass

    def _run(self) -> None:
        kernel32 = ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        hk = user32.SetWindowsHookExW(self.WH_KEYBOARD_LL, self._procs[0], None, 0)
        hm = user32.SetWindowsHookExW(self.WH_MOUSE_LL, self._procs[1], None, 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        if hk:
            user32.UnhookWindowsHookEx(hk)
        if hm:
            user32.UnhookWindowsHookEx(hm)

    def close(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT


def type_word(word: str, delay: float = 0.04) -> None:
    for ch in word.upper():
        if "A" <= ch <= "Z":
            tap(ord(ch), delay)


def enter() -> None:
    tap(VK_RETURN)


def backspace(n: int) -> None:
    for _ in range(n):
        tap(VK_BACK, 0.02)
