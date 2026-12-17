"""The model, cut in plan, against a drawing: what differs, where and by how much.

Two kinds of reference. A plan (PlanInput JSON, or a DXF whose records or PLOMADA-* layers hold one) knows walls
and openings, so the differences are named: an opening moved, narrower, with another sill. Any other DXF is
linework: the stretches of the model's cut with no line near them, and the drawn ones with no model near them.
It informs: a difference may be the design.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import math
import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from shapely import STRtree, affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import linemerge, nearest_points, polygonize, substring, unary_union

from . import cadread, planar
from .drafting import face_offsets
from .dxf import DxfPlanError, read_plan
from .models import Opening, Plan, Wall

WALL_WORDS = re.compile(r"mur[oa]|wall|pared|tabique|mamposter|partition|mauer|\bmur\b", re.IGNORECASE)
JOINERY_WORDS = re.compile(
    r"puert|ventan|vidri|crist|marco|hoja|carpint|mampar|cortin|celos|persian|door|window|glas|glaz|frame|leaf|joiner|"
    r"mullion|curtain|shutter|louv|jamb|sash",
    re.IGNORECASE,
)
NOT_LINES = re.compile(r"patt|hatch|iden|text|txt|dim", re.IGNORECASE)
CUT_MM = 1200.0  # over the floor
SEARCH_MM = 1500.0  # along the wall from where an opening should be
MIN_STRETCH_MM = 100.0
JOINT_MM = 600.0  # a shorter line inside the solid is where one wall meets another
JOIN_MM = 130.0  # stretches this close twice are one place (the two faces of a wall)
FRAME_MM = 200.0  # a window drawn as its frame and built as a pane lie this near each other
SMALL_MM = 300.0  # a stray end shorter than this in all is a detail
MIN_AREA_MM2 = 4_000.0
MIN_SIDE_MM = 60.0
ARC_STEP_MM = 40.0
DEFAULTS = {"door": (0.0, 2100.0), "window": (900.0, 1200.0)}  # sill, height when the plan gives none

Segment = tuple[float, float, float, float]
Move = Callable[[Any], Any]


class CompareError(ValueError):
    """The reference cannot be used; the message says why."""


@dataclass
class Reference:
    name: str
    plan: Plan | None = None
    lines: list[Segment] = field(default_factory=list)  # linework, mm
    layers: list[str] = field(default_factory=list)
    joinery: list[Segment] = field(default_factory=list)  # those of lines that are on door and window layers
    others: dict[str, list[Segment]] = field(default_factory=dict)  # the layers not compared
    frame: dict[str, Any] | None = None  # how the coordinates of the drawing read
    notes: list[str] = field(default_factory=list)


# --- reading the reference ----------------------------------------------------------------------


async def load(
    path: str | None,
    plan: dict[str, Any] | None,
    layers: list[str] | None = None,
    units: str = "auto",
    zone: str | None = None,
    area: Any = None,
) -> Reference:
    """The reference as a plan, or as lines in the mm the cad_ tools show: local to the zone."""
    if (path is None) == (plan is None):
        raise CompareError("give path (a .dxf, .dwg or plan .json) or plan, one of the two")
    if (zone or area) and (plan is not None or str(path).lower().endswith(".json")):
        raise CompareError("zone and box are for a drawing; a plan is compared whole")
    if plan is not None:
        return Reference("plan", plan=_plan(plan, "plan"))
    p = Path(path or "")
    if not p.is_file():
        raise CompareError(f"path {str(p)!r} is not a file")
    if p.suffix.lower() == ".json":
        try:
            raw = json.loads(p.read_text(encoding="utf-8-sig"))
        except (ValueError, OSError) as exc:
            raise CompareError(f"{p.name} is not readable JSON: {exc}") from None
        return Reference(p.name, plan=_plan(raw, p.name))
    if layers is None and zone is None and area is None and units != "dm":
        try:
            got = await asyncio.to_thread(read_plan, p, units=units)
            return Reference(p.name, plan=got.plan, notes=[got.units_note] if got.units_note else [])
        except DxfPlanError:
            pass  # an ordinary drawing: its lines are the reference
    try:
        found = await cadread.run("lines", path=str(p), zone=zone, box=area, layers=layers, units=units)
    except cadread.CadReadError as exc:
        raise CompareError(str(exc)) from None
    return _linework(p.name, found, layers)


def _plan(raw: Any, name: str) -> Plan:
    if isinstance(raw, dict) and "walls" not in raw and isinstance(raw.get("plan"), dict):
        raw = raw["plan"]
    if not isinstance(raw, dict) or not raw.get("walls"):
        raise CompareError(f"{name} has no walls: a plan is an object with walls (axis, thickness) and openings")
    try:
        return Plan.model_validate(raw)
    except ValueError as exc:
        raise CompareError(f"{name} is not a plan Plomada reads: {str(exc)[:400]}") from None


def _linework(name: str, found: dict[str, Any], layers: list[str] | None) -> Reference:
    """The lines to compare with, of the layers asked for or of those that hold walls, and the rest to explain what
    the model has and those do not."""
    lines = {n: [tuple(s) for s in v] for n, v in found["layers"].items()}
    others = {n: [tuple(s) for s in v] for n, v in found["others"].items()}
    roles = found["roles"]
    if not lines:
        there = ", ".join(sorted(others)[:30])
        raise CompareError(
            f"no lines on {', '.join(layers)}; the layers with lines are {there}"
            if layers and there
            else f"{name} has no lines there: check the zone and the box with cad_image"
        )
    if layers is None:
        chosen = [n for n in lines if (WALL_WORDS.search(n) or roles.get(n) == "wall") and not NOT_LINES.search(n)]
        if not chosen:
            ranked = sorted(lines.items(), key=lambda kv: -len(kv[1]))[:30]
            raise CompareError(
                f"no layer of {name} is named like walls; pass layers. With lines: "
                + ", ".join(f"{n} ({len(v)})" for n, v in ranked)
            )
        others = {n: v for n, v in lines.items() if n not in chosen}
        lines = {n: lines[n] for n in chosen}
    ref = Reference(name, lines=[s for v in lines.values() for s in v], layers=sorted(lines), frame=found["frame"])
    ref.joinery = [s for n, v in lines.items() if roles.get(n) in ("door", "window") for s in v]
    ref.others = {n: v for n, v in others.items() if not NOT_LINES.search(n)}
    if found["frame"].get("unit_doubt"):
        ref.notes.append(f"unit of the drawing: {found['frame']['unit']}, not sure ({found['frame']['unit_doubt']})")
    if found["layers_off"]:
        off = ", ".join(found["layers_off"])
        ref.notes.append(f"switched off in the drawing, compared because you named them: {off}")
    return ref


# --- the plan as shapes ---------------------------------------------------------------------------


def opening_heights(o: Opening) -> tuple[float, float]:
    """(sill, head) in mm over the floor."""
    sill, height = DEFAULTS[o.opening_kind]
    sill = o.sill if o.sill is not None else sill
    return sill, sill + (o.height if o.height is not None else height)


def centreline(wall: Wall) -> LineString:
    """The middle of the wall's body (its axis may be a face); a closed wall goes back to its first point."""
    pts = planar.flatten(wall.axis, wall.closed, ARC_STEP_MM)
    if wall.closed:
        pts.append(pts[0])
    line = LineString(pts)
    a, b = face_offsets(wall)
    return line if abs(a + b) < 1e-6 else line.offset_curve((a + b) / 2, join_style="mitre")


