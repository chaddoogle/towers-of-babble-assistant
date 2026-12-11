"""Relics: reading the "Choose a Relic" dialog, picking one, and relic-aware word scoring.

Effects seen so far (from the game's own card text):
  ENDING      Towers deal 50% more damage for each X, Y or Z in their name.
  RECYCLED    Whenever you fully mine out a resource node, gain 250 of that resource.
  REVOLUTION  Towers with no pierce, multishot, chain or splash attack as if they had 1 in each.
  WILDFIRE / MELEE / LONESOME: seen in an earlier run, effects not recorded yet.
Unknown relics are scored from keywords in their description, and their text is logged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import Image

from . import ocr

DIALOG_BOX = (370, 185, 1086, 500)
ATTACK_SPECIALS = {"pierce", "multishot", "chain", "splash"}


def _tower_specials(u) -> set[str]:
    return {s["name"] for s in u.raw.get("specials", [])}


def ending(u) -> float:
    if u.kind != "TOWER":
        return 1.0
    n = sum(u.word.count(c) for c in "xyz")
    return 1.0 + 0.5 * n


def revolution(u) -> float:
    if u.kind != "TOWER":
        return 1.0
    return 1.35 if not (_tower_specials(u) & ATTACK_SPECIALS) else 1.0


# name -> word-score multiplier for that relic
WORD_EFFECTS = {"ENDING": ending, "REVOLUTION": revolution}

# Base desirability when picking (higher = better). Unknown relics use keywords.
KNOWN_PICK = {"REVOLUTION": 8.0, "ENDING": 5.0, "RECYCLED": 2.0}

KEYWORDS = [
    (r"damage|attack|crit", 3.0), (r"pierce|multishot|splash|chain", 2.0), (r"slow|stun", 1.5),
    (r"health|\bhp\b|armou?r|heal", 1.0), (r"rack|letter|tile|word", 1.5),
    (r"resource|harvest|ore|wood|crystal|mine", 0.7), (r"every tower|all towers|your towers", 1.0),
]


@dataclass
class Offer:
    name: str
    text: str
    take: tuple[float, float]  # design coords of its TAKE button
    score: float = 0.0


def is_dialog(img: Image.Image) -> bool:
    return any(re.search(r"Choose", w.text) for w in ocr.ocr_words(img, (370, 188, 700, 225), scale=2.0)) and \
        any("Relic" in w.text for w in ocr.ocr_words(img, (370, 188, 700, 225), scale=2.0))


def read_offers(img: Image.Image) -> list[Offer]:
    words = ocr.ocr_words(img, DIALOG_BOX, scale=1.5)
    takes = [w for w in words if w.text.upper() == "TAKE"]
    names = [w for w in words if re.fullmatch(r"[A-Z]{3,}", w.text) and w.text != "TAKE" and 360 <= w.y <= 405]
    offers = []
    for n in sorted(names, key=lambda w: w.x):
        desc = " ".join(w.text for w in sorted(words, key=lambda w: (round(w.y / 8), w.x))
                        if abs(w.cx - n.cx) < 115 and n.y + 10 < w.y < 450 and w.text.upper() != "TAKE")
        take = min(takes, key=lambda t: abs(t.cx - n.cx)) if takes else None
        pos = (take.cx, take.cy) if take else (n.cx, 466.0)
        offers.append(Offer(n.text, desc, pos))
    return offers


def score_offer(o: Offer, rack: str = "", owned: list[str] | None = None) -> float:
    s = KNOWN_PICK.get(o.name)
    if s is None:
        s = sum(w for pat, w in KEYWORDS if re.search(pat, o.text, re.I))
    if o.name == "ENDING" and rack:
        s += 1.5 * sum(rack.upper().count(c) for c in "XYZ")
    if owned and o.name in owned:
        s -= 1.0
    return s


def choose(offers: list[Offer], rack: str = "", owned: list[str] | None = None) -> Offer | None:
    for o in offers:
        o.score = score_offer(o, rack, owned)
    return max(offers, key=lambda o: o.score) if offers else None


def word_multiplier(u, owned: list[str]) -> float:
    m = 1.0
    for r in owned:
        f = WORD_EFFECTS.get(r)
        if f:
            m *= f(u)
    return m
