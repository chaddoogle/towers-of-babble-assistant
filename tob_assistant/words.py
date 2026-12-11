"""Word data + solver.

The dictionary is read at runtime from the player's own game install
(`StreamingAssets/units.json`). That file holds every playable word with its kind
(TOWER / HARVESTER / MODIFIER_QUALITY / MODIFIER_ACTION), its power "budget" and its stats,
so suggestions use the game's real dictionary rather than a guessed Scrabble list.
Nothing from the game is redistributed by this project.
"""
from __future__ import annotations

import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_GAME_DIRS = [
    r"C:\Program Files (x86)\Steam\steamapps\common\Towers of Babble",
    r"C:\Program Files\Steam\steamapps\common\Towers of Babble",
    r"D:\SteamLibrary\steamapps\common\Towers of Babble",
    r"E:\SteamLibrary\steamapps\common\Towers of Babble",
]

# Using every tile ("clearing the rack") gives resources and can trigger relic effects.
# The exact payout isn't known, so plans that clear the rack get this bonus.
CLEAR_BONUS_FLAT = 30.0
CLEAR_BONUS_FRAC = 0.25

ROLE = {
    "TOWER": "tower",
    "HARVESTER": "harvester",
    "MODIFIER_QUALITY": "mod (adj)",
    "MODIFIER_ACTION": "mod (verb)",
}

STAT_NAMES = {
    "toughness": "HP", "damage": "dmg", "attack_speed": "atk spd", "armor": "armor",
    "range": "range", "slow": "slow", "crit": "crit", "splash": "splash",
    "multishot": "multishot", "pierce": "pierce", "knockback": "knockback",
    "armor_shred": "shred", "poison": "poison", "stun": "stun", "chain": "chain",
    "heal_aura": "heal aura", "dmg_buff_aura": "dmg aura", "armor_buff_aura": "armor aura",
    "slow_aura": "slow aura", "burn_aura": "burn aura", "firerate_buff_aura": "atk spd aura",
    "harvest_amount": "harvest", "harvest_speed": "harvest spd", "multi_harvest": "multi-harvest",
    "harvest_aura": "harvest aura", "harvest_range": "harvest rng",
}


def _mask(word: str) -> int:
    m = 0
    for ch in word:
        m |= 1 << (ord(ch) - 97)
    return m


@dataclass
class Unit:
    word: str
    kind: str
    budget: float
    scrabble: int
    raw: dict = field(repr=False)
    mask: int = 0
    known: str | None = None  # note from word_stats.md if this word was scanned in-game

    @property
    def role(self) -> str:
        return ROLE.get(self.kind, self.kind.lower())

    @property
    def is_mod(self) -> bool:
        return self.kind.startswith("MODIFIER")

    def summary(self) -> str:
        r = self.raw
        parts: list[str] = []
        if self.kind == "TOWER":
            parts.append(f"dmg {r.get('damage', 0):g}")
            if r.get("health", 100) != 100:
                parts.append(f"HP {r['health']:g}")
            if r.get("armor", 1) != 1:
                parts.append(f"armor {r.get('armor', 0):g}")
            ai = r.get("attackInterval", 1.0)
            if ai and abs(ai - 1.0) > 1e-6:
                parts.append(f"{1 / ai:.2f} atk/s")
            if r.get("range", 4) != 4:
                parts.append(f"range {r['range']:g}")
        elif self.kind == "HARVESTER":
            res = "/".join(r.get("harvestResources", []))
            parts.append(f"{res} {r.get('harvestAmount', 0):g} per {r.get('harvestInterval', 0):g}s")
            if r.get("harvestRange", 3) != 3:
                parts.append(f"rng {r['harvestRange']:g}")
        for d in r.get("deltas", []):
            name = STAT_NAMES.get(d["stat"], d["stat"])
            op = {"add": "+", "mul": "x", "grant": "+"}.get(d.get("op"), "")
            parts.append(f"{op}{d['value']:g} {name}")
        for s in r.get("specials", []):
            parts.append(f"{STAT_NAMES.get(s['name'], s['name'])} {s['value']:g}")
        return ", ".join(parts)


@dataclass
class Suggestion:
    unit: Unit
    score: float

    @property
    def word(self) -> str:
        return self.unit.word


def find_game_dir() -> Path | None:
    env = os.environ.get("TOB_GAME_DIR")
    for d in ([env] if env else []) + DEFAULT_GAME_DIRS:
        p = Path(d) / "TowersOfBabble_Data" / "StreamingAssets" / "units.json"
        if p.exists():
            return Path(d)
    return None


def _load_known(knowledge_dir: Path) -> dict[str, str]:
    """Words scanned in-game (word_stats.md) -> stat note."""
    known: dict[str, str] = {}
    f = knowledge_dir / "word_stats.md"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\|\s*([A-Z]{2,})\s*\|\s*([^|]+)\|\s*([^|]+)\|", line)
            if m:
                known[m.group(1).lower()] = f"{m.group(2).strip()}: {m.group(3).strip()}"
    return known


def _top_picks(knowledge_dir: Path) -> set[str]:
    f = knowledge_dir / "word_stats.md"
    picks: set[str] = set()
    if f.exists():
        text = f.read_text(encoding="utf-8")
        if "## Top picks" in text:
            picks = {w.lower() for w in re.findall(r"\b[A-Z]{3,}\b", text.split("## Top picks", 1)[1])}
    return picks