def band(line: LineString, thickness: float, closed: bool) -> Any:
    if closed and line.is_ring:
        ring = Polygon(line.coords)
        half = thickness / 2
        return ring.buffer(half, join_style="mitre").difference(ring.buffer(-half, join_style="mitre"))
    return line.buffer(thickness / 2, cap_style="flat", join_style="mitre")


def stations(wall: Wall, o: Opening, line: LineString) -> tuple[float, float]:
    """Where the opening lies along the flattened centreline."""
    k = line.length / planar.length(wall.axis, wall.closed)
    return o.offset * k, (o.offset + o.width) * k


def width_at(o: Opening, z: float) -> float:
    """The width of the opening z mm over the floor: less than the whole inside an arch."""
    head = opening_heights(o)[1]
    rise = o.arch_rise if o.head == "arch" else None
    if not rise or z <= head - rise:
        return o.width
    radius = ((o.width / 2) ** 2 + rise**2) / (2 * rise)
    return 2 * math.sqrt(max(radius**2 - (z - (head - radius)) ** 2, 0.0))


def plan_solid(plan: Plan, z: float) -> Any:
    """The walls cut z mm over the floor, with the openings open at that height."""
    out = []
    for w in plan.walls:
        if w.height is not None and z > w.height:
            continue
        line = centreline(w)
        body = band(line, w.thickness, w.closed)
        for o in plan.openings:
            lo, hi = opening_heights(o)
            if o.wall == w.id and lo < z < hi:
                a, b = stations(w, o, line)
                mid, half = (a + b) / 2, width_at(o, z) / 2
                cutter = substring(line, max(mid - half, 0.0), min(mid + half, line.length))
                if cutter.length > 0:
                    body = body.difference(cutter.buffer(w.thickness, cap_style="flat", join_style="mitre"))
        out.append(body)
    return unary_union(out) if out else Polygon()


