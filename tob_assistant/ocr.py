"""Read the rack (and inventory) from a 1456x819 game frame with Windows' built-in OCR."""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

import winocr

# Design-space regions (1456x819). Calibrate with `py -m tob_assistant --debug-capture`.
RACK_BOX = (400, 704, 1245, 812)
# The panel has two tile rows: the rack (top) and the word being typed (bottom).
RACK_ROW_BOX = (400, 704, 1245, 759)
TYPED_ROW_BOX = (400, 759, 1245, 812)
INVENTORY_BOX = (222, 690, 400, 815)
FULL_BOX = (0, 0, 1456, 819)

# Common single-glyph OCR confusions on big capital tiles.
FIX = {"0": "O", "1": "I", "|": "I", "!": "I", "l": "I", "5": "S", "8": "B", "2": "Z", "6": "G", "$": "S"}


@dataclass
class OcrWord:
    text: str
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def ocr_words(img: Image.Image, box: tuple[int, int, int, int], scale: float = 2.0, invert: bool = False) -> list[OcrWord]:
    """OCR a design-space box; returned coordinates are in design space."""
    crop = img.crop(box)
    if scale != 1:
        crop = crop.resize((int(crop.width * scale), int(crop.height * scale)), Image.LANCZOS)
    crop = ImageOps.grayscale(crop)
    if invert:
        crop = ImageOps.invert(crop)
    crop = ImageOps.autocontrast(crop).convert("RGB")
    res = winocr.recognize_pil_sync(crop, "en")
    out: list[OcrWord] = []
    for line in res.get("lines", []):
        for w in line.get("words", []):
            r = w["bounding_rect"]
            out.append(OcrWord(w["text"], box[0] + r["x"] / scale, box[1] + r["y"] / scale, r["width"] / scale, r["height"] / scale))
    return out


