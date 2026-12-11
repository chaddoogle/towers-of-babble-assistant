"""Loadout screen: read the Unlocked Buildings list and suggest which to take.

Picks favour raw power (the game's budget) but avoid stacking the same role, so a
loadout covers several of: aura, multishot, splash, slow, single-target damage, tank.
"""
from __future__ import annotations

import re

from PIL import Image

from . import ocr

LIST_BOX = (165, 195, 483, 740)
SLOTS_BOX = (493, 480, 1270, 640)
TITLE_BOX = (493, 75, 1005, 175)


def niche(u) -> str:
    r = u.raw
    specials = {s["name"] for s in r.get("specials", [])}
    for k in ("burn_aura", "slow_aura", "dmg_buff_aura", "heal_aura", "armor_buff_aura", "firerate_buff_aura"):
        if k in specials:
            return "aura"
    for k, name in (("multishot", "multishot"), ("splash", "splash"), ("slow", "slow"), ("crit", "crit"),
                    ("armor_shred", "shred"), ("pierce", "pierce")):
        if k in specials:
            return name
    if u.kind == "HARVESTER":
        return "harvester"
    if r.get("health", 100) >= 250:
        return "tank"
    if r.get("range", 4) >= 8:
        return "range"
    return "damage"


def is_loadout_screen(img: Image.Image) -> bool:
    words = ocr.ocr_words(img, (493, 455, 700, 490), scale=2.0)
    return any(w.text.lower().startswith("loadout") for w in words)


def read_screen(img: Image.Image):
    names = [w.text.upper() for w in ocr.ocr_words(img, LIST_BOX, scale=2.0)
             if re.fullmatch(r"[A-Z]{2,}", w.text) and w.text.upper() != "PAGE"]
    locked = len([w for w in ocr.ocr_words(img, SLOTS_BOX, scale=1.0) if "LOCKED" in w.text.upper()])
    slots = max(1, 5 - locked)
    title = ocr.ocr_words(img, TITLE_BOX, scale=1.0)
    level = next((w.text.upper() for w in sorted(title, key=lambda w: -w.h) if re.fullmatch(r"[A-Za-z]{3,}", w.text)), None)
    info = " ".join(w.text for w in title)
    return names, slots, level, info


def suggest(dictionary, names: list[str], slots: int) -> list[tuple[str, str, str]]:
    units = [dictionary.get(n) for n in names]
    units = [u for u in units if u]
    units.sort(key=lambda u: -u.budget)
    picks, used = [], {}
    pool = list(units)
    while pool and len(picks) < slots:
        # Same-niche picks are worth 35% less each time that niche is repeated.
        # Splash and slow get a small bonus: crowd control carried the endless run.
        best = max(pool, key=lambda u: u.budget * (1.1 if niche(u) in ("splash", "slow") else 1.0)
                   * (0.65 ** used.get(niche(u), 0)))
        pool.remove(best)
        used[niche(best)] = used.get(niche(best), 0) + 1
        picks.append((best.word.upper(), niche(best), best.summary()))
    return picks
