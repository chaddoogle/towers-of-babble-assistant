"""Meta-word ideas.

Tower first letters that line up exactly on the map (left to right or top to bottom)
spell bonus "meta words"; crossing words share a letter. Hovering a tower shows them,
e.g. VIA (across) +0.21 Hrv Spd, NIP (down) +19.75 Slow.

The map itself can't be read reliably, so this works from the buildings you've played
this level: it finds short dictionary words that one more tower from your rack would
complete, and you line the towers up.
"""
from __future__ import annotations

from collections import Counter
from itertools import permutations


def ideas(dictionary, placed: list[str], rack_towers: list, limit: int = 3, max_len: int = 4):
    """[(meta_word, tower_to_play, letters_from_board, bonus_summary)] best first."""
    firsts = [w[0].lower() for w in placed if w]
    if not firsts or not rack_towers:
        return []
    have = Counter(firsts)
    seen, out = set(), []
    for t in rack_towers:
        c = t.word[0]
        for n in range(2, max_len):  # letters taken from the board
            for combo in set(permutations(firsts, n)):
                if Counter(combo) - have:
                    continue
                # The new tower can go at either end of the line (or in a gap).
                for pos in range(n + 1):
                    w = "".join(combo[:pos]) + c + "".join(combo[pos:])
                    if w in seen:
                        continue
                    u = dictionary.get(w)
                    if u and len(w) >= 3:
                        seen.add(w)
                        out.append((u.budget, w.upper(), t.word.upper(), "".join(combo).upper(), u.summary()))
    out.sort(key=lambda x: -x[0])
    return [x[1:] for x in out[:limit]]
