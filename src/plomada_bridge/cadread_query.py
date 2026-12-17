"""0.8: the entities of a drawing by zone, box, layer, type, block or text, with their geometry in mm, grouped so
that what repeats (layer, type, block) is written once, and paged."""

from __future__ import annotations

import itertools
import math
import unicodedata
from collections import defaultdict
from typing import Any

from . import cadread_index as ix
from .cadread_image import matches
from .cadread_index import CadReadError
from .cadread_sheet import View, num, one_line, pt

LIMIT_MAX = 500
POINTS_MAX = 40  # a longer polyline is thinned in the answer, and says so
POINTS_DETAIL = 2000  # the same with detail
FILL_POINTS = 8  # the outline of a fill with more than this is left to detail
BLOCKS_HOW = (
    "a block stands with its base at `at`: mirrored=true flips its y axis first, then it turns rotation_deg "
    "counter-clockwise"
)


def plain(text: str) -> str:
    """Lower case, no accents, single spaces: how texts are compared."""
    flat = unicodedata.normalize("NFKD", one_line(text))
    return "".join(c for c in flat if not unicodedata.combining(c)).lower()


def path_length(pts: list[tuple[float, float]]) -> float:
    return sum(math.dist(a, b) for a, b in itertools.pairwise(pts))


def ring_area(pts: list[tuple[float, float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in itertools.pairwise([*pts, pts[0]]))) / 2.0


def _points(pts: list[tuple[float, float]], most: int = POINTS_MAX) -> dict[str, Any]:
    if len(pts) <= most:
        return {"pts": [pt(p) for p in pts]}
    from shapely.geometry import LineString

    tol = 1.0
    thin = pts
    while len(thin) > most and tol < 5000:
        thin = list(LineString(pts).simplify(tol).coords)
        tol *= 2
    return {"pts": [pt(p) for p in thin], "thinned": f"{len(pts)} points, within {num(tol / 2)} mm"}


def prim_row(p: tuple, detail: bool = False) -> dict[str, Any]:
    """The geometry of one primitive (local mm). A fill says where it is and how large; its outline, with detail."""
    most = POINTS_DETAIL if detail else POINTS_MAX
    if p[0] == "a":
        cx, cy, r, _, sweep = p[2]
        if sweep > 2 * math.pi - 1e-6:
            return {"centre": pt((cx, cy)), "r": num(r)}
        ends = ix.arc_points(p[2], step=10.0)
        return {
            "centre": pt((cx, cy)),
            "r": num(r),
            "from": pt(ends[0]),
            "to": pt(ends[-1]),
            "sweep_deg": num(math.degrees(sweep)),
            "len": num(r * sweep),
        }
    if p[0] == "l":
        return {**_points(p[2], most), "len": num(path_length(p[2]))}
    if p[0] == "h":
        rings = sorted(p[2], key=ring_area, reverse=True)
        out = {"rings": len(rings), "area_m2": round(ring_area(rings[0]) / 1e6, 2)}
        if detail:
            return out | {"outlines": [_points(ring, most) for ring in rings]}
        if len(rings[0]) <= FILL_POINTS:
            return out | _points(rings[0])
        return out | {"box": [num(v) for v in ix.box_of(rings[0])], "outline_points": sum(len(ring) for ring in rings)}
    x, y, h, rot, text, *_ = p[2]
    out = {"text": text, "at": pt((x, y)), "h": num(h)}
    if abs(math.sin(rot)) > 0.01 or math.cos(rot) < 0:
        out["rot"] = num(math.degrees(rot))
    return out


def entity_row(view: View, n: int, detail: bool = False) -> dict[str, Any]:
    """One entity as a compact record; its layer, type and block are told by its group."""
    e = view.sheet.ents[n]
    b = view.local_box(e["box"])
    row: dict[str, Any] = {"id": e["id"]}
    if "block" in e:
        m = e["m"][0]
        row["at"] = pt(view.local(e["at"]))
        rot = math.degrees(math.atan2(m[1], m[0]))
        row["rotation_deg"] = num(round(rot, 1) % 360.0)
        row["mirrored"] = m[0] * m[3] - m[1] * m[2] < 0
        scale = [round(math.hypot(m[0], m[1]), 3), round(math.hypot(m[2], m[3]), 3)]
        if max(abs(s - 1.0) for s in scale) > 0.002:
            row["scale"] = scale[0] if abs(scale[0] - scale[1]) < 0.002 else scale
        if len(e["m"]) > 1:
            row["copies"] = len(e["m"])
        row["box"] = [num(v) for v in b]
        if e.get("tags"):
            row["tags"] = {k: one_line(v) for k, v in e["tags"].items()}
        return row
    prims = view.prims(n)
    if "DIMENSION" in e["t"]:
        row |= dimension_row(view, e)
        return row
    if len(prims) == 1:
        p = prims[0]
        row |= prim_row(p, detail)
        if p[0] == "l" and e.get("closed"):
            row["closed"] = True
            row["area_m2"] = round(ring_area(p[2]) / 1e6, 2)
            if len(row["pts"]) > 1 and row["pts"][0] == row["pts"][-1]:
                row["pts"].pop()
        if e.get("bulged"):
            row["has_arcs"] = True
        if "pattern" in e:
            row["pattern"] = e["pattern"]
        return row
    row["box"] = [num(v) for v in b]
    row["pieces"] = len(prims)
    return row


def dimension_row(view: View, e: dict[str, Any]) -> dict[str, Any]:
    """What a dimension says and what it measures."""
    out: dict[str, Any] = {}
    shown = next((p[2][4] for p in e["prims"] if p[0] == "t"), None)
    if shown or e.get("override"):
        out["written"] = one_line(shown or e["override"])
    if e.get("measured") is not None and e.get("dimtype") not in (2, 5):
        out["measures"] = num(e["measured"] * view.k)
    if len(e.get("ends", [])) == 2:
        out["between"] = [pt(view.local(p)) for p in e["ends"]]
    return out


def select(
    view: View,
    layers: list[str] | None = None,
    types: list[str] | None = None,
    blocks: list[str] | None = None,
    text: str | None = None,
    ids: list[str] | None = None,
    hidden: bool = False,
) -> list[int]:
    """The entities of the view that pass every filter given."""
    s = view.sheet
    want_types = {t.upper() for t in types or []}
    if "TEXT" in want_types:
        want_types.add("MTEXT")
    if "POLYLINE" in want_types:
        want_types.add("LWPOLYLINE")
    want_ids = {i.upper().split("/")[0] for i in ids or []}
    needle = plain(text) if text else None
    out = []
    for n in view.members(hidden):
        e = s.ents[n]
        if layers and not matches(s.layer_name(e["l"]), layers):
            continue
        if want_types and e["t"] not in want_types:
            continue
        if blocks and not ("block" in e and matches(e["block"], blocks)):
            continue
        if want_ids and e["id"].upper() not in want_ids:
            continue
        if needle is not None and not any(
            needle in plain(t["text"]) or matches(plain(t["text"]), [needle]) for t in s.texts([n])
        ):
            continue
        out.append(n)
    if want_ids:
        missing = want_ids - {s.ents[n]["id"].upper() for n in out}
        if missing:
            raise CadReadError(f"no entity {', '.join(sorted(missing)[:8])} in this view with those filters")
    return out


def run_query(
    view: View,
    layers: list[str] | None = None,
    types: list[str] | None = None,
    blocks: list[str] | None = None,
    text: str | None = None,
    ids: list[str] | None = None,
    inside: bool = False,
    hidden: bool = False,
    limit: int = 80,
    offset: int = 0,
    detail: bool = False,
) -> dict[str, Any]:
    """See cadread.query."""
    s = view.sheet
    if not 1 <= limit <= LIMIT_MAX:
        raise CadReadError(f"limit {limit} must be 1 to {LIMIT_MAX}")
    if offset < 0:
        raise CadReadError("offset must be 0 or more")
    found = select(view, layers, types, blocks, text, ids, hidden)
    counts: dict[tuple, int] = defaultdict(int)
    rows: list[tuple[tuple, float, float, Any]] = []
    for n in found:
        e = s.ents[n]
        x0, y0, x1, y1 = e["box"]
        key = (s.layer_name(e["l"]), e["t"], e.get("block", ""))
        size = math.hypot(x1 - x0, y1 - y0)
        if inside and ("block" in e or len(s.prims(e)) > 1):
            for i, p in enumerate(view.prims(n)):
                if view.box and not any(ix_clip(a, b, view.box) for a, b in itertools.pairwise(ix.prim_points(p))):
                    continue
                k = (s.layer_name(p[1]), {"l": "line", "a": "arc", "h": "fill", "t": "text"}[p[0]], e.get("block", ""))
                counts[k] += 1
                b = ix.box_of(ix.prim_points(p))
                rows.append((k, -math.hypot(b[2] - b[0], b[3] - b[1]), n + i / 1e6, (n, i, p)))
            continue
        counts[key] += 1
        # texts read top to bottom; the rest, longest first
        rows.append((key, -y1 if e["t"] in ("TEXT", "MTEXT") else -size, n, n))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    page = rows[offset : offset + limit]
    groups: list[dict[str, Any]] = []
    for key, same in itertools.groupby(page, key=lambda r: r[0]):
        group: dict[str, Any] = {"layer": key[0], "type": key[1]}
        if key[2]:
            group["block"] = key[2]
        group["count"] = counts[key]
        items = []
        for _, _, _, what in same:
            if isinstance(what, tuple):
                n, i, p = what
                items.append({"id": f"{s.ents[n]['id']}/{i}", **prim_row(p, detail)})
            else:
                items.append(entity_row(view, what, detail))
        group["items"] = items
        groups.append(group)
    out: dict[str, Any] = {"frame": view.frame(), "total": len(rows), "groups": groups}
    if any("rotation_deg" in row for g in groups for row in g["items"]):
        out["blocks"] = BLOCKS_HOW
    if any("outline_points" in row for g in groups for row in g["items"]):
        out["fills"] = "shown by their box and area; detail=true gives their outlines"
    if offset + limit < len(rows):
        out["next_offset"] = offset + limit
        shown = {(g["layer"], g["type"], g.get("block", "")) for g in groups}
        rest = {" | ".join(x for x in k if x): c for k, c in counts.items() if k not in shown}
        if rest:
            out["also_found"] = dict(sorted(rest.items(), key=lambda kv: -kv[1])[:20])
    if not rows:
        out["hint"] = "nothing passed the filters: overview lists the zones, layers and blocks there are"
    return out


def ix_clip(a: tuple, b: tuple, box: ix.Box) -> bool:
    from .cadread_sheet import clip

    return clip(a, b, box) is not None