def columns(plan: Plan) -> Any:
    """Not walls, but no surprise in the cut either."""
    shapes = []
    for c in plan.columns:
        if c.outline:
            shapes.append(Polygon(planar.flatten(c.outline, True)))
        elif c.at is not None and c.diameter:
            shapes.append(Point(c.at[0], c.at[1]).buffer(c.diameter / 2))
    return unary_union(shapes) if shapes else Polygon()


def cut_heights(plan: Plan, cut: float) -> dict[str, float]:
    """opening id -> height over the floor to look at it: the plan's own cut when it goes through it, else its
    middle (to the 50 mm, so openings alike share one)."""
    out = {}
    for o in plan.openings:
        lo, hi = opening_heights(o)
        hi -= o.arch_rise or 0.0
        if lo + 20 < cut < hi - 20:
            out[o.id] = cut
        else:
            mid = (lo + max(hi, lo + 40)) / 2
            out[o.id] = round(mid / 50) * 50.0 if hi - lo > 120 else mid
    return out


# --- the model's cut as shapes ----------------------------------------------------------------------


def piece_shape(segs: list[Segment]) -> tuple[Any, bool]:
    """(filled cut of one piece by the even-odd rule, whether its outline closed)."""
    cells = list(polygonize(unary_union(_lines(segs, 0.02))))
    if not cells:
        return Polygon(), False
    keep = []
    for cell in cells:
        p = cell.representative_point()
        y = p.y + 0.00137
        hits = sum(1 for a, b, c, d in segs if (b > y) != (d > y) and a + (y - b) / (d - b) * (c - a) > p.x)
        if hits % 2:
            keep.append(cell)
    shape = unary_union(keep)
    total = sum(math.hypot(c - a, d - b) for a, b, c, d in segs)
    return shape, shape.length > 0.5 * total


def pick_pieces(pieces: list[dict[str, Any]], named: bool) -> tuple[list[dict[str, Any]], str | None]:
    """The walls of the cut: what the agent named, else what is called like a wall, else everything."""
    if named:
        return pieces, None
    walls = [p for p in pieces if WALL_WORDS.search(p["piece"]) or WALL_WORDS.search(p["tag"])]
    if walls:
        return walls, None
    return pieces, "no piece or tag is named like a wall: everything in the cut was compared; pass what to choose"


def solid_of(pieces: list[dict[str, Any]]) -> tuple[Any, list[str]]:
    """(filled cut of several pieces, the ones whose outline does not close)."""
    shapes, open_ones = [], []
    for p in pieces:
        shape, closed = piece_shape([tuple(s) for s in p["segments"]])
        shapes.append(shape)
        if not closed:
            open_ones.append(p["piece"])
    return (unary_union(shapes) if shapes else Polygon()), open_ones


def outline(shape: Any) -> list[Segment]:
    out: list[Segment] = []
    for poly in parts(shape):
        if poly.geom_type == "Polygon":
            for ring in (poly.exterior, *poly.interiors):
                c = list(ring.coords)
                out += [(*a[:2], *b[:2]) for a, b in itertools.pairwise(c)]
    return out


def parts(g: Any) -> list[Any]:
    return [x for x in getattr(g, "geoms", [g]) if not x.is_empty]


def _lines(segs: Iterable[Segment], shortest: float = 1.0) -> list[LineString]:
    return [LineString([(a, b), (c, d)]) for a, b, c, d in segs if math.hypot(c - a, d - b) > shortest]


# --- landing one on the other ---------------------------------------------------------------------------


def match(model: list[Segment], ref: list[Segment], tol: float) -> float:
    """Share of the model's lines that have a reference line within tol."""
    mine = unary_union(_lines(model))
    if mine.is_empty or not ref:
        return 0.0
    return mine.intersection(unary_union(_lines(ref)).buffer(tol)).length / mine.length


