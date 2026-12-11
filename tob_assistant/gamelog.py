"""Append-only learning log of everything the overlay sees (JSON Lines).

Default file: C:/Users/<you>/OneDrive/TowersOfBabble/logs/game_log.jsonl
Override with TOB_LOG_PATH; switch off with TOB_LOG=0 or `--no-log`.

To stay cheap, a screen region is only OCR'd when its pixels changed, and each card,
preview or tooltip is logged once (de-duplicated by its text).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import winocr
from PIL import Image, ImageOps

from . import ocr

WAVE_BOX = (195, 6, 258, 28)  # "Wave n/N" at the top-left of a level

DEFAULT_LOG =Path.home() / "OneDrive" / "TowersOfBabble" / "logs" / "game_log.jsonl"

# Design-space regions watched for changes.
REGIONS = {
    "hud": (0, 0, 1456, 60),          # wave counter, Start Wave, resources
    "center": (250, 60, 1210, 660),   # cards, previews, relic offers, level result, tooltips
    "void_input": (398, 765, 970, 797),  # the Void's "type a word to load a level" box
}


def _sig(img: Image.Image, box) -> np.ndarray:
    return np.asarray(img.crop(box).convert("L").resize((48, 24)), dtype=np.int16)


def _lines(words: list[ocr.OcrWord], tol: float = 8) -> list[tuple[float, float, str]]:
    """Group OCR words into text lines (y, x, text), top to bottom."""
    bands: list[list[ocr.OcrWord]] = []
    for w in sorted(words, key=lambda w: w.cy):
        if bands and abs(bands[-1][0].cy - w.cy) < tol:
            bands[-1].append(w)
        else:
            bands.append([w])
    out = []
    for band in bands:
        band.sort(key=lambda w: w.x)
        cur = [band[0]]
        for w in band[1:]:
            if w.x - (cur[-1].x + cur[-1].w) < max(25, cur[-1].h * 2.5):
                cur.append(w)
            else:
                out.append((cur[0].cy, cur[0].x, " ".join(x.text for x in cur)))
                cur = [w]
        out.append((cur[0].cy, cur[0].x, " ".join(x.text for x in cur)))
    return sorted(out)


_DIGITS = str.maketrans({"I": "1", "l": "1", "|": "1", "O": "0", "o": "0", "S": "5", "B": "8"})


def _num(s: str) -> int | None:
    s = s.translate(_DIGITS)
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


class GameLogger:
    def __init__(self, path: Path | None = None, enabled: bool | None = None):
        if enabled is None:
            enabled = os.environ.get("TOB_LOG", "1") not in ("0", "false", "off")
        self.enabled = enabled
        self.path = Path(os.environ.get("TOB_LOG_PATH") or path or DEFAULT_LOG)
        self.level: str | None = None
        self.wave: int | None = None
        self._sigs: dict[str, np.ndarray] = {}
        self._seen: set[str] = set()
        self._last_rack = ""
        self._waves_started = 0
        self._start_visible = True
        self.waves_total: int | None = None
        self.level_buildings: list[str] = []  # buildings played this level (for meta words)
        self._lock = threading.Lock()
        self.last_suggested: set[str] = set()
        self.pending_autoplay: set[str] = set()

    # ---- writing --------------------------------------------------------------------------
    def log(self, event: str, **fields) -> None:
        if not self.enabled:
            return
        rec = {"ts": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
               "event": event, "level": self.level, "wave": self.wave}
        rec.update(fields)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def once(self, event: str, key_text: str, **fields) -> None:
        key = event + ":" + hashlib.sha1(re.sub(r"\s+", " ", key_text.lower()).encode()).hexdigest()
        if key in self._seen:
            return
        self._seen.add(key)
        self.log(event, **fields)

    def note(self, text: str) -> None:
        self.log("note", text=text)

    # ---- observing ------------------------------------------------------------------------
    def _changed(self, img: Image.Image, name: str) -> bool:
        s = _sig(img, REGIONS[name])
        prev = self._sigs.get(name)
        if prev is not None:
            # Max over the grid catches small changes (a button appearing) that a mean would miss.
            if float(np.abs(s - prev).max()) < 25:
                return False
        self._sigs[name] = s
        return True

    def observe(self, img: Image.Image, rack: str, dictionary, wave_crop: Image.Image | None = None) -> None:
        """wave_crop: full-resolution crop of WAVE_BOX (the tiny "Wave n/N" counter)."""
        if not self.enabled:
            return
        try:
            if self._changed(img, "hud"):
                self._read_hud(img, wave_crop)
            if self._changed(img, "center"):
                self._read_center(img)
            if len(rack) < 3 and self._changed(img, "void_input"):
                self._read_void_input(img)
            self._track_rack(rack, dictionary)
        except Exception as e:  # logging must never break the overlay
            self.log("note", text=f"logger error: {type(e).__name__}: {e}")

    def _read_hud(self, img: Image.Image, native: Image.Image | None = None) -> None:
        words = ocr.ocr_words(img, REGIONS["hud"], scale=2.0)
        text = " ".join(w.text for w in words)
        if not re.search(r"\bWave\b", text, re.I):
            return
        # In a level the name is printed in big orange letters at the top-left.
        name = next((w.text.upper() for w in words if w.x < 200 and w.y < 22 and re.fullmatch(r"[A-Z]{3,}", w.text)), None)
        if name and name != self.level:
            self.level, self.wave, self._waves_started = name, 1, 0
            self._start_visible = True
            self.level_buildings = []
        # Read "Wave n/N" from the full-resolution frame (too small once scaled down).
        read = self._read_wave_counter(native)
        if read:
            self.wave, self.waves_total = read
        else:
            # Fallback: count waves by the Start Wave button disappearing.
            start_visible = bool(re.search(r"START\s+WAVE", text, re.I))
            if self._start_visible and not start_visible:
                self._waves_started += 1
            self._start_visible = start_visible
            m = re.search(r"\bWave\s*(\d+)", text)  # endless mode prints a readable number
            if m:
                self.wave = int(m.group(1))
            elif self.level:
                self.wave = self._waves_started + (1 if start_visible else 0) or 1

    def _read_wave_counter(self, native) -> tuple[int, int | None] | None:
        if native is None:
            return None
        crop = ImageOps.grayscale(native)
        crop = crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS)
        crop = ImageOps.expand(crop, border=20, fill=255)
        text = winocr.recognize_pil_sync(crop.convert("RGB"), "en").get("text", "")
        m = re.search(r"wave\s*([\dIlOo|]{1,2})\s*/\s*([\dIlOo|]{1,3})", text, re.I)
        if m:
            return _num(m.group(1)), _num(m.group(2))
        m = re.search(r"wave\s*([\dIlOo|/]+)", text, re.I)
        if not m:
            return None
        s = m.group(1).translate(_DIGITS).replace("/", "1")
        if not s.isdigit():
            return None
        # A "/" misread as "1": "7110" = 7/10, "1210" = 12/10 (endless).
        if self.waves_total and s.endswith(str(self.waves_total)) and len(s) > len(str(self.waves_total)) + 1:
            head = s[: -len(str(self.waves_total)) - 1]
            if head.isdigit():
                return int(head), self.waves_total
        if len(s) >= 4 and s[-3] == "1":
            return int(s[:-3]), int(s[-2:])
        n = int(s)
        return (n, self.waves_total) if n < 100 else None

    def _read_void_input(self, img: Image.Image) -> None:
        """On the Void screen the level is the word typed into the bottom box."""
        words = ocr.ocr_words(img, REGIONS["void_input"], scale=2.0)
        text = " ".join(w.text for w in words if w.x < 900)
        if not text or re.search(r"type a word|load a level", text, re.I):
            return
        m = re.fullmatch(r"\s*([A-Za-z]{3,})\s*", text)
        if m and m.group(1).upper() != self.level:
            self.level, self.wave = m.group(1).upper(), None
            self.log("note", text=f"level selected: {self.level}")

    def _read_center(self, img: Image.Image) -> None:
        words = ocr.ocr_words(img, REGIONS["center"], scale=1.0)
        if not words:
            return
        lines = _lines(words)
        texts = [t for _, _, t in lines]
        blob = "\n".join(texts)

        m = re.search(r"Level\s+(Clear(?:ed)?|Failed)\W*([A-Z]{3,})", blob)
        if m:
            self.level = m.group(2).upper()
        if re.search(r"Level\s+(Clear|Failed)|survived", blob, re.I):
            # Waves and rank are printed in big digits: OCR their panel at a smaller scale.
            orange = (245, 135, 25)
            w_txt = ocr.read_colored_text(img, (412, 195, 668, 240), orange, tol=90)
            r_txt = ocr.read_colored_text(img, (412, 243, 668, 292), orange, tol=90)
            score_text = f"waves {w_txt} rank {r_txt}"
            waves = _num(w_txt)
            rank_m = re.search(r"#?\s*([\dIlOo]+)", r_txt)
            towers = [w.text for w in words if 660 <= w.x <= 740 and 220 <= w.y <= 460 and re.fullmatch(r"[A-Z]{3,}", w.text)]
            outcome = "failed" if re.search(r"Level\s+Failed", blob, re.I) else "cleared"
            self.once("level_result", f"{self.level} {outcome} {blob[:200]}", outcome=outcome, waves_survived=waves,
                      rank=_num(rank_m.group(1)) if rank_m else None, top_damage_towers=towers,
                      raw=texts + ["score: " + score_text])

        if re.search(r"New\s+Word\s+Discovered", blob, re.I):
            i = next(k for k, t in enumerate(texts) if re.search(r"New\s+Word", t, re.I))
            body = texts[i + 1:i + 14]
            word = next((t for t in body if re.fullmatch(r"[A-Z]{3,}", t.strip())), None)
            kind = next((k for k in ("tower", "harvester", "mod") if re.search(k, " ".join(body), re.I)), None)
            stats = [t for t in body if t != word]
            self.once("new_word_card", blob, word=word, type=kind, stats=stats)

        if re.search(r"\bHP\b", blob) and re.search(r"\bDMG\b", blob, re.I) and re.search(r"ARMOU?R", blob, re.I):
            self.once("wave_preview", blob, raw=texts)

        metas = [t for t in texts if re.search(r"^[A-Z]{2,}\s*\((across|down)\)\s*[+\-]", t, re.I)]
        for t in metas:
            self.once("meta_word", t, text=t)

        if re.search(r"\brelic", blob, re.I) and len(texts) >= 3:
            caps = [t for t in texts if re.fullmatch(r"[A-Z][A-Za-z]{3,}", t.strip())]
            if caps:
                self.once("relic_offer", blob, choices=caps, raw=texts)

    def _track_rack(self, rack: str, dictionary) -> None:
        if len(rack) >= 3 and rack != self._last_rack:
            prev = self._last_rack
            self.log("rack", letters=rack)
            # Letters that left the rack (without a refill) = a word was played.
            if prev and len(rack) < len(prev):
                gone = Counter(prev) - Counter(rack)
                if sum(gone.values()) == len(prev) - len(rack) and sum(gone.values()) >= 3:
                    self._log_played(gone, dictionary)
            self._last_rack = rack

    def _log_played(self, gone: Counter, dictionary) -> None:
        letters = "".join(sorted(gone.elements())).lower()
        matches = [u.word for u in dictionary.units.values() if len(u.word) == len(letters) and "".join(sorted(u.word)) == letters] \
            if len(letters) <= 15 else []
        if not matches:
            return  # most likely an OCR flicker, not a real play
        auto = [w for w in matches if w in self.pending_autoplay]
        sug = [w for w in matches if w in self.last_suggested]
        if auto:
            word, source = auto[0], "autoplay"
            self.pending_autoplay.discard(word)
        elif sug:
            word, source = sug[0], "suggestion"
        else:
            word, source = (max(matches, key=lambda w: dictionary.units[w].budget) if matches else None), "user"
        u = dictionary.get(word) if word else None
        if u and u.kind in ("TOWER", "HARVESTER"):
            self.level_buildings.append(word.upper())
        self.log("word_played", word=word.upper() if word else None, source=source,
                 letters=letters.upper(), anagrams=[m.upper() for m in matches[:8]])
