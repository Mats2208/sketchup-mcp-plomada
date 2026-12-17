"""0.8: what the linework suggests, as hypotheses to check and not as orders: the walls, doors, windows and rooms
infer.py deduces, each with its evidence and how sure it is, what it could not explain, and what it does not look
at: stairs, curves, slanted walls and crossed-out voids."""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from . import cadread_index as ix
from .cadread_image import matches
from .cadread_measure import closed_leaves
from .cadread_query import path_length
from .cadread_sheet import View, layer_role, num, one_line, pt
from .infer import InferError, InferOptions, _Drawing, _Inferrer, _Reader

TREAD_MM = (220.0, 400.0)
TREAD_LONG_MM = (550.0, 6000.0)
CURVE_MIN_R = 1200.0
NATURE = re.compile(r"VEGET|PLANT|ARBOL|TREE|PAISAJ|PALM|MONO|PERSON|PEOPLE|PEPL|MACETA|BUSH|FLOR|POT\b", re.I)
LOOSE_THINGS = re.compile(r"MOBIL|MUEBLE|FURN|EQUIP|COTA|\bDIM|TEXT", re.I)
PAIR = re.compile(r"\[(-?\d+(?:\.\d+)?), (-?\d+(?:\.\d+)?)\]")


class _ZoneInferrer(_Inferrer):
    """infer's reader over the entities of one zone. infer's own region measures every entity of the file with
    ezdxf first, which takes half a minute on a whole sheet; the index already knows who is in the zone."""

    def __init__(self, path: Path, opts: InferOptions, handles: set[str]) -> None:
        super().__init__(path, opts)
        self.handles = handles

    def load(self) -> _Drawing:
        from .dxf import DxfPlanError, load_drawing

        try:
            self.doc = load_drawing(self.path)
        except DxfPlanError as exc:
            raise InferError(str(exc)) from None
        reader = _Reader()
        reader.kept = [e for e in self.doc.modelspace() if e.dxf.handle in self.handles]
        for e in reader.kept:
            reader.entity(e, None, None, None, 0)
        self.entities = reader.kept
        return reader.out


def infer_zone(view: View, options: InferOptions) -> dict[str, Any]:
    """infer_plan on the entities of a view, in drawing mm: {"plan", "report"}."""
    s = view.sheet
    handles = {s.ents[n]["id"] for n in view.members()}
    return _ZoneInferrer(s.path, options, handles).run().wire()


# --- what infer does not look at -------------------------------------------------------------


def _segments(view: View) -> list[tuple[int, int, tuple, tuple]]:
    """(entity, layer, a, b) of the straight pieces that may build something: no plants, people or texts."""
    s = view.sheet
    out = []
    for n in view.members():
        e = s.ents[n]
        if NATURE.search(e.get("block", "")) or NATURE.search(s.layer_name(e["l"])) or "DIMENSION" in e["t"]:
            continue
        for p in view.prims(n):
            if p[0] == "l":
                out += [(n, p[1], a, b) for a, b in itertools.pairwise(p[2]) if math.dist(a, b) > 1.0]
    return out