def _levels(segs: list[Segment], axis: int) -> list[tuple[float, float]]:
    """(position, length) of the lines square to an axis, joined by position, longest first."""
    sums: dict[int, float] = defaultdict(float)
    for s in segs:
        if abs(s[axis] - s[axis + 2]) < 1.0:
            sums[round((s[axis] + s[axis + 2]) / 2)] += abs(s[1 - axis] - s[3 - axis])
    return [(float(p), n) for p, n in sorted(sums.items(), key=lambda kv: -kv[1])[:80]]


def _shifts(a: list[tuple[float, float]], b: list[tuple[float, float]]) -> list[float]:
    """Moves of b that bring the most of its levels onto those of a, best first."""
    votes: dict[int, float] = defaultdict(float)
    for pa, la in a:
        for pb, lb in b:
            k = round((pa - pb) / 10)
            for j, part in ((k - 1, 0.5), (k, 1.0), (k + 1, 0.5)):
                votes[j] += part * min(la, lb)
    out: list[float] = []
    for k in sorted(votes, key=lambda k: -votes[k])[:40]:
        near = [(pa - pb, min(la, lb)) for pa, la in a for pb, lb in b if abs(pa - pb - k * 10) <= 12]
        weight = sum(w for _, w in near)
        if weight <= 0:
            continue
        move = sum(d * w for d, w in near) / weight
        if all(abs(move - m) > 25 for m in out):
            out.append(move)
        if len(out) == 3:
            break
    return out or [0.0]


def turned(segs: list[Segment], deg: int) -> list[Segment]:
    c, s = round(math.cos(math.radians(deg))), round(math.sin(math.radians(deg)))
    return [(a * c - b * s, a * s + b * c, x * c - y * s, x * s + y * c) for a, b, x, y in segs]


def moved(segs: list[Segment], dx: float, dy: float) -> list[Segment]:
    return [(a + dx, b + dy, c + dx, d + dy) for a, b, c, d in segs]


def align(model: list[Segment], ref: list[Segment], tol: float) -> dict[str, Any]:
    """{"move": [dx, dy], "turn": deg, "match": share, "match_unmoved": share}: how to land ref on the model.
    Only a clear gain moves it."""
    base = match(model, ref, tol)
    best: dict[str, Any] = {"move": [0.0, 0.0], "turn": 0, "match": base, "match_unmoved": base}
    if base > 0.9:
        return best
    for turn in (0, 90, 180, 270):
        if turn and best["match"] > 0.5:
            break
        r = turned(ref, turn)
        for dx in _shifts(_levels(model, 0), _levels(r, 0)):
            for dy in _shifts(_levels(model, 1), _levels(r, 1)):
                m = match(model, moved(r, dx, dy), tol)
                if m > best["match"] + 1e-6:
                    best.update(move=[round(dx, 1), round(dy, 1)], turn=turn, match=m)
    if best["match"] < base + 0.15:
        best.update(move=[0.0, 0.0], turn=0, match=base)
    return best


def mover(move: list[float], turn: int) -> Move:
    """A shape in the drawing -> the same in the model."""

    def go(g: Any) -> Any:
        if turn:
            g = affinity.rotate(g, turn, origin=(0, 0))
        return affinity.translate(g, *move) if any(move) else g

    return go


# --- the comparison ----------------------------------------------------------------------------------------


@dataclass
class Result:
    differences: list[dict[str, Any]]
    checked: dict[str, Any]
    missing: list[Any]  # shapes to paint: only in the drawing
    extra: list[Any]  # only in the model
    model: Any
    ref: Any
    pale: tuple[list[Any], list[Any]] = field(default_factory=lambda: ([], []))  # the same two, of the details


def _r(v: float) -> float:
    v = round(v, 1)
    return int(v) if v == int(v) else v


def _pt(p: Any) -> list[float]:
    return [_r(p[0]), _r(p[1])]


def gaps_along(line: LineString, solid: Any) -> list[tuple[float, float]]:
    """Stations where the line runs through air."""
    out = []
    for part in parts(line.difference(solid)):
        if part.geom_type != "LineString" or part.length < 1.0:
            continue
        a, b = line.project(Point(part.coords[0])), line.project(Point(part.coords[-1]))
        if b < a:
            a, b = b, a
        if line.is_ring and abs((b - a) - part.length) > 1.0:  # it starts or ends on the seam
            a, b = b, a + line.length
        out.append((a, b))
    out.sort()
    joined: list[tuple[float, float]] = []
    for a, b in out:
        if joined and a - joined[-1][1] < 1.0:
            joined[-1] = (joined[-1][0], max(b, joined[-1][1]))
        else:
            joined.append((a, b))
    if line.is_ring and len(joined) > 1 and joined[0][0] < 1.0 and joined[-1][1] > line.length - 1.0:
        a, _ = joined.pop()
        joined[0] = (a - line.length, joined[0][1])
    return joined


