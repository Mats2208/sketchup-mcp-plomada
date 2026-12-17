"""The overlay of compare: the model's cut, the drawing on it and the differences numbered like the answer."""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw

from .compare import Result, parts
from .contact import font, with_rulers

GREY, BLUE, RED = (205, 205, 200), (30, 110, 220), (220, 50, 40)
PALE_BLUE, PALE_RED = (165, 200, 240), (245, 180, 170)  # the same, of a detail
AIR_MM = 800.0
SMOOTH = 2  # drawn this many times larger, then reduced


def picture(res: Result, long_side: int = 1450) -> Image.Image:
    """Grey: the model's cut. Blue line: the drawing. Solid blue: only drawn; solid red: only in the model."""
    shapes = [g.bounds for g in (res.model, res.ref) if not g.is_empty]
    x0, y0 = min(b[0] for b in shapes) - AIR_MM, min(b[1] for b in shapes) - AIR_MM
    x1, y1 = max(b[2] for b in shapes) + AIR_MM, max(b[3] for b in shapes) + AIR_MM
    k = long_side / max(x1 - x0, y1 - y0)
    w, h = round((x1 - x0) * k), round((y1 - y0) * k)
    img = Image.new("RGB", (w * SMOOTH, h * SMOOTH), (255, 255, 255))
    d = ImageDraw.Draw(img)

    def px(coords: Any) -> list[tuple[float, float]]:
        return [((p[0] - x0) * k * SMOOTH, (y1 - p[1]) * k * SMOOTH) for p in coords]

    def fill(shape: Any, colour: tuple[int, int, int]) -> None:
        mask = Image.new("1", img.size)
        m = ImageDraw.Draw(mask)
        for p in parts(shape):
            if p.geom_type == "Polygon":
                m.polygon(px(p.exterior.coords), fill=1)
                for ring in p.interiors:
                    m.polygon(px(ring.coords), fill=0)
        img.paste(colour, mask=mask)

    fill(res.model, GREY)
    for shapes_of, colour in zip(res.pale, (PALE_BLUE, PALE_RED), strict=True):
        for g in shapes_of:
            fill(g, colour)
    for g in res.extra:
        fill(g, RED)
    for g in res.missing:
        fill(g, BLUE)
    for p in parts(res.ref):
        for ring in (p.exterior, *p.interiors) if p.geom_type == "Polygon" else (p,):
            d.line(px(ring.coords), fill=BLUE, width=SMOOTH)
    for row in res.differences:
        if "n" not in row:
            continue
        small = row["kind"] == "detail"
        r = (8 if small else 12) * SMOOTH
        number = font((10 if small else 15) * SMOOTH)
        spot = px([row["at"]])[0]
        x = min(max(spot[0] + 26 * SMOOTH, r), w * SMOOTH - r)
        y = min(max(spot[1] - 26 * SMOOTH, r), h * SMOOTH - r)
        d.line([spot, (x, y)], fill=(0, 0, 0), width=SMOOTH)
        badge = (232, 232, 228) if small else (255, 235, 120)
        d.ellipse([x - r, y - r, x + r, y + r], fill=badge, outline=(0, 0, 0), width=SMOOTH)
        d.text((x, y), str(row["n"]), fill=(0, 0, 0), font=number, anchor="mm")
    small = img.resize((w, h), Image.Resampling.LANCZOS)
    body = with_rulers(small, {"u": ["x", x0, x1], "v": ["y", y0, y1]})
    out = Image.new("RGB", (body.width, body.height + 24), (255, 255, 255))
    out.paste(body, (0, 24))
    t = ImageDraw.Draw(out)
    f = font(13)
    x = 8.0
    legend = (
        (GREY, "model"),
        (BLUE, "drawing; solid: only drawn"),
        (RED, "only in the model"),
        (PALE_RED, "pale, grey number: a detail"),
    )
    for colour, text in legend:
        t.rectangle([x, 6, x + 14, 18], fill=colour, outline=(90, 90, 90))
        t.text((x + 20, 4), text, fill=(30, 30, 30), font=f)
        x += 44 + t.textlength(text, font=f)
    return out
