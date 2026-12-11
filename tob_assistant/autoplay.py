"""Best-effort autoplay: type the best word, drop it near the cluster, buy relics, start waves.

Everything here is heuristic. The game exposes no API, so the bot only sees what OCR can read.
It stops as soon as the game loses focus or you move the mouse yourself.
"""
from __future__ import annotations

import math
import re
import threading
import time
from typing import Callable

import numpy as np
from PIL import Image

from . import economy, inputs, nodes, ocr, relics
from .engine import Engine

START_WAVE = (690, 29)          # design coords, top centre
MAP_BOUNDS = (30, 60, 1430, 640)  # keep drops inside the playfield, clear of HUD and bottom panel
GRID = 100 / 3                  # one building = 2 map tiles (tiles are ~16.7 design px)
ORE_BOX = (10, 726, 120, 742)     # "Ore: 50" in the bottom-left resource panel
RELIC_BOX = (10, 742, 195, 768)   # "50 â— BUY RELIC" button
DELETE_KEEP_OUT = 90           # never click this close to a "DELETE THIS BUILDING" button


class AutoPlayer:
    def __init__(self, engine: Engine, log: Callable[[str], None] = print, words_per_wave: int = 10):
        self.engine = engine
        self.log = log
        self.words_per_wave = words_per_wave
        self.anchor: tuple[float, float] = (728, 350)  # design coords; F6 sets it to the cursor
        self.anchor_set_by_user = False
        self.placed: list[tuple[float, float]] = []
        self.bad: list[tuple[float, float]] = []
        self.harvesters: list[tuple[float, float]] = []
        self._inv_failed: set[str] = set()
        self.running = False
        self._thread: threading.Thread | None = None
        self._watcher: inputs.UserInputWatcher | None = None
        self._stopped_by_user_at = 0.0

    # ---- control --------------------------------------------------------------------------
    def toggle(self) -> bool:
        if self.running:
            self.stop("stopped by hotkey")
        elif time.time() - self._stopped_by_user_at > 0.8:
            # (A click on the overlay's Auto button already stopped it via the watcher;
            # don't immediately restart.)
            self.start()
        return self.running

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        # Stop on the user's own key presses or mouse clicks; hovering/moving is fine.
        self._watcher = inputs.UserInputWatcher(self._user_input, ignore_vks={0x79})  # F10 toggles itself
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self.log("Autoplay ON (press any key or click to take over)")

    def _user_input(self, what: str) -> None:
        if self.running:
            self._stopped_by_user_at = time.time()
            self.stop("you pressed a key" if what == "key" else "you clicked")

    def stop(self, why: str = "") -> None:
        if self.running:
            self.running = False
            self.log(f"Autoplay OFF{': ' + why if why else ''}")
        if self._watcher is not None:
            self._watcher.close()
            self._watcher = None

    def set_anchor_from_cursor(self) -> None:
        g = self.engine.game
        if not g:
            return
        cx, cy = inputs.cursor()
        self.anchor = ((cx - g.left) / g.sx, (cy - g.top) / g.sy)
        self.anchor_set_by_user = True
        self.log(f"Placement anchor set to ({self.anchor[0]:.0f}, {self.anchor[1]:.0f})")

    # ---- safety ---------------------------------------------------------------------------
    def _ok(self) -> bool:
        if not self.running:
            return False
        g = self.engine.game
        if g is None or not g.is_foreground():
            self.stop("game is not the active window")
            return False
        return True

    def _click(self, x: float, y: float) -> bool:
        g = self.engine.game
        if g is None:
            return False
        frame = self.engine.frame
        if frame is not None:
            for w in ocr.find_text(frame, r"DELETE"):
                if math.dist((x, y), (w.cx, w.cy)) < DELETE_KEEP_OUT:
                    self.log("Skipped a click near DELETE")
                    return False
        sx, sy = g.to_screen(x, y)
        inputs.click(sx, sy)
        return True

    def _sleep(self, s: float) -> bool:
        end = time.time() + s
        while time.time() < end:
            if not self.running:
                return False
            time.sleep(0.05)
        return self._ok()

    # ---- placement ------------------------------------------------------------------------
    def _spawn_direction(self) -> tuple[float, float] | None:
        """Unit vector from the cluster towards the red-hatched enemy spawns."""
        sp = self._spawn_point()
        if sp is None:
            return None
        sx, sy = sp
        cx, cy = self._centre()
        d = math.hypot(sx - cx, sy - cy) or 1.0
        return ((sx - cx) / d, (sy - cy) / d)

    def _centre(self) -> tuple[float, float]:
        if self.placed:
            return (sum(p[0] for p in self.placed) / len(self.placed),
                    sum(p[1] for p in self.placed) / len(self.placed))
        return self.anchor

    # ---- terrain ----------------------------------------------------------------------------
    def _floor_colour(self) -> np.ndarray | None:
        """The map's open-floor colour. Floor and raised cliffs are the two dominant
        colours; the floor is the lighter one (cliffs are darker and hatched)."""
        frame = self.engine.frame
        if frame is None:
            return None
        a = np.asarray(frame.crop(MAP_BOUNDS).convert("RGB").resize((280, 116), Image.NEAREST), dtype=np.int16).reshape(-1, 3)
        q = (a // 8) * 8
        vals, counts = np.unique(q, axis=0, return_counts=True)
        order = counts.argsort()[::-1]
        top = [vals[order[0]]]
        for i in order[1:]:  # second dominant colour that is clearly different
            if np.abs(vals[i] - top[0]).max() > 16:
                top.append(vals[i])
                break
        return max(top, key=lambda v: int(v.sum())) + 4

    def buildable(self, p: tuple[float, float], floor: np.ndarray | None = None) -> bool:
        """True if the tile around p looks like open floor (not cliff, slope, resource
        node, existing building or spawn)."""
        frame = self.engine.frame
        floor = self._floor_colour() if floor is None else floor
        if frame is None or floor is None:
            return True
        h = GRID // 2 - 2
        a = np.asarray(frame.crop((int(p[0] - h), int(p[1] - h), int(p[0] + h), int(p[1] + h))).convert("RGB"), dtype=np.int16)
        diff = np.abs(a - floor).max(axis=2)
        return float((diff < 22).mean()) > 0.85

    def _auto_anchor(self) -> tuple[float, float]:
        """First tower: open floor part-way from the spawns towards the map centre,
        so the cluster meets enemies early but isn't on top of the spawn."""
        frame = self.engine.frame
        floor = self._floor_colour()
        spawn = self._spawn_point()
        cx, cy = 728, 352
        if frame is None or spawn is None:
            return self.anchor
        best = None
        for f in (0.35, 0.45, 0.55, 0.25, 0.65, 0.75):
            px, py = spawn[0] + (cx - spawn[0]) * f, spawn[1] + (cy - spawn[1]) * f
            for dx in range(-6, 7):
                for dy in range(-4, 5):
                    p = (px + dx * GRID / 2, py + dy * GRID / 2)
                    # Want a 3x3 block of free floor so the cluster can grow.
                    if all(self.buildable((p[0] + i * GRID, p[1] + j * GRID), floor) for i in (-1, 0, 1) for j in (-1, 0, 1)):
                        d = abs(dx) + abs(dy)
                        if best is None or d < best[0]:
                            best = (d, p)
            if best:
                return best[1]
        return self.anchor

    def _spawn_point(self) -> tuple[float, float] | None:
        frame = self.engine.frame
        if frame is None:
            return None
        x0, y0, x1, y1 = 0, 50, 1456, 665
        a = np.asarray(frame.crop((x0, y0, x1, y1)).convert("RGB").resize((364, 154)), dtype=np.int16)
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        mask = (r > 200) & (g > 70) & (g < 160) & (b > 80) & (b < 170) & (r - g > 60)
        ys, xs = np.nonzero(mask)
        if len(xs) < 4:
            return None
        # Median, so small reddish map badges don't drag the estimate away from the spawns.
        return (x0 + float(np.median(xs)) * (x1 - x0) / 364, y0 + float(np.median(ys)) * (y1 - y0) / 154)

    @staticmethod
    def placement_role(unit) -> str:
        r = unit.raw
        specials = {s["name"] for s in r.get("specials", [])}
        if any(k.endswith("_aura") for k in specials):
            return "aura"
        if r.get("health", 100) >= 200 or r.get("armor", 1) >= 5:
            return "tank"
        return "damage"

    def _spots(self, role: str = "damage"):
        """Free spots packed tightly around the cluster so towers protect each other:
        tanks on the spawn-facing side, damage just behind, auras in the middle."""
        if not self.placed and not self.anchor_set_by_user:
            self.anchor = self._auto_anchor()
        # Every tower sits on one lattice (2-tile steps from the first tower), so rows and
        # columns line up exactly: that is what makes first letters spell meta words.
        ox, oy = self.placed[0] if self.placed else self.anchor
        cx, cy = self._centre()
        ax, ay = ox + round((cx - ox) / GRID) * GRID, oy + round((cy - oy) / GRID) * GRID
        toward = self._spawn_direction()
        floor = self._floor_colour()
        pts = []
        for ring in range(0, 12):
            ring_pts = [(ax, ay)] if ring == 0 else []
            for i in range(-ring, ring + 1):
                ring_pts += [(ax + i * GRID, ay - ring * GRID), (ax + i * GRID, ay + ring * GRID)]
            for j in range(-ring + 1, ring):
                ring_pts += [(ax - ring * GRID, ay + j * GRID), (ax + ring * GRID, ay + j * GRID)]
            for p in ring_pts:
                x0, y0, x1, y1 = MAP_BOUNDS
                if not (x0 <= p[0] <= x1 and y0 <= p[1] <= y1):
                    continue
                if any(math.dist(p, q) < GRID * 0.95 for q in self.placed + self.bad + self.harvesters):
                    continue
                if not self.buildable(p, floor):
                    continue
                pts.append((ring, p))
        def cost(item):
            ring, p = item
            # Stay adjacent to an existing building so neighbours cover each other.
            near = min((math.dist(p, q) for q in self.placed), default=0.0)
            c = ring + (0 if near <= GRID * 1.5 else 3)
            if toward and self.placed:
                ahead = ((p[0] - ax) * toward[0] + (p[1] - ay) * toward[1]) / GRID
                if role == "tank":
                    c -= 0.8 * ahead
                elif role == "damage":
                    c += 0.5 * ahead
                else:  # aura: as central as possible
                    c += 0.5 * ring
            return c
        for _, p in sorted(pts, key=cost):
            yield p

    # ---- game actions ---------------------------------------------------------------------
    def _start_wave_visible(self) -> tuple[float, float] | None:
        frame = self.engine.capture()
        if frame is None:
            return None
        hits = ocr.find_text(frame, r"^(START|WAVE)$", box=(500, 0, 960, 70))
        if hits:
            return (sum(h.cx for h in hits) / len(hits), sum(h.cy for h in hits) / len(hits))
        return None

    def _read_rack_stable(self) -> str | None:
        """Rack letters, or None if it can't be read reliably (never guess: a misread
        once made autoplay start a Hard wave with a single tower)."""
        reads = []
        for _ in range(3):
            snap = self.engine.refresh()
            if not snap.error:
                reads.append(snap.rack)
                if len(reads) >= 2 and reads[-1] == reads[-2]:
                    return reads[-1]
            if not self._sleep(0.4):
                return None
        return None

    def _play_word(self) -> str:
        """'played', 'done' (rack read fine, nothing playable) or 'unreadable'."""
        rack = self._read_rack_stable()
        if rack is None:
            return "unreadable"
        if len(rack) < 3:
            return "done"
        snap = self.engine.snap
        # Tiles are used once and only refill between waves, so follow the best
        # whole-rack plan; fall back to all candidates if the plan has nothing usable.
        cands = self.engine.dict.candidates(snap.rack)
        _, plan = self.engine.dict.best_plan(snap.rack, cands)
        pool = sorted(plan, key=lambda c: -c.score) or cands
        towers = [c for c in pool if c.unit.kind == "TOWER"] or [c for c in cands if c.unit.kind == "TOWER"]
        mods = [c for c in pool if c.unit.is_mod]
        choice = None
        # Prefer a tower; use a strong mod only once we have towers to put it on.
        if towers:
            choice = towers[0]
        if mods and self.placed and (not towers or mods[0].score > towers[0].score * 1.3):
            choice = mods[0]
        # Economy: keep harvesters coming (more as the run gets longer), each on its own node.
        harv = self._wanted_harvester(cands)
        if harv is not None:
            choice = harv
        if choice is None:
            return "done"
        word = choice.word.upper()
        self.log(f"Playing {word} ({choice.unit.role}, power {choice.score:.0f})")
        self.engine.logger.pending_autoplay.add(choice.word)
        self.engine.game.focus()
        inputs.type_word(word)
        inputs.enter()
        if not self._sleep(0.5):
            return "unreadable"
        return self._place_held(word, choice.unit)

    # ---- harvesters & inventory -------------------------------------------------------------
    def _harvesters_wanted(self) -> int:
        wave = self.engine.logger.wave or 1
        return 1 + wave // 2  # longer runs need more income

    def _free_nodes(self, resources: list[str]) -> list[tuple[str, float, float]]:
        frame = self.engine.frame
        if frame is None:
            return []
        per_node = 2 if "RECYCLED" in self.engine.relics_owned else 1  # RECYCLED pays for mining a node out
        free = []
        for res, x, y in nodes.find_nodes(frame):
            if res in resources and sum(1 for h in self.harvesters if math.dist(h, (x, y)) < GRID * 2.5) < per_node:
                free.append((res, x, y))
        cx, cy = self._centre()
        free.sort(key=lambda n: math.dist((n[1], n[2]), (cx, cy)))  # near the cluster = protected
        return free

    def _wanted_harvester(self, cands):
        if len(self.harvesters) >= self._harvesters_wanted():
            return None
        # Resource priority follows the spending order: wood (+RACK) > crystal (letters) > ore (relics).
        prio = {"wood": 3, "crystal": 2, "ore": 1}
        best = None
        for c in cands:
            if c.unit.kind != "HARVESTER":
                continue
            res = c.unit.raw.get("harvestResources", [])
            if not self._free_nodes(res):
                continue
            key = (max(prio.get(r, 0) for r in res), c.score)
            if best is None or key > best[0]:
                best = (key, c)
        return best[1] if best else None

    def _harvester_spots(self, unit):
        """Buildable spots right next to a free node of the harvester's resource."""
        floor = self._floor_colour()
        for res, nx, ny in self._free_nodes(unit.raw.get("harvestResources", [])):
            ring = [(nx + dx * GRID, ny + dy * GRID) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]
            ring.sort(key=lambda p: math.dist(p, self._centre()))
            for p in ring:
                if self.buildable(p, floor) and not any(math.dist(p, q) < GRID * 0.95 for q in self.placed + self.bad):
                    yield p

    def _deploy_inventory(self) -> bool:
        """Place everything in the Inventory now: waves ramp hard, so stored words are wasted."""
        for _ in range(10):
            if not self._ok():
                return False
            frame = self.engine.capture()
            if frame is None:
                return False
            items = [w for w in ocr.ocr_words(frame, ocr.INVENTORY_BOX, scale=2.5)
                     if re.fullmatch(r"[A-Z]{3,}", w.text) and w.text not in self._inv_failed]
            if not items:
                return True
            w = items[0]
            unit = self.engine.dict.get(w.text)
            if unit is None or unit.is_mod and not self.placed:
                self._inv_failed.add(w.text)
                continue
            self.log(f"Deploying {w.text} from the Inventory")
            self._click(w.cx, w.cy)
            if not self._sleep(0.4):
                return False
            if self._place_held(w.text, unit) != "played":
                self._inv_failed.add(w.text)
        return True

    def _place_held(self, word: str, unit) -> str:
        """Drop the building that is following the cursor."""
        if unit.is_mod:
            tx, ty = self.placed[-1]
            self._click(tx, ty)
            return "played" if self._sleep(0.6) else "unreadable"
        if unit.kind == "HARVESTER":
            spots = self._harvester_spots(unit)
            self.log(f"{word} is a harvester ({'/'.join(unit.raw.get('harvestResources', []))}): placing it next to a free node")
        else:
            role = self.placement_role(unit)
            self.log(f"{word} is a {role}: placing it {'toward the spawns' if role == 'tank' else 'behind the tanks' if role == 'damage' else 'in the middle'}")
            spots = self._spots(role)
        for spot in spots:
            if not self._ok():
                return "unreadable"
            self._click(*spot)
            if not self._sleep(0.6):
                return "unreadable"
            frame = self.engine.capture()
            inv = ocr.read_inventory(frame) if frame is not None else []
            if word in inv:
                self.log(f"{word} went to the Inventory; retrying elsewhere")
                self.bad.append(spot)
                # Place from inventory: click its name, then click the map.
                hits = [w for w in ocr.ocr_words(frame, ocr.INVENTORY_BOX, scale=2.5) if w.text.upper() == word]
                if not hits:
                    return "played"
                self._click(hits[0].cx, hits[0].cy)
                if not self._sleep(0.4):
                    return "unreadable"
                continue
            if unit.kind == "HARVESTER":
                self.harvesters.append(spot)
            else:
                self.placed.append(spot)
            return "played"
        return "played"

    def _buy_upgrades(self) -> bool:
        """Spend before typing words: +RACK, then UPGRADE LETTERS, then a relic, then +HVST.
        A bigger rack gives more letters for the crystal upgrade and for relic effects.
        Returns False if autoplay should stop."""
        for _ in range(8):
            if not self._ok():
                return False
            if self.engine.capture() is None:
                return False
            panel = economy.read_panel(self.engine.game.native_crop)
            buys = economy.plan(panel)
            if not buys:
                return True
            btn, reason = buys[0]
            self.log(f"Buying {reason}")
            before = self.engine.frame
            self._click(*economy.BUTTONS[btn])
            self.engine.logger.log("purchase", item=economy.LABEL[btn], wood=panel.wood, ore=panel.ore,
                                   crystal=panel.crystal, cost=panel.cost.get(btn), source="autoplay")
            if not self._sleep(0.9):
                return False
            after = self.engine.capture()
            if after is None or before is None:
                continue
            # Did a choice dialog open in the middle of the screen?
            a = np.asarray(before.crop((250, 100, 1200, 640)).convert("L").resize((95, 54)), dtype=np.int16)
            b = np.asarray(after.crop((250, 100, 1200, 640)).convert("L").resize((95, 54)), dtype=np.int16)
            if float(np.abs(a - b).mean()) < 12:
                continue  # no dialog: purchase applied directly
            words = ocr.ocr_words(after, (250, 100, 1200, 640), scale=1.0)
            if btn == "relic" or relics.is_dialog(after):
                if self._take_relic(after):
                    continue
            # An unfamiliar dialog (e.g. choosing which letter to upgrade): record it and hand back.
            self.engine.logger.once("note", " ".join(w.text for w in words),
                                    text=f"{economy.LABEL[btn]} opened: " + " ".join(w.text for w in words)[:400])
            self.stop(f"{economy.LABEL[btn]} opened a choice I don't know yet. Pick it, then press F10")
            return False
        return True

    def _take_relic(self, frame) -> bool:
        """Read the three relic cards, pick the best for this run, click its TAKE."""
        offers = relics.read_offers(frame)
        rack = self.engine.snap.rack
        pick = relics.choose(offers, rack, self.engine.relics_owned)
        if pick is None:
            return False
        self.log(f"Relic: taking {pick.name} (" + ", ".join(f"{o.name} {o.score:.1f}" for o in offers) + ")")
        self.engine.logger.log("relic_offer", choices=[{"name": o.name, "text": o.text, "score": round(o.score, 1)} for o in offers],
                               source="autoplay")
        self._click(*pick.take)
        if not self._sleep(0.9):
            return False
        after = self.engine.capture()
        if after is not None and relics.is_dialog(after):
            self.log("Relic dialog still open after TAKE; trying again")
            self._click(*pick.take)
            if not self._sleep(0.9):
                return False
        self.engine.add_relic(pick.name)
        self.engine.logger.log("relic_taken", relic=pick.name, text=pick.text, source="autoplay")
        return True

    def _read_ore(self, frame) -> int | None:
        # Small HUD text: OCR is scale-sensitive, so try a few scales.
        for scale in (3.0, 4.0, 2.0):
            text = " ".join(w.text for w in ocr.ocr_words(frame, ORE_BOX, scale=scale))
            m = re.search(r"(?:Ore|re)\W*([\dOoIl]+)", text, re.I)
            if m:
                return int(m.group(1).translate(str.maketrans("OoIl", "0011")))
        return None

    # ---- main loop ------------------------------------------------------------------------
    def _loop(self) -> None:
        try:
            self.engine.capture()
            g = self.engine.game
            if g is None:
                self.stop("game window not found")
                return
            g.focus()
            time.sleep(0.3)
            while self.running:
                if not self._ok():
                    break
                pos = self._start_wave_visible()
                if pos is None:
                    # Wave in progress (or a menu): wait.
                    if not self._sleep(2.0):
                        break
                    continue
                # Upgrades first: they change the rack the words are built from.
                if not self._buy_upgrades():
                    break
                if not self._deploy_inventory():
                    break
                played, result = 0, "done"
                while played < self.words_per_wave and self._ok():
                    result = self._play_word()
                    if result != "played":
                        break
                    played += 1
                if not self._ok():
                    break
                if result == "unreadable":
                    self.stop("couldn't read the rack reliably; not starting the wave")
                    break
                if not self.placed:
                    self.stop("no tower placed yet; not starting the wave with an empty board")
                    break
                pos =self._start_wave_visible() or START_WAVE
                self.log("Start Wave")
                self._click(*pos)
                if not self._sleep(4.0):
                    break
        except Exception as e:
            self.stop(f"error: {e}")
