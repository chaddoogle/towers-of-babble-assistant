"""Always-on-top, semi-transparent overlay with word suggestions."""
from __future__ import annotations

import queue
import random
import threading
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path

from .autoplay import AutoPlayer
from .engine import Engine, Snapshot
from .hotkeys import Hotkeys
from .knowledge import ROLE_TIPS, TIPS

BG, FG, DIM, ACC, GOOD, WARN = "#14161c", "#e8e6e3", "#8a8f98", "#f0a030", "#6cc070", "#e06060"
ROLE_COL = {"tower": "#f08a5d", "harvester": "#7ac74f", "mod (adj)": "#6fa8dc", "mod (verb)": "#a98be0"}


class Overlay:
    def __init__(self, engine: Engine, refresh_s: float = 3.0, alpha: float = 0.9):
        self.engine = engine
        self.refresh_ms = int(refresh_s * 1000)
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self.tip_i = random.randrange(len(TIPS))
        self.log_lines: list[str] = []
        self.auto = AutoPlayer(engine, log=lambda m: self.events.put(("log", m)))

        self.root = tk.Tk()
        self.root.title("Towers of Babble Assistant")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", alpha)
        self.root.configure(bg=BG)
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"+{sw - 560}+60")

        self.f = tkfont.Font(family="Segoe UI", size=10)
        self.fb = tkfont.Font(family="Segoe UI", size=10, weight="bold")
        self.fm = tkfont.Font(family="Consolas", size=10)
        self.fr = tkfont.Font(family="Consolas", size=16, weight="bold")

        bar = tk.Frame(self.root, bg="#22252d")
        bar.pack(fill="x")
        tk.Label(bar, text=" Towers of Babble Assistant", bg="#22252d", fg=ACC, font=self.fb).pack(side="left")
        tk.Button(bar, text="✕", command=self.quit, bg="#22252d", fg=DIM, bd=0, font=self.f,
                  activebackground=WARN).pack(side="right", padx=2)
        tk.Button(bar, text="⟳", command=self.refresh_now, bg="#22252d", fg=FG, bd=0, font=self.f).pack(side="right", padx=2)
        self.auto_btn = tk.Button(bar, text="Auto: OFF", command=self.toggle_auto, bg="#22252d", fg=DIM, bd=0, font=self.f)
        self.auto_btn.pack(side="right", padx=6)
        for w in (bar,) + tuple(bar.winfo_children()[:1]):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag)

        body = tk.Frame(self.root, bg=BG, padx=10, pady=6)
        body.pack(fill="both")
        self.rack_lbl = tk.Label(body, text="…", bg=BG, fg=FG, font=self.fr, anchor="w")
        self.rack_lbl.pack(fill="x")
        self.list = tk.Text(body, width=64, height=10, bg=BG, fg=FG, bd=0, font=self.fm, wrap="none",
                            highlightthickness=0, cursor="arrow")
        self.list.pack(fill="x", pady=(4, 2))
        for role, col in ROLE_COL.items():
            self.list.tag_config(role, foreground=col)
        self.list.tag_config("dim", foreground=DIM)
        self.list.tag_config("word", foreground=FG, font=tkfont.Font(family="Consolas", size=10, weight="bold"))
        self.list.tag_config("star", foreground=ACC)
        self.extra = tk.Label(body, text="", bg=BG, fg=FG, font=self.f, justify="left", anchor="w", wraplength=520)
        self.extra.pack(fill="x")
        self.tip = tk.Label(body, text="", bg=BG, fg=GOOD, font=self.f, justify="left", anchor="w", wraplength=520)
        self.tip.pack(fill="x", pady=(4, 0))
        self.status = tk.Label(body, text="", bg=BG, fg=DIM, font=self.f, justify="left", anchor="w", wraplength=520)
        self.status.pack(fill="x", pady=(4, 0))

        self.hotkeys = Hotkeys({
            "F6": lambda: self.events.put(("anchor", None)),
            "F7": lambda: self.events.put(("hide", None)),
            "F8": lambda: self.events.put(("refresh", None)),
            "F9": lambda: self.events.put(("debug", None)),
            "F10": lambda: self.events.put(("auto", None)),
        })
        if self.hotkeys.failed:
            self._log("Hotkeys in use elsewhere: " + ", ".join(self.hotkeys.failed))
        self._log("F8 refresh · F10 autoplay · F7 hide · F6 set drop anchor · F9 debug capture")
        self.root.after(200, self._pump)
        self.root.after(300, self.refresh_now)
        self.root.after(15000, self._rotate_tip)

    # ---- window plumbing ------------------------------------------------------------------
    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def quit(self):
        self.auto.stop()
        self.hotkeys.close()
        self.root.destroy()

    def run(self):
        self.root.mainloop()

    def _log(self, msg: str):
        self.log_lines = (self.log_lines + [msg])[-3:]
        self.status.config(text="\n".join(self.log_lines))

    def _rotate_tip(self):
        self.tip_i = (self.tip_i + 1) % len(TIPS)
        self.tip.config(text="Tip: " + TIPS[self.tip_i])
        self.root.after(15000, self._rotate_tip)

    def _pump(self):
        try:
            while True:
                kind, val = self.events.get_nowait()
                if kind == "snap":
                    self._render(val)
                elif kind == "log":
                    self._log(val)
                    self._update_auto_btn()
                elif kind == "refresh":
                    self.refresh_now()
                elif kind == "auto":
                    self.toggle_auto()
                elif kind == "hide":
                    if self.root.state() == "withdrawn":
                        self.root.deiconify()
                        self.root.attributes("-topmost", True)
                    else:
                        self.root.withdraw()
                elif kind == "anchor":
                    self.auto.set_anchor_from_cursor()
                elif kind == "debug":
                    threading.Thread(target=self._debug, daemon=True).start()
        except queue.Empty:
            pass
        self.root.after(150, self._pump)

    # ---- actions --------------------------------------------------------------------------
    def toggle_auto(self):
        self.auto.toggle()
        self._update_auto_btn()

    def _update_auto_btn(self):
        on = self.auto.running
        self.auto_btn.config(text="Auto: ON" if on else "Auto: OFF", fg=WARN if on else DIM)

    def _debug(self):
        p = self.engine.save_debug(Path(__file__).resolve().parent.parent / "debug")
        self.events.put(("log", f"Saved {p.name}" if p else "Game window not found"))

    def refresh_now(self):
        if self.busy or self.auto.running:  # autoplay drives refreshes itself
            if self.auto.running:
                self.events.put(("snap", self.engine.snap))
            return
        self.busy = True

        def work():
            try:
                self.events.put(("snap", self.engine.refresh()))
            finally:
                self.busy = False

        threading.Thread(target=work, daemon=True).start()

    def _schedule(self):
        self.root.after(self.refresh_ms, self._tick)

    def _tick(self):
        self.refresh_now()
        self._schedule()

    # ---- rendering ------------------------------------------------------------------------
    def _render(self, s: Snapshot):
        if not hasattr(self, "_scheduled"):
            self._scheduled = True
            self._schedule()
        t = self.list
        t.config(state="normal")
        t.delete("1.0", "end")
        if s.error:
            self.rack_lbl.config(text="—", fg=DIM)
            t.insert("end", s.error, "dim")
            self.extra.config(text="")
            t.config(state="disabled")
            return
        if len(s.rack) < 3 and s.loadout:
            lo = s.loadout
            self.rack_lbl.config(text=f"Loadout: {lo['level'] or ''}", fg=ACC)
            t.insert("end", f"Take these {lo['slots']}:\n", "dim")
            for word, kind, summary in lo["picks"]:
                t.insert("end", "▶ ", "star")
                t.insert("end", f"{word:<12}", "word")
                t.insert("end", f"{kind:<10}", "tower")
                t.insert("end", summary[:36] + "\n")
            t.insert("end", "\nPicks favour power but mix roles (aura / multishot / splash / damage).", "dim")
            self.extra.config(text=lo["info"][:120])
            t.config(state="disabled")
            return
        if len(s.rack) < 3:
            self.rack_lbl.config(text="(no rack visible)", fg=DIM)
            t.insert("end", "Waiting for a rack: start a level, or press F8 to re-read.", "dim")
            self.extra.config(text=self._inv_text(s))
            t.config(state="disabled")
            return
        self.rack_lbl.config(text=" ".join(s.rack), fg=FG)
        if not s.suggestions:
            t.insert("end", "No valid 3+ letter word in this rack.", "dim")
        for i, sug in enumerate(s.suggestions):
            u = sug.unit
            star = "★" if (u.known or u.word in self.engine.dict.top_picks) else " "
            t.insert("end", star, "star")
            t.insert("end", f"{u.word.upper():<16}", "word")
            t.insert("end", f"{u.role:<11}", u.role)
            t.insert("end", f"{sug.score:>5.0f}  ", "dim")
            t.insert("end", (u.summary()[:30]) + "\n")
        t.config(state="disabled")
        lines = []
        if s.relic_offer:
            offers, pick = s.relic_offer
            if pick:
                lines.append(f"RELIC: take {pick.name}  (" + ", ".join(f"{o.name} {o.score:.1f}" for o in offers) + ")")
        if s.relics:
            lines.append("Relics: " + ", ".join(s.relics) + ". Word scores include their effects.")
        if s.economy:
            _, buys, hint = s.economy
            if buys:
                lines.append("BUY FIRST, then type words: " + " → ".join(r for _, r in buys))
            elif hint:
                lines.append(hint)
        top = s.suggestions[0] if s.suggestions else None
        if s.known_best and (not top or s.known_best.word != top.word):
            kb = s.known_best
            lines.append(f"★ Known strong: {kb.word.upper()} ({kb.unit.role}, {kb.score:.0f}): {kb.unit.summary()[:60]}")
        total, plan = s.plan
        if plan:
            used = sum(len(p.word) for p in plan)
            clear = "  ✔ CLEARS RACK" if used == len(s.rack) else f"  ({used}/{len(s.rack)} tiles)"
            lines.append(f"Wave plan: {' + '.join(p.word.upper() for p in plan)}{clear}")
        elif s.pairs:
            _, used, a, b = s.pairs[0]
            lines.append(f"Rack clear: {a.word.upper()} + {b.word.upper()}  ({used}/{len(s.rack)} letters)")
        for mw, tower, board, bonus in s.meta[:2]:
            lines.append(f"Meta: {tower} + your {'/'.join(board)} towers in a line → {mw} ({bonus[:40]})")
        if top:
            if top.unit.kind == "TOWER":
                pr = AutoPlayer.placement_role(top.unit)
                lines.append(f"{top.word.upper()}: " + {
                    "tank": "tank. Put it on the spawn side of your cluster to shield the others.",
                    "damage": "damage. Tuck it behind your tanks, touching the cluster.",
                    "aura": "aura. Put it in the middle so the aura covers every neighbour.",
                }[pr])
            else:
                lines.append(ROLE_TIPS.get(top.unit.role, ""))
        inv = self._inv_text(s)
        if inv:
            lines.append(inv)
        self.extra.config(text="\n".join(l for l in lines if l))
        if not self.tip.cget("text"):
            self.tip.config(text="Tip: " + TIPS[self.tip_i])

    def _inv_text(self, s: Snapshot) -> str:
        items = []
        for w in s.inventory:
            u = self.engine.dict.get(w)
            items.append(f"{w} ({u.role})" if u else w)
        return ("Inventory: " + ", ".join(items) + ". Deploy these.") if items else ""
