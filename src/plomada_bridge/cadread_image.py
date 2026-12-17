"""0.8: a picture of a zone made to be read: one colour per layer with its legend, walls heavier, room names kept
legible, and a ruler in the same local mm every other cadread function speaks.

It draws the index itself, so what is seen is what query and measure answer about. preview.render stays the
faithful plot of a drawing; this is the working picture.
"""

from __future__ import annotations

import colorsys
import fnmatch
import io
import math
import tempfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from . import cadread_index as ix
from .cadread_index import CadReadError
from .cadread_sheet import View, layer_role, num, one_line, text_kind
from .preview import MAX_BYTES

SS = 2  # drawn this many times larger, then reduced: smooth lines
MARGIN = 46  # px around the drawing, where the ruler goes
LEGEND_ROW = 18
LEGEND_COL = 230
MIN_TEXT = 11  # px: names smaller than this are enlarged to it
MAX_SIDE = (400, 3000)
ROLE_INK = {"wall": (20, 20, 20), "texts": (60, 55, 70), "annotation": (105, 120, 140)}
PALETTE = (
    (214, 39, 40), (31, 119, 180), (44, 160, 44), (148, 103, 189), (230, 126, 0), (0, 150, 160),
    (200, 60, 150), (130, 90, 50), (110, 130, 0), (70, 80, 200), (190, 140, 0), (90, 140, 110),
)  # fmt: skip
MARK = (230, 0, 60)
STEPS = (100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000)


def matches(name: str, patterns: list[str] | None) -> bool:
    """Whether a layer or block name is one of patterns: case ignored, * and ? as wildcards."""
    up = name.upper()
    return any(up == p.upper() or fnmatch.fnmatchcase(up, p.upper()) for p in patterns or [])


@lru_cache(maxsize=64)
def _font(px: int) -> Any:
    return ImageFont.truetype(io.BytesIO(_face()), max(px, 6))


@lru_cache(maxsize=1)
def _face() -> bytes:
    import pymupdf  # its built-in Helvetica has the accents Pillow's default font lacks

    return pymupdf.Font("helv").buffer


def layer_colours(names: list[str]) -> dict[str, tuple[int, int, int]]:
    """A colour per layer, the same for a layer whatever else is drawn (names: every layer of the file, in order).
    Wall layers are black, texts and annotation greys."""
    out = {}
    i = 0
    for name in names:
        if role_colour := ROLE_INK.get(layer_role(name) or ""):
            out[name] = role_colour
            continue
        base = PALETTE[i % len(PALETTE)]
        turn = i // len(PALETTE)
        if turn:  # a second turn of the palette, darker, then lighter
            h, light, s = colorsys.rgb_to_hls(*(c / 255 for c in base))
            base = tuple(round(255 * c) for c in colorsys.hls_to_rgb(h, light * (0.62 if turn % 2 else 1.35), s))
        out[name] = base
        i += 1
    return out


def _tint(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(round(255 - (255 - v) * k) for v in c)


def _area(ring: list[tuple[float, float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1], strict=True))) / 2.0


def _holds(ring: list[tuple[float, float]], p: tuple[float, float]) -> bool:
    inside = False
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1], strict=True):
        if (y0 > p[1]) != (y1 > p[1]) and p[0] < (x1 - x0) * (p[1] - y0) / (y1 - y0) + x0:
            inside = not inside
    return inside