def _on(line: LineString, s: float) -> list[float]:
    p = line.interpolate(s % line.length if line.is_ring else s)
    return _pt((p.x, p.y))


def claim_gaps(
    wanted: dict[str, tuple[float, float, list[tuple[float, float]], float | None]],
) -> dict[str, tuple[float, float]]:
    """opening id -> its gap. wanted: id -> (from, to, gaps of its wall, length of the wall if it is a ring). The
    openings that share the most with a gap choose first, and a gap serves one opening: so a missing door does not
    take its neighbour's. One that lost its place may take a free gap of about its width within SEARCH_MM."""
    bids = []
    for key, (a, b, gaps, ring) in wanted.items():
        for p, q in gaps:
            for k in (0.0,) if ring is None else (-ring, 0.0, ring):
                share = min(b, q + k) - max(a, p + k)
                if share > 0 or (share > -SEARCH_MM and abs((q - p) - (b - a)) <= 0.2 * (b - a)):
                    bids.append((share > 0, share, key, (p, q), (p + k, q + k)))
    out: dict[str, tuple[float, float]] = {}
    taken = set()
    for _, _, key, gap, place in sorted(bids, reverse=True):
        mark = (key.split("|")[0], round(sum(gap) / 20))
        if key not in out and mark not in taken:
            out[key] = place
            taken.add(mark)
    return out


def _stretch(line: LineString, a: float, b: float, thickness: float) -> Any:
    """The wall between two stations, a little wider."""
    if line.is_ring and (a < 0 or b > line.length):
        n = line.length
        cut = [(a + n, n), (0.0, b)] if a < 0 else [(a, n), (0.0, b - n)]
        return unary_union([_stretch(line, p, q, thickness) for p, q in cut])
    part = substring(line, max(a - 5, 0.0), min(b + 5, line.length))
    return part.buffer(thickness, cap_style="flat", join_style="mitre")


def compare_plan(
    plan: Plan, cuts: dict[float, Any], cut: float, move: Move, tol: float
) -> tuple[Result, list[dict[str, Any]]]:
    """cuts: height over the floor -> the model's filled cut there. Also returns the openings found in the model
    ({opening, label, at, z}), for the check of their sills and heads."""
    ref, model = move(plan_solid(plan, cut)), cuts[cut]
    heights = cut_heights(plan, cut)
    diffs: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    explained = []
    walls = {w.id: w for w in plan.walls}
    lines = {w.id: move(centreline(w)) for w in plan.walls}
    wanted = {}
    for o in plan.openings:
        line = lines[o.wall]
        ring = line.length if line.is_ring else None
        wanted[f"{o.wall}|{o.id}"] = (*stations(walls[o.wall], o, line), gaps_along(line, cuts[heights[o.id]]), ring)
    claimed = claim_gaps(wanted)
    for o in plan.openings:
        w, line, z = walls[o.wall], lines[o.wall], heights[o.id]
        a, b = stations(w, o, line)
        gap = claimed.get(f"{o.wall}|{o.id}")
        label = f"{o.opening_kind} {o.id}" + (f" ({o.tag})" if o.tag else "") + f" of wall {w.id}"
        mid = _on(line, (a + b) / 2)
        if gap is None:
            say = f"{label}: the model has no opening there ({_r(o.width)} mm wide in the drawing)"
            diffs.append({"kind": "opening_missing", "say": say, "at": mid, "size_mm": _r(o.width)})
            explained.append(_stretch(line, a, b, w.thickness))
            continue
        here = _on(line, (gap[0] + gap[1]) / 2)
        shift, drawn, real = abs(gap[0] + gap[1] - a - b) / 2, width_at(o, z), gap[1] - gap[0]
        found.append({"opening": o, "label": label, "at": here, "z": z, "wall": w.id})
        what = []
        if shift > tol:
            way = [f"{_r(q - p):+g} in {axis}" for p, q, axis in zip(mid, here, "xy", strict=True) if abs(q - p) > 1]
            what.append(f"moved {_r(shift)} mm ({', '.join(way)})")
        if abs(real - drawn) > tol:
            what.append(f"{_r(real)} mm wide in the model, {_r(drawn)} in the drawing")
        if not what:
            continue
        diffs.append(
            {
                "kind": "opening_moved" if shift > tol else "opening_width",
                "say": f"{label}: {'; '.join(what)}",
                "at": here,
                "model": [_on(line, gap[0]), _on(line, gap[1])],
                "drawing": [_on(line, a), _on(line, b)],
                "size_mm": _r(max(shift, abs(real - drawn))),
            }
        )
        explained.append(_stretch(line, min(a, gap[0]), max(b, gap[1]), w.thickness))
    known = unary_union(explained) if explained else Polygon()
    missing = _areas(ref, model, known, tol)
    extra = _areas(model, unary_union([ref, move(columns(plan))]), known, tol)
    for kind, text, shapes in (
        ("wall_missing", "solid in the drawing, air in the model", missing),
        ("wall_extra", "solid in the model, air in the drawing", extra),
    ):
        for shape in shapes:
            c = shape.representative_point()
            near = min(walls, key=lambda i: lines[i].distance(c))
            away = lines[near].distance(c)
            where = f"on wall {near}" if away <= walls[near].thickness else f"{_r(away)} mm from wall {near}"
            x0, y0, x1, y1 = shape.bounds
            diffs.append(
                {
                    "kind": kind,
                    "say": f"{text}: {_r(x1 - x0)} x {_r(y1 - y0)} mm, {where}",
                    "at": _pt((c.x, c.y)),
                    "box": [*_pt((x0, y0)), *_pt((x1, y1))],
                    "size_mm": _r(max(x1 - x0, y1 - y0)),
                }
            )
    missing += parts(ref.intersection(known).difference(model))
    extra += parts(model.intersection(known).difference(ref))
    return Result(diffs, {"walls": len(walls), "openings": len(plan.openings)}, missing, extra, model, ref), found


