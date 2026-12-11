"""Global hotkeys via RegisterHotKey (no admin rights or extra packages needed)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from typing import Callable

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MOD_NOREPEAT = 0x4000

VK = {"F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79}


class Hotkeys:
    def __init__(self, bindings: dict[str, Callable[[], None]]):
        self.bindings = bindings
        self.failed: list[str] = []
        self._tid = 0
        self._ready = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()
        self._ready.wait(2)

    def _run(self) -> None:
        self._tid = kernel32.GetCurrentThreadId()
        ids: dict[int, Callable[[], None]] = {}
        for i, (key, fn) in enumerate(self.bindings.items(), start=1):
            if user32.RegisterHotKey(None, i, MOD_NOREPEAT, VK[key]):
                ids[i] = fn
            else:
                self.failed.append(key)
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in ids:
                try:
                    ids[msg.wParam]()
                except Exception:
                    pass
        for i in ids:
            user32.UnregisterHotKey(None, i)

    def close(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