class Canvas:
    """The page: local mm to pixels, and the layers of ink."""

    def __init__(self, box: ix.Box, side: int, legend: int) -> None:
        w, h = box[2] - box[0], box[3] - box[1]
        room = side - 2 * MARGIN
        self.s = room / max(w, h)  # px per mm
        self.w = max(round(w * self.s), 260) + 2 * MARGIN
        self.plot_h = max(round(h * self.s), 120) + 2 * MARGIN
        self.per_row = max(1, (self.w - 2 * MARGIN) // LEGEND_COL)
        legend_rows = math.ceil(legend / self.per_row)
        self.h = self.plot_h + legend_rows * LEGEND_ROW + (8 if legend_rows else 0)
        self.box = (
            box[0],
            box[1],
            box[0] + (self.w - 2 * MARGIN) / self.s,
            box[1] + (self.plot_h - 2 * MARGIN) / self.s,
        )
        self.img = Image.new("RGB", (self.w * SS, self.h * SS), "white")
        self.draw = ImageDraw.Draw(self.img)
        self.taken: list[tuple[float, float, float, float]] = []

    def px(self, p: tuple[float, float]) -> tuple[float, float]:
        return (
            (MARGIN + (p[0] - self.box[0]) * self.s) * SS,
            (self.plot_h - MARGIN - (p[1] - self.box[1]) * self.s) * SS,
        )

    def line(self, pts: list[tuple[float, float]], colour: Any, width: float) -> None:
        if len(pts) > 1:
            self.draw.line([self.px(p) for p in pts], fill=colour, width=max(1, round(width * SS)), joint="curve")

    def hatch(self, rings: list, colour: Any, ink: float) -> None:
        big = sorted((r for r in rings if len(r) > 2), key=_area, reverse=True)
        if len(big) > 60:
            big = big[:60]
        for i, ring in enumerate(big):
            depth = sum(_holds(outer, ring[0]) for outer in big[:i])
            self.draw.polygon([self.px(p) for p in ring], fill=_tint(colour, ink) if depth % 2 == 0 else "white")

    def label(
        self, at: tuple[float, float], text: str, px: float, colour: Any, anchor: tuple[float, float] = (0.5, 0.5),
        rot: float = 0.0, force: bool = False,
    ) -> bool:  # fmt: skip
        """A text with a white halo; False when it would cover another one (unless force)."""
        font = _font(round(px * SS))
        l0, t0, r0, b0 = self.draw.multiline_textbbox((0, 0), text, font=font, align="center", spacing=2 * SS)
        w, h = r0 - l0, b0 - t0
        x, y = self.px(at)
        c, s = math.cos(rot), math.sin(rot)
        # centre of the text from its anchor
        dx, dy = (0.5 - anchor[0]) * w, (0.5 - anchor[1]) * h
        cx, cy = x + dx * c - dy * s, y - (dx * s + dy * c)
        ew, eh = abs(w * c) + abs(h * s), abs(w * s) + abs(h * c)
        low, right, floor = (MARGIN + 3) * SS, (self.w - MARGIN - 3) * SS, (self.plot_h - MARGIN - 3) * SS
        if low <= x <= right and low <= y <= floor:  # a text that starts inside stays inside
            cx = min(max(cx, low + ew / 2), max(right - ew / 2, low + ew / 2))
            cy = min(max(cy, low + eh / 2), max(floor - eh / 2, low + eh / 2))
        spot = (cx - ew / 2, cy - eh / 2, cx + ew / 2, cy + eh / 2)
        if not force and any(
            spot[0] < t[2] and spot[2] > t[0] and spot[1] < t[3] and spot[3] > t[1] for t in self.taken
        ):
            return False
        self.taken.append(spot)
        halo = 2 * SS
        if abs(rot) < 0.02:
            self.draw.multiline_text(
                (cx - w / 2 - l0, cy - h / 2 - t0), text, fill=colour, font=font, align="center", spacing=2 * SS,
                stroke_width=halo, stroke_fill="white",
            )  # fmt: skip
            return True
        tile = Image.new("RGBA", (int(w) + 4 * halo, int(h) + 4 * halo), (255, 255, 255, 0))
        ImageDraw.Draw(tile).multiline_text(
            (2 * halo - l0, 2 * halo - t0), text, fill=(*colour, 255), font=font, align="center", spacing=2 * SS,
            stroke_width=halo, stroke_fill=(255, 255, 255, 255),
        )  # fmt: skip
        tile = tile.rotate(math.degrees(rot), expand=True, resample=Image.Resampling.BICUBIC)
        self.img.paste(tile, (round(cx - tile.width / 2), round(cy - tile.height / 2)), tile)
        return True

    def ruler(self, grid_mm: float | None) -> float:
        """Grid lines every step, labelled in mm on the four sides; returns the step."""
        span = max(self.box[2] - self.box[0], self.box[3] - self.box[1])
        step = grid_mm or next((s for s in STEPS if span / s <= 16), STEPS[-1])
        while span / step > 60:
            step *= 2
        font = _font(11 * SS)
        d = self.draw
        for a in (0, 1):
            v = math.ceil(self.box[a] / step - 1e-9) * step
            while v <= self.box[a + 2]:
                p = self.px((v, self.box[1])) if a == 0 else self.px((self.box[0], v))
                lo, hi = MARGIN * SS, ((self.w if a else self.plot_h) - MARGIN) * SS
                name = f"{num(v)}"
                if a == 0:
                    d.line([(p[0], lo), (p[0], hi)], fill=(222, 226, 232), width=SS)
                    d.text((p[0], hi + 8 * SS), name, fill=(90, 90, 100), font=font, anchor="mt")
                    d.text((p[0], lo - 8 * SS), name, fill=(90, 90, 100), font=font, anchor="mb")
                else:
                    d.line([(lo, p[1]), (hi, p[1])], fill=(222, 226, 232), width=SS)
                    d.text((lo - 5 * SS, p[1]), name, fill=(90, 90, 100), font=font, anchor="rm")
                    d.text((hi + 5 * SS, p[1]), name, fill=(90, 90, 100), font=font, anchor="lm")
                v += step
        return step

    def frame(self) -> None:
        """Blanks what ran into the margins (called between the drawing and the ruler's numbers)."""
        m, w, h = MARGIN * SS, self.w * SS, self.plot_h * SS
        for r in ((0, 0, w, m), (0, h - m, w, self.h * SS), (0, 0, m, h), (w - m, 0, w, h)):
            self.draw.rectangle(r, fill="white")
        self.draw.rectangle((m, m, w - m, h - m), outline=(170, 176, 186), width=SS)

    def png(self) -> tuple[bytes, int, int]:
        img = self.img.reduce(SS)
        while True:
            for colours in (128, 48):
                out = io.BytesIO()
                img.quantize(colours, dither=Image.Dither.NONE).save(out, "PNG", optimize=True)
                if out.tell() <= MAX_BYTES:
                    return out.getvalue(), img.width, img.height
            img = img.resize((round(img.width * 0.85), round(img.height * 0.85)), Image.Resampling.LANCZOS)


def draw_view(
    view: View,
    layers: list[str] | None = None,
    hide: list[str] | None = None,
    side_px: int = 1500,
    grid_mm: float | None = None,
    texts: bool = True,
    highlight: list[str] | None = None,
    show_ids: bool = False,
    marks: list[dict[str, Any]] | None = None,
    faint: bool = False,
) -> dict[str, Any]:
    """The picture and how to read it; see cadread.image. faint draws everything in grey, for marks on top."""
    sheet = view.sheet
    side = int(min(max(side_px, MAX_SIDE[0]), MAX_SIDE[1]))
    ids = view.members()
    colours = layer_colours([lay["name"] for lay in sheet.layers])
    prims: list[tuple[int, tuple]] = []
    counts: Counter[str] = Counter()
    wanted = {h.upper() for h in highlight or []}
    known = {sheet.ents[n]["id"].upper() for n in ids}
    if missing := sorted(wanted - known):
        raise CadReadError(f"highlight: no entity {', '.join(missing[:8])} in this view")
    area = view.box or view.full
    tiny = 5.0 * max(area[2] - area[0], area[3] - area[1]) / side  # mm of 5 px: below it a block is just its box
    for n in ids:
        e = sheet.ents[n]
        b = view.local_box(e["box"])
        if "block" in e and max(b[2] - b[0], b[3] - b[1]) < tiny and e["id"].upper() not in wanted:
            drawn = [("l", e["l"], [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3]), (b[0], b[1])])]
        else:
            drawn = view.prims(n)
        for p in drawn:
            name = sheet.layer_name(p[1])
            if (layers and not matches(name, layers)) or matches(name, hide):
                continue
            prims.append((n, p))
        own = sheet.layer_name(e["l"])
        if not ((layers and not matches(own, layers)) or matches(own, hide)):
            counts[own] += 1
    if not prims:
        what = f"layers {layers}" if layers else "this view"
        raise CadReadError(f"nothing to draw in {what}; overview lists the layers and zones")
    if view.box is None and layers:
        area = ix.box_of(q for _, p in prims for q in ix.prim_points(p))
        pad = 0.03 * max(area[2] - area[0], area[3] - area[1], 100.0)
        area = (area[0] - pad, area[1] - pad, area[2] + pad, area[3] + pad)
    elif view.box is None:
        pad = 0.01 * max(area[2] - area[0], area[3] - area[1], 100.0)
        area = (area[0] - pad, area[1] - pad, area[2] + pad, area[3] + pad)
    inks = Counter(sheet.layer_name(p[1]) for _, p in prims)
    listed = [name for name, _ in inks.most_common(24)]
    page = Canvas(area, side, 0 if faint else len(listed))
    page.ruler(grid_mm)

    grey = (150, 154, 162)
    for _, p in prims:
        if p[0] == "h":
            c = colours[sheet.layer_name(p[1])]
            solid = p[3] and layer_role(sheet.layer_name(p[1])) in ("wall", "column")
            page.hatch(p[2], grey if faint else c, 0.45 if solid and not faint else 0.16)
    heavy: list[tuple] = []
    for _, p in prims:
        if p[0] not in ("l", "a"):
            continue
        name = sheet.layer_name(p[1])
        role = layer_role(name)
        item = (ix.prim_points(p), grey if faint else colours[name], 2.2 if role == "wall" else 1.6 if role else 1.0)
        if role == "wall":
            heavy.append(item)
        else:
            page.line(*item)
    for item in heavy:
        page.line(*item)

    tags: list[tuple] = []
    for n in ids:
        e = sheet.ents[n]
        if e["id"].upper() in wanted:
            for p in view.prims(n):
                if p[0] in ("l", "a"):
                    page.line(ix.prim_points(p), MARK, 3.0)
                elif p[0] == "h":
                    for ring in p[2]:
                        page.line([*ring, ring[0]], MARK, 3.0)
        if e["id"].upper() in wanted or (show_ids and not wanted):
            b = view.local_box(e["box"])
            tags.append((((b[0] + b[2]) / 2, (b[1] + b[3]) / 2), e["id"]))
    for m in marks or []:
        c = tuple(m.get("colour") or MARK)
        at = m.get("at")
        if "line" in m:
            page.line([tuple(q[:2]) for q in m["line"]], c, m.get("width", 3.0))
            at = at or m["line"][len(m["line"]) // 2 - (len(m["line"]) == 2)]
            if "at" not in m and len(m["line"]) == 2:
                at = [(m["line"][0][i] + m["line"][1][i]) / 2 for i in (0, 1)]
        elif "box" in m:
            x0, y0, x1, y1 = m["box"]
            page.line([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], c, 2.5)
            at = at or ((x0 + x1) / 2, (y0 + y1) / 2)
        elif at:
            x, y = page.px(at)
            r = 5 * SS
            page.draw.ellipse((x - r, y - r, x + r, y + r), outline=c, width=2 * SS)
        if m.get("label") and at:
            page.label(tuple(at[:2]), str(m["label"]), 12, c, force=True)

    skipped = 0
    for spot, tag in tags if len(tags) <= 400 else []:
        skipped += not page.label(spot, tag, 10, MARK if wanted else (170, 0, 90))
    if texts:
        rows = [p for _, p in prims if p[0] == "t"]
        kinds = {p[2][4]: text_kind(p[2][4]) for p in rows}
        rows.sort(key=lambda p: (kinds[p[2][4]] not in ("name", "level"), -p[2][2]))
        for p in rows:
            x, y, h, rot, text, hx, vy, _ = p[2]
            if not (area[0] <= x <= area[2] and area[1] <= y <= area[3]):
                continue
            px = h * page.s * 1.35
            flat = rot
            if px < MIN_TEXT:
                if kinds[text] not in ("name", "level") and px < 6:
                    skipped += 1
                    continue
                px, flat = MIN_TEXT, rot if abs(math.sin(rot)) > 0.9 else 0.0
            rows_of = [one_line(r) for r in text.split("\n") if r.strip()]
            if len(rows_of) == 1 and len(rows_of[0]) > 34:
                rows_of = _wrap(rows_of[0], 30)
            flat = math.atan2(math.sin(flat), math.cos(flat))
            if math.cos(flat) < -0.02:  # never upside down
                flat, hx, vy = flat + math.pi, 1.0 - hx, 1.0 - vy
            c = (90, 90, 96) if faint else _tint(colours[sheet.layer_name(p[1])], 1.0)
            skipped += not page.label((x, y), "\n".join(rows_of), min(px, 60), c, (hx, vy), flat)

    # margins last, so nothing runs over the ruler
    inner = page.img.crop((MARGIN * SS, MARGIN * SS, (page.w - MARGIN) * SS, (page.plot_h - MARGIN) * SS))
    page.frame()
    step = page.ruler(grid_mm)
    page.img.paste(inner, (MARGIN * SS, MARGIN * SS))
    page.draw.rectangle(
        (MARGIN * SS, MARGIN * SS, (page.w - MARGIN) * SS, (page.plot_h - MARGIN) * SS),
        outline=(170, 176, 186),
        width=SS,
    )
    if not faint:
        font = _font(12 * SS)
        for i, name in enumerate(listed):
            x, y = (
                (MARGIN + (i % page.per_row) * LEGEND_COL) * SS,
                (page.plot_h + (i // page.per_row) * LEGEND_ROW) * SS,
            )
            page.draw.rectangle((x, y + 4 * SS, x + 18 * SS, y + 10 * SS), fill=colours[name])
            page.draw.text((x + 24 * SS, y), name[:30], fill=(40, 40, 46), font=font)
    png, w, h = page.png()
    out: dict[str, Any] = {
        "png": png,
        "px": [w, h],
        "shows_mm": [num(v) for v in page.box],
        "grid_mm": num(step),
        "mm_per_px": round(page.w / w / page.s, 1),
        "layers": dict(counts.most_common()),
    }
    if skipped:
        out["labels_left_out"] = skipped
        out["hint"] = "small or overlapping texts were left out: ask for a smaller box, or query(text=...)"
    if len(tags) > 400:
        out["ids_left_out"] = f"{len(tags)} entities are too many to label: pass a smaller box or layers"
    return out


def _wrap(text: str, width: int) -> list[str]:
    import textwrap

    return textwrap.wrap(text, width)


def save(png: bytes, stem: str, out: str | Path | None = None) -> Path:
    """Writes the PNG to out, or to %TEMP% as plomada_cad_<stem>.png; returns its path."""
    path = Path(out) if out else Path(tempfile.gettempdir()) / f"plomada_cad_{stem}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path
