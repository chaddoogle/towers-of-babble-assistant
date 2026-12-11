"""Find resource nodes on the map by colour: wood (green trees), crystal (blue), ore (dark grey)."""
from __future__ import annotations

import numpy as np
from PIL import Image

MAP = (0, 50, 1456, 665)
CELL = 8  # analysis cell in design px


def find_nodes(frame: Image.Image) -> list[tuple[str, float, float]]:
    """[(resource, x, y)] in design coords."""
    x0, y0, x1, y1 = MAP
    w, h = (x1 - x0) // CELL, (y1 - y0) // CELL
    a = np.asarray(frame.crop(MAP).convert("RGB").resize((w, h), Image.BOX), dtype=np.int16)
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    masks = {
        "wood": (g > r + 25) & (g > b + 5) & (g > 120),
        "crystal": (b > r + 50) & (b > g + 20) & (b > 170),
        "ore": (r < 100) & (g < 100) & (b < 100) & (np.abs(r - b) < 20),
    }
    out = []
    for res, m in masks.items():
        seen = np.zeros_like(m)
        for (cy, cx) in zip(*np.nonzero(m)):
            if seen[cy, cx]:
                continue
            stack, pts = [(cy, cx)], []
            seen[cy, cx] = True
            while stack:
                y, x = stack.pop()
                pts.append((y, x))
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        ny, nx = y + dy, x + dx
                        if 0 <= ny < h and 0 <= nx < w and m[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            stack.append((ny, nx))
            if 3 <= len(pts) <= 60:  # node-sized blobs only
                ys, xs = zip(*pts)
                out.append((res, x0 + (np.mean(xs) + 0.5) * CELL, y0 + (np.mean(ys) + 0.5) * CELL))
    return out