def flights(view: View, segs: list[tuple]) -> list[dict[str, Any]]:
    """Straight flights: four or more parallel lines of one length, side by side at one tread-like step."""
    rows: dict[tuple, list[tuple[float, tuple]]] = defaultdict(list)
    for n, li, a, b in segs:
        long = math.dist(a, b)
        if not TREAD_LONG_MM[0] <= long <= TREAD_LONG_MM[1]:
            continue
        phi = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
        if phi > math.pi - 0.01:
            phi -= math.pi
        u = (math.cos(phi), math.sin(phi))
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        along, off = mid[0] * u[0] + mid[1] * u[1], -mid[0] * u[1] + mid[1] * u[0]
        # neighbours in direction, length and position fall in one bucket or the next
        for da in (0, 1):
            rows[(round(math.degrees(phi)), li, (round(along / 200.0) + da) // 2, da)].append(
                (off, (n, a, b, long, phi))
            )
    found = []
    for (deg, li, _, _), items in rows.items():
        items.sort(key=lambda r: r[0])
        lines: list[tuple[float, tuple]] = []
        for off, what in items:
            if not lines or off - lines[-1][0] > 15.0:
                lines.append((off, what))
        start = 0
        for i in range(1, len(lines) + 1):
            first = lines[start + 1][0] - lines[start][0] if start + 1 < len(lines) else 0.0
            same = (
                i < len(lines)
                and abs((lines[i][0] - lines[i - 1][0]) - first) <= 0.05 * first
                and abs(lines[i][1][3] - lines[start][1][3]) <= 0.2 * lines[start][1][3]
            )
            if same and i < len(lines):
                continue
            run = lines[start:i]
            if len(run) >= 4 and TREAD_MM[0] <= first <= TREAD_MM[1]:
                box = ix.box_of(p for _, w in run for p in w[1:3])
                found.append((len(run), first, run[0][1][3], box, (deg + 90) % 180, li, run[0][1][0]))
            start = max(i - 1, start + 1) if i < len(lines) else i
    found.sort(key=lambda f: (-f[0], f[3]))
    kept: list[tuple] = []
    for f in found:
        if any(_overlap(f[3], k[3]) > 0.5 for k in kept):
            continue
        kept.append(f)
    s = view.sheet
    return [
        {
            "what": "flight of steps",
            "lines": lines,
            "step_mm": num(step),
            "width_mm": num(width),
            "box": [num(v) for v in box],
            "runs_at_deg": deg,
            "layer": s.layer_name(li),
            "id": s.ents[n]["id"],
            **({"block": s.ents[n]["block"]} if "block" in s.ents[n] else {}),
        }
        for lines, step, width, box, deg, li, n in kept
    ]


def _overlap(a: ix.Box, b: ix.Box) -> float:
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return max(w, 0.0) * max(h, 0.0) / small if small > 0 else 0.0


def winders(view: View, segs: list[tuple], arcs: list[tuple]) -> list[dict[str, Any]]:
    """Curved stairs: five or more lines that point to the centre of an arc at even angles."""
    s = view.sheet
    centres: list[tuple[float, float]] = []
    for _, _, (cx, cy, r, _, _) in arcs:
        if 200.0 <= r <= 8000.0 and all(math.dist((cx, cy), c) > 30.0 for c in centres):
            centres.append((cx, cy))
    out = []
    treads = [g for g in segs if 500.0 <= math.dist(g[2], g[3]) <= 4000.0]
    for c in centres[:200]:
        spokes = []
        for n, li, a, b in treads:
            da, db = math.dist(a, c), math.dist(b, c)
            if max(da, db) > 9000.0 or min(da, db) < 50.0:
                continue
            long = math.dist(a, b)
            off = abs((b[0] - a[0]) * (a[1] - c[1]) - (b[1] - a[1]) * (a[0] - c[0])) / long
            if off > 20.0:
                continue
            far = a if da > db else b
            spokes.append((math.degrees(math.atan2(far[1] - c[1], far[0] - c[0])), min(da, db), max(da, db), n, li))
        spokes.sort()
        kept = [sp for i, sp in enumerate(spokes) if i == 0 or sp[0] - spokes[i - 1][0] > 0.5]
        if len(kept) < 6:
            continue
        steps = [b[0] - a[0] for a, b in itertools.pairwise(kept)]
        usual = sorted(steps)[len(steps) // 2]
        even = sum(abs(d - usual) <= 0.08 * usual for d in steps)
        if usual < 3.0 or usual > 45.0 or even < 5 or even < 0.6 * len(steps):
            continue
        n, li = kept[0][3], kept[0][4]
        out.append(
            {
                "what": "curved steps",
                "lines": len(kept),
                "step_deg": num(usual),
                "centre": pt(c),
                "r_inner": num(min(k[1] for k in kept)),
                "r_outer": num(max(k[2] for k in kept)),
                "layer": s.layer_name(li),
                "id": s.ents[n]["id"],
            }
        )
    return out


def curves(view: View, arcs: list[tuple]) -> list[dict[str, Any]]:
    """Large arcs, and free curves (splines, polylines that keep turning), longest first."""
    s = view.sheet
    out, seen = [], set()
    for n, li, (cx, cy, r, t0, sweep) in arcs:
        name = s.layer_name(li)
        if r < CURVE_MIN_R or r * sweep < 800.0 or LOOSE_THINGS.search(name):
            continue
        key = (round(cx / 20), round(cy / 20), round(r / 20), round(t0, 1))
        if key in seen:
            continue
        seen.add(key)
        ends = ix.arc_points((cx, cy, r, t0, sweep), step=10.0)
        out.append(
            (
                r * sweep,
                {
                    "what": "circle" if sweep > 6.28 else "arc",
                    "centre": pt((cx, cy)),
                    "r": num(r),
                    "from": pt(ends[0]),
                    "to": pt(ends[-1]),
                    "sweep_deg": num(math.degrees(sweep)),
                    "layer": name,
                    "id": s.ents[n]["id"],
                },
            )
        )
    for n in view.members():
        e = s.ents[n]
        name = s.layer_name(e["l"])
        if e["t"] not in ("SPLINE", "ELLIPSE") and not e.get("bulged"):
            continue
        if NATURE.search(name) or LOOSE_THINGS.search(name):
            continue
        for p in view.prims(n):
            if p[0] == "l" and (long := path_length(p[2])) > 2000.0:
                b = ix.box_of(p[2])
                what = "free curve" if e["t"] == "SPLINE" else "ellipse" if e["t"] == "ELLIPSE" else "outline with arcs"
                row = {"what": what, "len": num(long), "box": [num(v) for v in b], "layer": name, "id": e["id"]}
                out.append((long, row))
    out.sort(key=lambda r: -r[0])
    return [row for _, row in out]


def crosses(view: View, segs: list[tuple]) -> list[dict[str, Any]]:
    """Rectangles crossed corner to corner: the sign of a void, a shaft or a double height."""
    s = view.sheet
    mids: dict[tuple, list] = defaultdict(list)
    for n, li, a, b in segs:
        if math.dist(a, b) < 400.0:
            continue
        mids[(round((a[0] + b[0]) / 40.0), round((a[1] + b[1]) / 40.0))].append((n, li, a, b))
    out = []
    for group in mids.values():
        for p, q in itertools.combinations(group[:12], 2):
            lp, lq = math.dist(*p[2:]), math.dist(*q[2:])
            turn = abs((p[3][0] - p[2][0]) * (q[3][1] - q[2][1]) - (p[3][1] - p[2][1]) * (q[3][0] - q[2][0])) / (
                lp * lq
            )
            if abs(lp - lq) > 0.02 * lp or turn < 0.15:
                continue
            box = ix.box_of([*p[2:], *q[2:]])
            if any(_overlap(box, tuple(o["box"])) > 0.8 for o in out):
                continue
            out.append(
                {
                    "what": "crossed rectangle",
                    "box": [num(v) for v in box],
                    "size_mm": [num(box[2] - box[0]), num(box[3] - box[1])],
                    "layer": s.layer_name(p[1]),
                    "id": s.ents[p[0]]["id"],
                }
            )
    return sorted(out, key=lambda o: -(o["size_mm"][0] * o["size_mm"][1]))


# --- the hypotheses ------------------------------------------------------------------------


def _local_text(view: View, text: str) -> str:
    """infer's sentences name points in drawing mm: the same sentence with local ones."""

    def move(m: re.Match[str]) -> str:
        x, y = float(m.group(1)) - view.origin[0], float(m.group(2)) - view.origin[1]
        return f"[{num(x)}, {num(y)}]"

    return PAIR.sub(move, text)


def guess(view: View, options: InferOptions, limit: int = 40) -> dict[str, Any]:
    """See cadread.hypotheses."""
    ox, oy = view.origin

    def at(p: Any) -> list:
        return [num(p[0] - ox), num(p[1] - oy), *([round(p[2], 4)] if len(p) > 2 and abs(p[2]) > 1e-9 else [])]

    out: dict[str, Any] = {"frame": view.frame()}
    doubts: list[dict[str, Any]] = []
    try:
        raw = infer_zone(view, options)
    except InferError as exc:
        raw = None
        doubts.append({"what": "no walls deduced", "why": str(exc)})
    s = view.sheet
    segs = _segments(view)
    arcs = [
        (n, p[1], p[2])
        for n in view.members()
        if not NATURE.search(s.ents[n].get("block", "")) and not NATURE.search(s.layer_name(s.ents[n]["l"]))
        for p in view.prims(n)
        if p[0] == "a"
    ]
    if raw is not None:
        plan, rep = raw["plan"], raw["report"]
        pairing = {w["id"]: w for w in rep["walls"]}
        walls = []
        for w in plan["walls"]:
            info = pairing.get(w["id"], {})
            long = info.get("length_mm", 0.0)
            pct = info.get("paired_pct", 0.0)
            sure = "high" if pct >= 95 and long >= 2.0 * w["thickness"] else "low" if pct < 75 else "medium"
            walls.append(
                {
                    "id": w["id"],
                    "axis": [at(p) for p in w["axis"]],
                    **({"closed": True} if w.get("closed") else {}),
                    "thickness": num(w["thickness"]),
                    "length": num(long),
                    "evidence": f"two parallel faces over {num(pct)} % of it",
                    "sure": sure,
                }
            )
        openings = []
        for o in rep["openings"]:
            drawn = "swing arc" in o["evidence"] or "block" in o["evidence"]
            glass = o["kind"] == "window" and "layer" in o["evidence"]
            openings.append(
                {
                    "id": o["id"],
                    "kind": o["kind"],
                    "at": at(o["at"]),
                    "width": num(o["width"]),
                    "wall": o["wall"],
                    "evidence": o["evidence"],
                    "sure": "high" if drawn or glass else "low",
                }
            )
        out["deduced"] = {
            "walls": walls[: 3 * limit],
            "openings": openings[: 3 * limit],
            "rooms": [{"name": r["name"], "at": at(r["at"])} for r in plan["rooms"]][: 2 * limit],
            "columns": len(plan.get("columns") or []),
            "read_from_layers": {k: v for k, v in rep["layers"].items() if k in ("walls", "doors", "windows", "rooms")},
            "verdict": rep["verdict"],
        }
        long = {k: len(v) for k, v in (("walls", walls), ("openings", openings)) if len(v) > 3 * limit}
        if long:
            out["deduced"]["cut_short"] = {**long, "note": "pass a box, or a larger limit"}
        for g in rep["unclassified_gaps"]:
            doubts.append(
                {"what": "gap in a wall with nothing drawn in it", "at": at(g["at"]), "width": num(g["width"])}
            )
        taken = [(o["at"], o["width"]) for o in openings if o["kind"] == "door"]
        doubts += _lonely_doors(view, taken)
        for u in rep["unpaired"].get("longest", []):
            doubts.append(
                {
                    "what": "wall line with no other face",
                    "from": at(u["from"]),
                    "to": at(u["to"]),
                    "mm": num(u["unpaired_mm"]),
                    "layer": u["layer"],
                }
            )
        for d in rep["dropped"]:
            row = {"what": f"{d.get('what', 'piece')} left out", "why": _local_text(view, str(d.get("reason", "")))}
            if d.get("axis"):
                row["axis"] = [at(p) for p in d["axis"]]
            doubts.append(row)
        doubts += [{"what": "note", "why": _local_text(view, i)} for i in rep["issues"]]
        out["assumed"] = [_local_text(view, a) for a in rep["assumptions"]]
    out["also_seen"] = {
        "stairs": (flights(view, segs) + winders(view, segs, arcs))[:limit],
        "curves": curves(view, arcs)[: min(limit, 20)],
        "slanted": slanted(view, segs)[: min(limit, 20)],
        "crossed_rectangles": crosses(view, segs)[: min(limit, 15)],
        "other_storeys": _projections(view)[:limit],
    }
    kinds = Counter(d["what"] for d in doubts)
    seen: Counter[str] = Counter()
    out["doubts"] = []
    for d in doubts:  # some of every kind, rather than all of the first one
        seen[d["what"]] += 1
        if seen[d["what"]] <= max(limit // 2, 5):
            out["doubts"].append(d)
    if len(out["doubts"]) < len(doubts):
        out["doubts_in_all"] = dict(kinds)
    out["note"] = (
        "hypotheses read from the linework, not instructions: use what your own reading confirms. Heights are never "
        "in a plan; look for them on sections, level marks and door tags."
    )
    return out


def slanted(view: View, segs: list[tuple]) -> list[dict[str, Any]]:
    """Walls and glazing off the two main directions of the plan, two metres or longer; the parallel lines of one
    wall count once."""
    s = view.sheet
    mine = [
        (math.dist(a, b), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0, li, n, a, b)
        for n, li, a, b in segs
        if layer_role(s.layer_name(li)) in ("wall", "window")
    ]
    votes: Counter[int] = Counter()
    for long, deg, *_ in mine:
        votes[round(deg) % 90] += int(long)
    if not votes:
        return []
    main = votes.most_common(1)[0][0]
    out: list[dict[str, Any]] = []
    for long, deg, li, n, a, b in sorted(mine, key=lambda m: -m[0]):
        if long < 2000.0 or not 1.0 < (deg - main) % 90.0 < 89.0:
            continue
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        if any(abs(deg - o["deg"]) < 1.0 and _off(mid, o["from"], o["to"]) < 450.0 for o in out):
            continue
        out.append(
            {
                "what": f"slanted {layer_role(s.layer_name(li))} line",
                "from": pt(a),
                "to": pt(b),
                "deg": round(deg, 1),
                "len": num(long),
                "layer": s.layer_name(li),
                "id": s.ents[n]["id"],
            }
        )
    return out


def _off(p: tuple, a: Any, b: Any) -> float:
    from shapely.geometry import LineString, Point

    return LineString((a, b)).distance(Point(p))


def _lonely_doors(view: View, taken: list[tuple]) -> list[dict[str, Any]]:
    """Doors drawn (a swing that shuts against a wall) where no opening was deduced."""
    from shapely.geometry import MultiLineString

    s = view.sheet
    walls = [(a, b) for _, li, a, b in _segments(view) if layer_role(s.layer_name(li)) in ("wall", "column")]
    if not walls:
        return []
    out = []
    for hinge, end in closed_leaves(view, view.full, MultiLineString(walls)):
        mid = ((hinge[0] + end[0]) / 2, (hinge[1] + end[1]) / 2)
        if any(math.dist(mid, t[:2]) < max(400.0, 0.6 * w) for t, w in taken):
            continue
        if any(math.dist(mid, d["at"]) < 60.0 for d in out):
            continue
        out.append(
            {
                "what": "door drawn, no opening deduced",
                "at": pt(mid),
                "width": num(math.dist(hinge, end)),
                "hinge": pt(hinge),
            }
        )
    return out


def _projections(view: View) -> list[dict[str, Any]]:
    """Notes that speak of another storey, a void or a double height, and the layers of projected lines."""
    s = view.sheet
    out = [
        {"note": one_line(t["text"]), "at": pt(view.local(t["at"]))}
        for t in s.texts(view.members())
        if re.search(r"PROYECCI|VAC[IÍ]O|DOBLE ALTURA|VOID|OPEN TO BELOW|HUECO", t["text"], re.I)
    ]
    layers = Counter(s.layer_name(s.ents[n]["l"]) for n in view.members())
    out += [{"layer": k, "entities": v} for k, v in layers.items() if matches(k, ["*PROYECC*", "*PROJ*", "*OVERHEAD*"])]
    return out


def overlay(view: View, found: dict[str, Any]) -> list[dict[str, Any]]:
    """The hypotheses as marks for cadread_image.draw_view: walls blue, doors green, windows cyan, stairs orange,
    doubts red."""
    from .infer import _bulge_arc

    marks: list[dict[str, Any]] = []
    for w in found.get("deduced", {}).get("walls", []):
        pts: list[tuple] = [tuple(w["axis"][0][:2])]
        ring = [*w["axis"], w["axis"][0]] if w.get("closed") else w["axis"]
        for a, b in itertools.pairwise(ring):
            bulge = a[2] if len(a) > 2 else 0.0
            if abs(bulge) > 1e-9:
                c, r, t0, sweep = _bulge_arc(tuple(a[:2]), tuple(b[:2]), bulge)
                arc = ix.arc_points((*c, r, t0, sweep))
                pts += (arc if bulge > 0 else arc[::-1])[1:]
            else:
                pts.append(tuple(b[:2]))
        colour = (30, 90, 220) if w["sure"] == "high" else (120, 160, 240)
        marks.append({"line": pts, "colour": colour, "width": 3.0, "label": w["id"], "at": pts[0]})
    for o in found.get("deduced", {}).get("openings", []):
        marks.append(
            {"at": o["at"], "colour": (0, 140, 60) if o["kind"] == "door" else (0, 150, 190), "label": o["id"]}
        )
    for f in found.get("also_seen", {}).get("stairs", []):
        if "box" in f:
            marks.append({"box": f["box"], "colour": (235, 120, 0), "label": f"{f['lines']} steps"})
        else:
            marks.append({"at": f["centre"], "colour": (235, 120, 0), "label": f"{f['lines']} curved steps"})
    for d in found.get("doubts", []):
        if "axis" in d:
            marks.append({"line": d["axis"], "colour": (220, 0, 40), "width": 2.0})
        elif "from" in d:
            marks.append({"line": [d["from"], d["to"]], "colour": (220, 0, 40), "width": 2.0})
        elif "at" in d:
            marks.append({"at": d["at"], "colour": (220, 0, 40), "label": "?"})
    return marks
