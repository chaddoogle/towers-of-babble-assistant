"""Resource panel (bottom-left) and the order to spend in, before playing any words.

Order, every build phase:
  1. +RACK (wood): more tiles means longer words, more letters for the crystal upgrade
     and more chances to trigger relic effects.
  2. UPGRADE LETTERS (crystal): stronger tiles, best done once the rack is bigger.
  3. BUY RELIC (ore).
  4. +HVST (wood): only with wood left over after +RACK.
Then play words.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import winocr
from PIL import Image, ImageOps

# Design-space boxes (1456x819).
BOXES = {
    "wood": (10, 678, 195, 694),
    "rack": (14, 696, 102, 716),
    "hvst": (104, 696, 192, 716),
    "ore": (10, 726, 195, 742),
    "relic": (40, 744, 166, 765),
    "crystal": (10, 770, 195, 786),
    "upgrade": (14, 789, 142, 810),
}
BUTTONS = {"rack": (58, 706), "hvst": (147, 706), "relic": (103, 754), "upgrade": (78, 799)}
LABEL = {"rack": "+RACK", "upgrade": "UPGRADE LETTERS", "relic": "BUY RELIC", "hvst": "+HVST"}
PAYS = {"rack": "wood", "hvst": "wood", "relic": "ore", "upgrade": "crystal"}
ORDER = ["rack", "upgrade", "relic", "hvst"]
DEFAULT_COST = {"rack": 50, "hvst": 50, "relic": 50, "upgrade": 8}


@dataclass
class Panel:
    wood: int | None = None
    ore: int | None = None
    crystal: int | None = None
    cost: dict = field(default_factory=dict)

    def have(self, res: str) -> int | None:
        return getattr(self, res)


def _ocr(img: Image.Image, mode: str) -> str:
    a = np.asarray(img.convert("RGB"), dtype=np.int16)
    g = a.mean(axis=2)
    if mode == "plain":
        g = np.where(g < 110, 0, 255)
    else:  # drop coloured coin icons / bars, then stretch and threshold
        sat = a.max(axis=2) - a.min(axis=2)
        g = g.copy()
        g[sat > 25] = 255
        lo, hi = g.min(), g.max()
        g = (g - lo) * 255 / max(1, hi - lo)
        g = np.where(g < (110 if mode == "dark" else 150), 0, 255)
    c = Image.fromarray(g.astype(np.uint8))
    c = c.resize((c.width * 3, c.height * 3), Image.LANCZOS)
    c = ImageOps.expand(c, border=20, fill=255)
    return winocr.recognize_pil_sync(c.convert("RGB"), "en").get("text", "")


def _int(s: str) -> int | None:
    s = s.translate(str.maketrans("OoIlSB", "001158"))
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def read_panel(crop) -> Panel:
    """crop(box) -> full-resolution image of a design-space box (GameWindow.native_crop)."""
    p = Panel()
    for res in ("wood", "ore", "crystal"):
        img = crop(BOXES[res])
        if img is None:
            continue
        for mode in ("plain", "icons", "dark"):
            m = re.search(rf"{res[1:3]}\w*\W*([\dOoIlS]+)\b", _ocr(img, mode), re.I)
            if m and _int(m.group(1)) is not None:
                setattr(p, res, _int(m.group(1)))
                break
    for btn in ("rack", "hvst", "relic", "upgrade"):
        img = crop(BOXES[btn])
        if img is None:
            continue
        for mode in ("icons", "dark", "plain"):
            m = re.match(r"\W*([\dOoIlS]+)", _ocr(img, mode))
            if m and _int(m.group(1)):
                p.cost[btn] = _int(m.group(1))
                break
    return p


def plan(p: Panel) -> list[tuple[str, str]]:
    """Purchases to make now, in order, as (button, reason)."""
    out = []
    left = {"wood": p.wood, "ore": p.ore, "crystal": p.crystal}
    for btn in ORDER:
        res = PAYS[btn]
        cost = p.cost.get(btn, DEFAULT_COST[btn])
        have = left[res]
        if have is not None and have >= cost:
            out.append((btn, f"{LABEL[btn]} ({res} {have}/{cost})"))
            left[res] = have - cost
    return out


def saving_hint(p: Panel) -> str:
    """What to save for when nothing is affordable (rack first)."""
    for btn in ("rack", "upgrade", "relic"):
        res = PAYS[btn]
        have, cost = p.have(res), p.cost.get(btn, DEFAULT_COST[btn])
        if have is not None and have < cost:
            return f"Saving for {LABEL[btn]}: {res} {have}/{cost}"
    return ""