def _glyph_boxes(gray: np.ndarray, dark: bool) -> list[tuple[int, int, int, int]]:
    """Big glyph bounding boxes (x0,y0,x1,y1) in a grayscale crop, left to right."""
    mask = gray < 110 if dark else gray > 200
    cols = mask.sum(axis=0) > 0
    boxes = []
    x = 0
    W = mask.shape[1]
    while x < W:
        if not cols[x]:
            x += 1
            continue
        x0 = x
        while x < W and cols[x]:
            x += 1
        sub = mask[:, x0:x]
        ys = np.where(sub.any(axis=1))[0]
        # Split the column run into vertical blobs and keep the tallest (the letter, not the score).
        runs, start = [], ys[0]
        for a, b in zip(ys, ys[1:]):
            if b - a > 2:
                runs.append((start, a))
                start = b
        runs.append((start, ys[-1]))
        y0, y1 = max(runs, key=lambda r: r[1] - r[0])
        boxes.append((x0, int(y0), x, int(y1) + 1))
    # Drop tile borders / separators: very thin or very wide runs.
    boxes = [b for b in boxes if b[2] - b[0] > 3 and (b[2] - b[0]) <= 2.0 * (b[3] - b[1])]
    if not boxes:
        return []
    hs = sorted(b[3] - b[1] for b in boxes)
    hmax = float(hs[len(hs) // 2])  # median height: robust to one tall outlier
    boxes = [b for b in boxes if 0.65 * hmax <= b[3] - b[1] <= 1.5 * hmax]
    # Real tile letters are big; a panel full of tiny text is not a rack.
    if hmax < 14:
        return []
    return boxes


def _read_rack_glyphs(img: Image.Image) -> str:
    """Segment tile glyphs and OCR them packed into one tight 'word' (Windows OCR reads
    words far better than isolated letters)."""
    return _read_glyph_row(img, RACK_BOX, min_count=3)


def _read_glyph_row(img: Image.Image, box, min_count: int = 1) -> str:
    crop = ImageOps.grayscale(img.crop(box))
    g = np.asarray(crop)
    best = ""
    for dark in (True, False):
        boxes = _glyph_boxes(g, dark)
        if not (min_count <= len(boxes) <= 20):
            continue
        h = max(b[3] - b[1] for b in boxes)
        gap = max(3, h // 5)
        pad = h // 2
        # A rendered context word in front: Windows OCR skips lone letters otherwise.
        font = ImageFont.truetype("arialbd.ttf", h)
        lead = int(ImageDraw.Draw(Image.new("L", (1, 1))).textlength("Total ", font=font))
        W = lead + sum(b[2] - b[0] for b in boxes) + gap * (len(boxes) - 1) + 2 * pad
        strip = Image.new("L", (W, h + 2 * pad), 255)
        ImageDraw.Draw(strip).text((pad, pad + h), "Total", font=font, fill=0, anchor="ls")
        x = pad + lead
        for b in boxes:
            glyph = crop.crop(b)
            if not dark:
                glyph = ImageOps.invert(glyph)
            strip.paste(glyph, (x, pad + (h - (b[3] - b[1]))))
            x += b[2] - b[0] + gap
        scale = max(1.0, 48 / h)
        strip = strip.resize((int(strip.width * scale), int(strip.height * scale)), Image.LANCZOS)
        res = winocr.recognize_pil_sync(ImageOps.autocontrast(strip).convert("RGB"), "en")
        raw = re.sub(r"^\s*Total\s*", "", res.get("text", ""), flags=re.I)
        text = "".join(FIX.get(c, c) for c in raw.replace(" ", ""))
        text = re.sub(r"[^A-Za-z?]", "", text).upper()
        if len(text) == len(boxes):
            return text
        if abs(len(text) - len(boxes)) < abs(len(best) - len(boxes)) or not best:
            best = text if len(text) >= min_count else best
    return best


def read_rack_rows(img: Image.Image) -> tuple[str, str]:
    """(letters still in the rack row, letters moved to the typing row below it)."""
    return _read_glyph_row(img, RACK_ROW_BOX, 1), _read_glyph_row(img, TYPED_ROW_BOX, 1)


def read_colored_text(img: Image.Image, box, rgb: tuple[int, int, int], tol: int = 70) -> str:
    """OCR big glyphs of one colour (e.g. the orange score digits) via a tight glyph strip."""
    a = np.asarray(img.crop(box).convert("RGB"), dtype=np.int16)
    mask = (np.abs(a - np.array(rgb)).sum(axis=2) < tol)
    if mask.sum() < 20:
        return ""
    g = Image.fromarray(np.where(mask, 0, 255).astype(np.uint8), "L")
    bb = g.point(lambda v: 255 - v).getbbox()
    if not bb:
        return ""
    glyphs = g.crop(bb)
    if glyphs.height < 36:  # small HUD text: enlarge before OCR
        k = 40 / glyphs.height
        glyphs = glyphs.resize((max(1, int(glyphs.width * k)), 40), Image.LANCZOS)
    # Windows OCR ignores lone digits/letters; a rendered context word in front fixes that.
    font = ImageFont.truetype("arialbd.ttf", max(10, glyphs.height))
    canvas = Image.new("L", (glyphs.width + 40 + glyphs.height * 4, glyphs.height + 40), 255)
    d = ImageDraw.Draw(canvas)
    d.text((10, 20 + glyphs.height), "Total", font=font, fill=0, anchor="ls")
    canvas.paste(glyphs, (int(10 + d.textlength("Total ", font=font)), 20))
    text = winocr.recognize_pil_sync(canvas.convert("RGB"), "en").get("text", "")
    return re.sub(r"^\s*Tota[lI1|]\s*", "", text).replace(" ", "")


def read_rack(img: Image.Image) -> str:
    """All rack tiles, upper case ('' if no rack is visible). Letters you have started
    typing move to the row below the rack; they still count as part of the rack."""
    try:
        top, typed = read_rack_rows(img)
        if len(top) + len(typed) >= 3:
            return top + typed
    except Exception:
        pass
    words = ocr_words(img, RACK_BOX, scale=2.0)
    if not words:
        return ""
    # Tiles share one big glyph height; small score digits / labels are dropped.
    hmax = max(w.h for w in words)
    if hmax < 20:  # menu prompts / small UI text, not tiles
        return ""
    letters: list[tuple[float, str]] = []
    for w in words:
        if w.h < 0.6 * hmax or w.text.islower():
            continue
        text = "".join(FIX.get(c, c) for c in w.text)
        text = re.sub(r"[^A-Za-z?]", "", text)
        if not text:
            continue
        # Lower-case output for a lone big glyph is still a tile letter.
        step = w.w / len(text)
        for i, c in enumerate(text):
            letters.append((w.x + step * (i + 0.5), c.upper()))
    letters.sort()
    return "".join(c for _, c in letters)


def read_inventory(img: Image.Image) -> list[str]:
    words = ocr_words(img, INVENTORY_BOX, scale=2.5)
    return [w.text.upper() for w in words if re.fullmatch(r"[A-Z]{3,}", w.text)]


def find_text(img: Image.Image, pattern: str, box: tuple[int, int, int, int] = FULL_BOX) -> list[OcrWord]:
    rx = re.compile(pattern, re.I)
    return [w for w in ocr_words(img, box, scale=1.0) if rx.search(w.text)]