class Dictionary:
    def __init__(self, game_dir: Path | None = None, knowledge_dir: Path | None = None):
        game_dir = game_dir or find_game_dir()
        if game_dir is None:
            raise FileNotFoundError(
                "Could not find Towers of Babble. Set TOB_GAME_DIR to the game's install folder "
                "(the one containing TowersOfBabble.exe)."
            )
        sa = Path(game_dir) / "TowersOfBabble_Data" / "StreamingAssets"
        banned: set[str] = set()
        for name in ("blacklist.txt", "cursed_words.txt"):
            p = sa / name
            if p.exists():
                banned |= {
                    w.strip().lower()
                    for w in p.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if w.strip() and not w.startswith("#")
                }
        knowledge_dir = knowledge_dir or Path(__file__).resolve().parent.parent / "knowledge"
        known = _load_known(knowledge_dir)
        self.top_picks = _top_picks(knowledge_dir)
        data = json.loads((sa / "units.json").read_text(encoding="utf-8"))
        self.units: dict[str, Unit] = {}
        for u in data["units"]:
            w = u["word"].lower()
            if len(w) < 3 or not w.isalpha() or not w.isascii() or w in banned:
                continue
            self.units[w] = Unit(w, u["kind"], float(u["budget"]), int(u.get("scrabble", 0)), u, _mask(w), known.get(w))
        self._by_len = sorted(self.units.values(), key=lambda x: -x.budget)

    def __contains__(self, w: str) -> bool:
        return w.lower() in self.units

    def get(self, w: str) -> Unit | None:
        return self.units.get(w.lower())

    # ---- solving -------------------------------------------------------------------------
    def score(self, u: Unit) -> float:
        s = u.budget
        if u.word in self.top_picks:
            s *= 1.10
        return s

    def candidates(self, rack: str, kinds: set[str] | None = None) -> list[Suggestion]:
        """All dictionary words buildable from the rack, best first. '?' = blank tile."""
        rack = rack.lower()
        blanks = rack.count("?")
        letters = Counter(c for c in rack if c.isalpha())
        rmask = _mask("".join(letters))
        n = sum(letters.values()) + blanks
        out: list[Suggestion] = []
        for u in self._by_len:
            if len(u.word) > n:
                continue
            if kinds and u.kind not in kinds:
                continue
            if not blanks and (u.mask & ~rmask):
                continue
            need = Counter(u.word)
            missing = sum(max(0, c - letters.get(ch, 0)) for ch, c in need.items())
            if missing <= blanks:
                out.append(Suggestion(u, self.score(u)))
        out.sort(key=lambda s: (-s.score, -len(s.word)))
        return out

    def best_plan(self, rack: str, cands: list[Suggestion] | None = None, top: int = 120, max_words: int = 4):
        """Disjoint words that maximise total power for one rack (each tile used once,
        rack refills between waves). Returns (total_score, [Suggestion, ...])."""
        rack = rack.lower()
        cands = (cands if cands is not None else self.candidates(rack))[:top]
        start = Counter(c for c in rack if c.isalpha())
        start["?"] = rack.count("?")
        need = [Counter(c.word) for c in cands]
        best: list = [0.0, []]

        def fits(left: Counter, n: Counter) -> Counter | None:
            rest = left.copy()
            for ch, k in n.items():
                have = rest.get(ch, 0)
                if have >= k:
                    rest[ch] = have - k
                else:
                    rest[ch] = 0
                    rest["?"] -= k - have
                    if rest["?"] < 0:
                        return None
            return rest

        def dfs(i: int, left: Counter, total: float, chosen: list, depth: int):
            value = total
            if chosen and sum(left.values()) == 0:
                value += CLEAR_BONUS_FLAT + CLEAR_BONUS_FRAC * total  # rack clear pays resources/relics
            if value > best[0]:
                best[0], best[1] = value, list(chosen)
            if depth == max_words:
                return
            remaining = sum(left.values())
            for j in range(i, len(cands)):
                if len(cands[j].word) > remaining:
                    continue
                # Upper bound: no later word scores more than this one (sorted), so prune.
                ub = total + cands[j].score * min(max_words - depth, remaining // 3)
                if ub * (1 + CLEAR_BONUS_FRAC) + CLEAR_BONUS_FLAT <= best[0]:
                    break
                rest = fits(left, need[j])
                if rest is not None:
                    chosen.append(cands[j])
                    dfs(j + 1, rest, total + cands[j].score, chosen, depth + 1)
                    chosen.pop()

        dfs(0, start, 0.0, [], 0)
        return best[0], best[1]

    def best_pairs(self, rack: str, cands: list[Suggestion] | None = None, top: int = 250, k: int = 3):
        """Two disjoint words that together use as much of the rack as possible."""
        rack = rack.lower()
        cands = (cands if cands is not None else self.candidates(rack))[:top]
        letters = Counter(c for c in rack if c.isalpha())
        blanks = rack.count("?")
        pairs: list[tuple[float, int, Suggestion, Suggestion]] = []
        for i, a in enumerate(cands):
            rest = letters - Counter(a.word)
            used_blanks = max(0, len(a.word) - sum((letters - rest).values()))
            b_blanks = blanks - used_blanks
            for b in cands[i + 1:]:
                need = Counter(b.word)
                miss = sum(max(0, c - rest.get(ch, 0)) for ch, c in need.items())
                if miss <= b_blanks:
                    used = len(a.word) + len(b.word)
                    pairs.append((a.score + b.score, used, a, b))
        pairs.sort(key=lambda p: (-p[1], -p[0]))
        return pairs[:k]
