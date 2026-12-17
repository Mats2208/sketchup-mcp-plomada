"""The pictures of look and compare: rulers in model mm on parallel views, and a light contact sheet."""

from __future__ import annotations

import contextlib
import io
import math
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageStat

MAX_BYTES = 350_000  # of the sheet returned
SHEET_PX = 1568  # long side of the sheet: a larger one is scaled down before the model sees it
RULER = 30  # px
LABEL = 22  # px
TALL = 0.85  # height of a cell over its width, at most
FOLDERS_KEPT = 20
BLANK_STDDEV = 1.5  # grey levels; an image with less than this shows nothing

INK = (40, 40, 40)
PAPER = (255, 255, 255)
STRIP = (238, 238, 234)


def font(size: int) -> Any:
    return ImageFont.load_default(size=size)


def new_folder(kind: str) -> Path:
    """A fresh folder in %TEMP%; the oldest of its kind go."""
    base = Path(tempfile.gettempdir()) / f"plomada_{kind}"
    base.mkdir(exist_ok=True)
    old = sorted(p for p in base.iterdir() if p.is_dir())
    for p in old[: max(0, len(old) - FOLDERS_KEPT + 1)]:
        with contextlib.suppress(OSError):
            shutil.rmtree(p)
    path = base / f"{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() // 1_000_000 % 1000:03d}"
    path.mkdir(exist_ok=True)
    return path


def nice_step(span: float, px: int, every: int = 85) -> float:
    """A round distance (1, 2 or 5 times a power of ten) about +every+ px apart."""
    raw = max(abs(span) * every / max(px, 1), 1e-6)
    power = 10 ** math.floor(math.log10(raw))
    return next(power * k for k in (1, 2, 5, 10) if power * k >= raw * 0.999)


def ticks(lo: float, hi: float, step: float) -> list[float]:
    a, b = min(lo, hi), max(lo, hi)
    return [i * step for i in range(math.ceil(a / step), math.floor(b / step) + 1)]


def with_rulers(img: Image.Image, frame: dict[str, Any]) -> Image.Image:
    """The image with a ruler under it and one on its left: the model coordinates in mm of what it shows.
    frame: {"u": [axis, at the left edge, at the right], "v": [axis, at the bottom, at the top]}."""
    w, h = img.size
    left = RULER * 2
    out = Image.new("RGB", (w + left, h + RULER), STRIP)
    out.paste(img, (left, 0))
    d = ImageDraw.Draw(out)
    f = font(13)
    ax, u0, u1 = frame["u"]
    for t in ticks(u0, u1, nice_step(u1 - u0, w)):
        x = left + (t - u0) / (u1 - u0) * w
        if left + 45 < x < w + left - 20:  # the corner holds the names of the axes
            d.line([(x, h), (x, h + 6)], fill=INK)
            d.text((x, h + 8), f"{t:.0f}", fill=INK, font=f, anchor="ma")
    av, v0, v1 = frame["v"]
    for t in ticks(v0, v1, nice_step(v1 - v0, h)):
        y = h - (t - v0) / (v1 - v0) * h
        if 8 < y < h - 4:
            d.line([(left - 6, y), (left, y)], fill=INK)
            d.text((left - 8, y), f"{t:.0f}", fill=INK, font=f, anchor="rm")
    d.text((4, h + 8), f"{ax} across, {av} up", fill=(150, 30, 30), font=f)
    return out


def blank(img: Image.Image) -> bool:
    return max(ImageStat.Stat(img.convert("RGB").resize((160, 120))).stddev) < BLANK_STDDEV


def jpeg(img: Image.Image, limit: int = MAX_BYTES) -> bytes:
    """JPEG bytes under the limit: quality first, then size."""
    img = img.convert("RGB")
    quality = 85
    while True:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= limit or min(img.size) < 200:
            return buf.getvalue()
        if quality > 60:
            quality -= 10
        else:
            img = img.resize((round(img.width * 0.85), round(img.height * 0.85)), Image.Resampling.LANCZOS)


def sheet(items: list[tuple[str, Image.Image]]) -> Image.Image:
    """The images in rows, each under its number and name."""
    n = len(items)
    columns = 1 if n == 1 else 2 if n <= 4 else 3 if n <= 9 else 4
    cell = (SHEET_PX - 8 * (columns + 1)) // columns
    thumbs = []
    for name, img in items:
        k = min(cell / img.width, cell * TALL / img.height, 1.0)
        thumbs.append((name, img.resize((round(img.width * k), round(img.height * k)), Image.Resampling.LANCZOS)))
    rows = [thumbs[i : i + columns] for i in range(0, n, columns)]
    widths = [max(r[c][1].width for r in rows if c < len(r)) for c in range(min(columns, n))]
    height = 8 + sum(max(t.height for _, t in r) + LABEL + 8 for r in rows)
    out = Image.new("RGB", (8 + sum(w + 8 for w in widths), height), PAPER)
    d = ImageDraw.Draw(out)
    f = font(15)
    y = 8
    for i, r in enumerate(rows):
        x = 8
        for j, (name, t) in enumerate(r):
            d.text((x + 2, y), f"{i * columns + j + 1}. {name}", fill=INK, font=f)
            out.paste(t, (x, y + LABEL))
            d.rectangle([x, y + LABEL, x + t.width - 1, y + LABEL + t.height - 1], outline=(190, 190, 190))
            x += widths[j] + 8
        y += max(t.height for _, t in r) + LABEL + 8
    if max(out.size) > SHEET_PX:
        k = SHEET_PX / max(out.size)
        out = out.resize((round(out.width * k), round(out.height * k)), Image.Resampling.LANCZOS)
    return out


def finish(images: list[dict[str, Any]]) -> bytes:
    """Puts rulers on the files of the parallel views, marks the empty ones, and returns the sheet (JPEG)."""
    cells = []
    for row in images:
        path = Path(row["path"])
        with Image.open(path) as im:
            img = im.convert("RGB")
        if blank(img):
            row.setdefault("notes", []).append("the image is blank: nothing to see from here")
        if row.get("frame"):
            img = with_rulers(img, row["frame"])
            if path.suffix == ".jpg":
                img.save(path, quality=90)
            else:
                img.save(path)
        cells.append((row["name"], img))
    return jpeg(sheet(cells))