def _areas(a: Any, b: Any, known: Any, tol: float) -> list[Any]:
    """What of a is farther than tol from b, the slivers and what is already explained left out."""
    rest = a.difference(b.buffer(tol, join_style="mitre"))
    if not known.is_empty:
        rest = rest.difference(known)
    out = []
    for p in parts(rest):
        x0, y0, x1, y1 = p.bounds
        if p.geom_type == "Polygon" and p.area > MIN_AREA_MM2 and max(x1 - x0, y1 - y0) > MIN_SIDE_MM:
            out.append(p)
    return out


def sill_rows(found: list[dict[str, Any]], measures: list[dict[str, Any]], elevation: float, tol: float) -> list[Any]:
    """Differences in sill and head, from the free height measured inside each opening found."""
    out = []
    for f, m in zip(found, measures, strict=True):
        lo, hi = opening_heights(f["opening"])
        what, size = [], 0.0
        for name, drawn, end in (("sill", lo, m["z"]["from"]), ("head", hi, m["z"]["to"])):
            if not isinstance(end, list):
                if name == "head" or lo > tol:
                    what.append(f"no {name} in the model ({_r(drawn)} over the floor in the drawing)")
                continue
            real = end[0] - elevation
            # a door's wall may stop at the floor, under it or over it: only a sill that is drawn counts
            if abs(real - drawn) > tol and (name == "head" or lo > tol or real > tol):
                what.append(f"{name} at {_r(real)} over the floor in the model, {_r(drawn)} in the drawing")
                size = max(size, abs(real - drawn))
        if what:
            say = f"{f['label']}: {'; '.join(what)}"
            out.append({"kind": "opening_height", "say": say, "at": f["at"], "size_mm": _r(size)})
    return out


def is_joinery(piece: dict[str, Any]) -> bool:
    """Whether a piece of the cut is a door, a window, a frame or glass, by its names and tag."""
    return bool(JOINERY_WORDS.search(piece["piece"]) or JOINERY_WORDS.search(piece["tag"]))


def holder(piece: dict[str, Any]) -> str:
    """The piece by its last name: the parts without one go by what holds them."""
    return piece["piece"].split("/(unnamed group)")[0]


