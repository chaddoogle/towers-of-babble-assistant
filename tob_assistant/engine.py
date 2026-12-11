"""Capture -> OCR -> solve. Shared by the overlay and autoplay."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

import re

from . import economy, gamewin, loadout, meta, ocr, relics
from .gamelog import WAVE_BOX, GameLogger
from .words import Dictionary, Suggestion

OWNED_BOX = (0, 625, 370, 668)  # owned-relic labels in the map's bottom-left corner
MAP_BADGE_WORDS = {"DOUBLE", "STUN", "HRVST", "HARVEST", "SPEED", "SHRED", "HEAL", "AURA", "DAMAGE", "SHOW", "HIDE"}


@dataclass
class Snapshot:
    time: float = 0.0
    game_found: bool = False
    rack: str = ""
    suggestions: list[Suggestion] = field(default_factory=list)
    known_best: Suggestion | None = None
    pairs: list = field(default_factory=list)
    plan: tuple = (0.0, [])  # (total power, [Suggestion]) best disjoint word set for this rack
    loadout: dict | None = None  # loadout-screen picks when that screen is open
    placed: list[str] = field(default_factory=list)  # buildings played this level
    meta: list = field(default_factory=list)  # meta-word ideas
    economy: tuple | None = None  # (Panel, purchases to make now, saving hint)
    relics: list[str] = field(default_factory=list)  # relics owned this level
    relic_offer: tuple | None = None  # (offers, recommended) while "Choose a Relic" is open
    inventory: list[str] = field(default_factory=list)
    error: str = ""


class Engine:
    def __init__(self, dictionary: Dictionary | None = None, top_n: int = 8, logger: GameLogger | None = None):
        self.dict = dictionary or Dictionary()
        self.top_n = top_n
        self.logger = logger or GameLogger()
        self._rack_sig = None
        self._rack_cache = ""
        self._loadout_sig = None
        self._loadout_cache = None
        self._eco_sig = None
        self._eco_cache = None
        self._owned_sig = None
        self._solved_key = None
        self._relics_level: str | None = None
        self.relics_owned: list[str] = []
        self.game: gamewin.GameWindow | None = None
        self.frame: Image.Image | None = None
        self.snap = Snapshot()
        self.lock = threading.Lock()

    def capture(self) -> Image.Image | None:
        self.game = gamewin.find_game()
        if not self.game:
            return None
        self.frame = self.game.capture()
        return self.frame

    # ---- relics -----------------------------------------------------------------------------
    def add_relic(self, name: str) -> None:
        self._sync_relic_level()
        if name and name not in self.relics_owned:
            self.relics_owned.append(name)
            self._solved_key = None  # re-score words for the new relic

    def _sync_relic_level(self) -> None:
        if self.logger.level != self._relics_level:
            self._relics_level = self.logger.level
            self.relics_owned = []

    def _read_owned_relics(self, img: Image.Image) -> None:
        """Owned relics are labelled in the map's bottom-left corner (e.g. a bear + MELEE)."""
        sig = np.asarray(img.crop(OWNED_BOX).convert("L").resize((37, 11)), dtype=np.int16)
        if self._owned_sig is not None and float(np.abs(sig - self._owned_sig).max()) < 25:
            return
        self._owned_sig = sig
        for w in ocr.ocr_words(img, OWNED_BOX, scale=2.0):
            t = w.text.upper()
            if re.fullmatch(r"[A-Z]{4,}", t) and t not in MAP_BADGE_WORDS and w.h >= 8:
                self.add_relic(t)

    def solve(self, rack: str) -> Snapshot:
        s = Snapshot(time=time.time(), game_found=True, rack=rack)
        if len(rack) >= 3:
            cands = self.dict.candidates(rack)
            if self.relics_owned:
                for c in cands:
                    c.score *= relics.word_multiplier(c.unit, self.relics_owned)
                cands.sort(key=lambda c: (-c.score, -len(c.word)))
            s.suggestions = cands[: self.top_n]
            s.known_best = next((c for c in cands if c.unit.known or c.word in self.dict.top_picks), None)
            s.pairs = self.dict.best_pairs(rack, cands, k=2)
            s.plan = self.dict.best_plan(rack, cands)
        return s

    def refresh(self) -> Snapshot:
        with self.lock:
            try:
                img = self.capture()
                if img is None:
                    self.snap = Snapshot(time=time.time(), error="Game window not found (is Towers of Babble running?)")
                    return self.snap
                # Only re-OCR the rack/inventory panel when its pixels changed.
                sig = np.asarray(img.crop((220, 680, 1010, 815)).convert("L").resize((80, 14)), dtype=np.int16)
                if self._rack_sig is not None and float(np.abs(sig - self._rack_sig).mean()) < 1.5 and self.snap.game_found:
                    rack, inv = self._rack_cache, self.snap.inventory
                else:
                    rack = ocr.read_rack(img)
                    try:
                        inv = ocr.read_inventory(img)
                    except Exception:
                        inv = []
                    self._rack_sig, self._rack_cache = sig, rack
                self._sync_relic_level()
                if len(rack) >= 3:
                    self._read_owned_relics(img)
                key = (rack, tuple(self.relics_owned))
                if key == self._solved_key and self.snap.game_found and not self.snap.error:
                    s = self.snap  # unchanged: reuse the solved result
                    s.time = time.time()
                else:
                    s = self.solve(rack)
                    self._solved_key = key
                s.inventory = inv
                s.relics = list(self.relics_owned)
                if len(rack) >= 3 and relics.is_dialog(img):
                    offers = relics.read_offers(img)
                    s.relic_offer = (offers, relics.choose(offers, rack, self.relics_owned))
                if len(rack) < 3:
                    self._check_loadout(img, s)
                self.snap = s
                self.logger.observe(img, rack, self.dict, wave_crop=self.game.native_crop(WAVE_BOX))
                self.logger.last_suggested = {x.word for x in s.suggestions} | {x.word for x in s.plan[1]}
                if len(rack) >= 3:
                    self._check_economy(img, s)
                s.placed = list(self.logger.level_buildings)
                if s.placed and len(rack) >= 3:
                    towers = [c for c in self.dict.candidates(rack, kinds={"TOWER"})[:40]]
                    s.meta = meta.ideas(self.dict, s.placed, towers)
            except Exception as e:  # keep the overlay alive
                self.snap = Snapshot(time=time.time(), error=f"{type(e).__name__}: {e}")
            return self.snap

    def _check_economy(self, img: Image.Image, s: Snapshot) -> None:
        """Resource panel -> what to buy before playing words (re-read only on change)."""
        sig = np.asarray(img.crop((0, 672, 222, 819)).convert("L").resize((44, 30)), dtype=np.int16)
        if self._eco_sig is None or float(np.abs(sig - self._eco_sig).max()) >= 25:
            self._eco_sig = sig
            panel = economy.read_panel(self.game.native_crop)
            self._eco_cache = (panel, economy.plan(panel), economy.saving_hint(panel))
        s.economy = self._eco_cache

    def _check_loadout(self, img: Image.Image, s: Snapshot) -> None:
        sig = np.asarray(img.crop((160, 60, 1280, 650)).convert("L").resize((56, 30)), dtype=np.int16)
        if self._loadout_sig is not None and float(np.abs(sig - self._loadout_sig).mean()) < 1.5:
            s.loadout = self._loadout_cache
            return
        self._loadout_sig = sig
        self._loadout_cache = None
        if loadout.is_loadout_screen(img):
            names, slots, level, info = loadout.read_screen(img)
            picks = loadout.suggest(self.dict, names, slots)
            self._loadout_cache = {"level": level, "info": info, "slots": slots, "picks": picks}
            if level:
                self.logger.level = level
            self.logger.once("note", f"loadout {level} {names}", text=f"loadout screen {level}: unlocked {names}, suggested {[p[0] for p in picks]}")
        s.loadout = self._loadout_cache

    def save_debug(self, folder: Path) -> Path | None:
        img = self.capture()
        if img is None:
            return None
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / time.strftime("capture_%Y%m%d_%H%M%S.png")
        img.save(p)
        words = ocr.ocr_words(img, ocr.RACK_BOX)
        p.with_suffix(".txt").write_text(
            f"rack={ocr.read_rack(img)!r}\n" + "\n".join(f"{w.text!r} x={w.x:.0f} y={w.y:.0f} w={w.w:.0f} h={w.h:.0f}" for w in words),
            encoding="utf-8",
        )
        return p