def compare_lines(
    model: Any,
    pieces: list[dict[str, Any]],
    ref: list[Segment],
    tol: float,
    joinery: list[Segment] | None = None,
    others: dict[str, list[Segment]] | None = None,
) -> Result:
    """Stretches of one side with nothing of the other within tol, the ones that touch joined into one place, and
    each place sorted: what changes the building (a wall or a window that is missing, extra or elsewhere) apart from
    what is only drawn another way. joinery: the lines of ref on door and window layers; others: {layer: lines} of
    the drawing that are not compared."""
    soft = [tuple(s) for p in pieces if is_joinery(p) for s in p["segments"]]
    hard = [tuple(s) for p in pieces if not is_joinery(p) for s in p["segments"]]
    mine = unary_union(_lines(soft + hard))
    drawn_all = _lines(ref)
    close = unary_union(drawn_all) if drawn_all else LineString()
    glazing = {tuple(s) for s in joinery or []}
    drawn_soft = [s for s in ref if tuple(s) in glazing]
    drawn_hard = [s for s in ref if tuple(s) not in glazing]
    rest = Others(others or {}, box(*mine.bounds).buffer(tol))
    owners = [(holder(p), unary_union(_lines([tuple(s) for s in p["segments"]]))) for p in pieces]
    diffs: list[dict[str, Any]] = []
    paint: dict[bool, tuple[list[Any], list[Any]]] = {True: ([], []), False: ([], [])}
    joints = 0
    grown = model.buffer(tol)
    for kind, built_lines, drawn_lines in (("wall", hard, drawn_hard), ("joinery", soft, drawn_soft)):
        built_alone = _unmatched(unary_union(_lines(built_lines)), close, tol)
        drawn_alone = _unmatched(unary_union(_lines(drawn_lines)), mine, tol)
        # [reason or None, [stretches of the model, stretches of the drawing]]
        lots: list[tuple[str | None, list[list[LineString]]]] = []
        built_alone, elsewhere = _on_other_layers(built_alone, rest, tol)
        lots += [(f"the drawing has it on layer {name}, which was not compared", [v, []]) for name, v in elsewhere]
        if kind == "joinery":
            built_alone, b = _split(built_alone, close)
            drawn_alone, d = _split(drawn_alone, mine)
            lots.append(("a frame, a leaf or a pane built another way than it is drawn", [b, d]))
        lots.append((None, [built_alone, drawn_alone]))
        for why, alone in lots:
            for place in parts(unary_union([s.buffer(JOIN_MM) for side in alone for s in side])):
                here = [[s for s in side if place.intersects(s)] for side in alone]
                built, drawn = (sum(s.length for s in side) for side in here)
                if kind == "wall" and not built and drawn < JOINT_MM and all(grown.contains(s) for s in here[1]):
                    joints += 1
                    continue
                x0, y0, x1, y1 = unary_union([s for side in here for s in side]).bounds
                small = max(x1 - x0, y1 - y0) < SMALL_MM and (kind == "joinery" or built + drawn < SMALL_MM)
                main = why is None and not small
                for side, lot in zip(here, reversed(paint[main]), strict=True):
                    lot += [s.buffer(30, cap_style="flat") for s in side]
                say = _say(model, here, (x0, y0, x1, y1), tol)
                if kind == "joinery" and main:
                    say = f"window or door: {say}"
                row = {
                    "kind": kind if main else "detail",
                    "say": f"{say}: {_r(x1 - x0)} x {_r(y1 - y0)} mm",
                    "at": _pt(_spot([s for side in here for s in side], (x0 + x1) / 2, (y0 + y1) / 2)),
                    "box": [*_pt((x0, y0)), *_pt((x1, y1))],
                    "only_in_model_mm": round(built),
                    "only_in_drawing_mm": round(drawn),
                    "size_mm": _r(max(x1 - x0, y1 - y0)),
                }
                if built:
                    touched = unary_union(here[0]).buffer(1.0)
                    row["pieces"] = list(dict.fromkeys(n for n, g in owners if g.intersects(touched)))[:3]
                if not main:
                    row["why"] = why or "small"
                diffs.append(row)
    checked = {"model_lines_m": round(mine.length / 1000), "drawing_lines_m": round(close.length / 1000)}
    if joints:
        checked["wall_joints_ignored"] = joints
    return Result(diffs, checked, *paint[True], model, close, paint[False])


def _say(model: Any, here: list[list[LineString]], bounds: tuple[float, ...], tol: float) -> str:
    built, drawn = (sum(s.length for s in side) for side in here)
    x0, y0, x1, y1 = bounds
    area = box(x0 - 1, y0 - 1, x1 + 1, y1 + 1)
    full = model.intersection(area).area / area.area if min(x1 - x0, y1 - y0) > 20 else -1.0
    if built > drawn and full > 0.8:
        return "solid in the model, open in the drawing (an opening above or below this cut?)"
    if drawn > built and 0 <= full < 0.2:
        return "open in the model, solid in the drawing"
    if not drawn:
        return "edges in the model that are not in the drawing"
    if not built:
        return "lines in the drawing that are not in the model"
    return "the edges do not coincide" + _apart(here, tol)


def _spot(stretches: list[LineString], x: float, y: float) -> tuple[float, float]:
    """The middle of a place; of one that goes round a room, the point of it nearest to there."""
    lines, middle = unary_union(stretches), Point(x, y)
    if lines.distance(middle) < SMALL_MM:
        return x, y
    p = nearest_points(lines, middle)[0]
    return p.x, p.y


def _split(stretches: list[LineString], other: Any) -> tuple[list[LineString], list[LineString]]:
    """(far from every line of the other side, near one): a pane stands in the frame that is drawn, or does not."""
    if not stretches or other.is_empty:
        return stretches, []
    lines, reach = unary_union(stretches), other.buffer(FRAME_MM)
    out = []
    for g in (lines.difference(reach), lines.intersection(reach)):
        joined = parts(linemerge(g) if g.geom_type == "MultiLineString" else g)
        out.append([s for s in joined if s.geom_type == "LineString" and s.length >= 1.0])
    return [s for s in out[0] if s.length >= MIN_STRETCH_MM], out[1]


def inside(pieces: list[dict[str, Any]], area: Any) -> list[dict[str, Any]]:
    """The pieces of a cut, only what lies in an area."""
    out = []
    for p in pieces:
        segs = []
        for s in _lines([tuple(s) for s in p["segments"]], 0.0):
            c = s.intersection(area)
            if c.geom_type == "LineString" and not c.is_empty:
                segs.append((*c.coords[0], *c.coords[-1]))
        if segs:
            out.append({**p, "segments": segs})
    return out


class Others:
    """The lines of the layers not compared, found by place: a sheet has tens of thousands, a question needs a few."""

    def __init__(self, layers: dict[str, list[Segment]], reach: Any) -> None:
        self.lines: list[LineString] = []
        self.names: list[str] = []
        for name, segs in layers.items():
            near = [s for s in _lines(segs) if reach.intersects(s)]
            self.lines += near
            self.names += [name] * len(near)
        self.tree = STRtree(self.lines)

    def covering(self, s: LineString, tol: float) -> str | None:
        """The layer that has most of a stretch drawn within tol."""
        found: dict[str, list[LineString]] = defaultdict(list)
        for i in self.tree.query(s.buffer(tol), predicate="intersects"):
            found[self.names[i]].append(self.lines[i])
        shares = [(s.intersection(unary_union(v).buffer(tol)).length, n) for n, v in found.items()]
        most, name = max(shares, default=(0.0, ""))
        return name if most >= 0.7 * s.length else None


def _on_other_layers(
    stretches: list[LineString], others: Others, tol: float
) -> tuple[list[LineString], list[tuple[str, list[LineString]]]]:
    """(what no other layer explains, [(layer, stretches mostly drawn on it)])."""
    left: list[LineString] = []
    found: dict[str, list[LineString]] = defaultdict(list)
    for s in stretches:
        name = others.covering(s, tol)
        (left if name is None else found[name]).append(s)
    return left, list(found.items())


def _unmatched(a: Any, b: Any, tol: float) -> list[LineString]:
    if a.is_empty:
        return []
    rest = a if b.is_empty else a.difference(b.buffer(tol))
    joined = parts(linemerge(rest) if rest.geom_type == "MultiLineString" else rest)
    return [s for s in joined if s.geom_type == "LineString" and s.length >= MIN_STRETCH_MM]


def _apart(sides: list[list[LineString]], tol: float) -> str:
    """How far the longest stretch of the model is from the nearest parallel one of the drawing."""
    line = max(sides[0], key=lambda s: s.length)
    (ax, ay), (bx, by) = line.coords[0], line.coords[-1]
    n = math.hypot(bx - ax, by - ay)
    best = math.inf
    for other in sides[1]:
        (cx, cy), (dx, dy) = other.coords[0], other.coords[-1]
        m = math.hypot(dx - cx, dy - cy)
        if n and m and abs((bx - ax) * (dy - cy) - (by - ay) * (dx - cx)) / (n * m) < 0.05:
            best = min(best, line.distance(other))
    return f", {_r(best)} mm apart" if tol < best < 5000 else ""
