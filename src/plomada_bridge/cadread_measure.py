"""0.8: measuring a drawing: distances, a cut that names every line it crosses, the room around a point, the
spacing of parallel lines and what the written dimensions say against what they measure."""

from __future__ import annotations

import itertools
import math
import re
from collections import defaultdict
from functools import cached_property
from typing import Any

from . import cadread_index as ix
from .cadread_image import matches
from .cadread_index import CadReadError
from .cadread_query import dimension_row, path_length, ring_area, select
from .cadread_sheet import DOOR_RADIUS_MM, View, clip, layer_role, num, one_line, pt, text_kind

GAPS_MM = (1000.0, 1300.0, 1800.0, 2500.0, 4000.0)  # widths of the openings closed, in turn, until a room closes
SAME_MM = 0.6


def _point(p: Any, what: str) -> tuple[float, float]:
    try:
        x, y = float(p[0]), float(p[1])
    except (TypeError, ValueError, IndexError):
        raise CadReadError(f"{what} must be [x, y] in mm of the zone") from None
    return x, y


def along(points: list[Any]) -> dict[str, Any]:
    """Distances between consecutive points, and the area when there are three or more."""
    pts = [_point(p, "every point") for p in points]
    if len(pts) < 2:
        raise CadReadError("points needs two or more [x, y]")
    legs = []
    for a, b in itertools.pairwise(pts):
        dx, dy = b[0] - a[0], b[1] - a[1]
        legs.append(
            {"mm": num(math.hypot(dx, dy)), "dx": num(dx), "dy": num(dy), "deg": num(math.degrees(math.atan2(dy, dx)))}
        )
    out: dict[str, Any] = {"legs": legs, "total_mm": num(path_length(pts))}
    if len(pts) > 2:
        out["area_m2_if_closed"] = round(ring_area(pts) / 1e6, 2)
    return out


def _linework(view: View, layers: list[str] | None, box: ix.Box, roles: tuple | None = None) -> list[tuple]:
    """(entity, layer name, points) of the lines and arcs that enter a box."""
    s = view.sheet
    out = []
    for n in View(s, view.zone, box).members():
        for p in view.prims(n):
            if p[0] not in ("l", "a"):
                continue
            name = s.layer_name(p[1])
            if layers is not None:
                if not matches(name, layers):
                    continue
            elif roles is not None:
                if layer_role(name) not in roles:
                    continue
            elif layer_role(name) in ("annotation", "texts"):
                continue
            out.append((n, name, ix.prim_points(p)))
    return out


def cut(view: View, line: list[Any], layers: list[str] | None = None) -> dict[str, Any]:
    """Every line a straight cut crosses, in order, with the distance to the next one."""
    if len(line) != 2:
        raise CadReadError("cut must be [[x, y], [x, y]]")
    a, b = _point(line[0], "cut"), _point(line[1], "cut")
    total = math.dist(a, b)
    if total < 1.0:
        raise CadReadError("cut has no length")
    box = (min(a[0], b[0]) - 1, min(a[1], b[1]) - 1, max(a[0], b[0]) + 1, max(a[1], b[1]) + 1)
    u = ((b[0] - a[0]) / total, (b[1] - a[1]) / total)
    hits: list[tuple[float, str, str]] = []
    for n, name, pts in _linework(view, layers, box):
        for p, q in itertools.pairwise(pts):
            sp = (p[0] - a[0]) * -u[1] + (p[1] - a[1]) * u[0]
            sq = (q[0] - a[0]) * -u[1] + (q[1] - a[1]) * u[0]
            if (sp > 0) == (sq > 0) or abs(sp - sq) < 1e-9:
                continue  # it does not cross, or runs along the cut
            t = sp / (sp - sq)
            x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
            at = (x - a[0]) * u[0] + (y - a[1]) * u[1]
            if -SAME_MM <= at <= total + SAME_MM:
                hits.append((at, name, view.sheet.ents[n]["id"]))
    hits.sort()
    merged: list[dict[str, Any]] = []
    for at, name, eid in hits:
        if merged and at - merged[-1]["s"] <= SAME_MM:
            if name not in merged[-1]["layers"]:
                merged[-1]["layers"].append(name)
            continue
        merged.append({"s": at, "layers": [name], "id": eid})
    rows = []
    for i, m in enumerate(merged):
        nxt = merged[i + 1]["s"] if i + 1 < len(merged) else None
        rows.append([num(m["s"]), " + ".join(m["layers"]), m["id"], num(nxt - m["s"]) if nxt is not None else None])
    out = {"length_mm": num(total), "columns": ["at_mm", "layer", "id", "to_next_mm"], "crossings": rows[:150]}
    if len(rows) > 150:
        out["cut_short"] = f"{len(rows)} crossings: pass layers or a shorter cut"
    return out


def closed_leaves(view: View, box: ix.Box, walls: Any) -> list[tuple[tuple, tuple]]:
    """Each door swing near the box as its closed leaf: from the hinge to the arc's end that meets the wall."""
    from shapely.geometry import Point

    s = view.sheet
    mine = set(view.members()) if view.zone is None else set(view.zone["members"])
    out = []
    for n, arc in s.swings:
        if n not in mine:
            continue
        (p,) = ix.place([("a", 0, arc)], view.affine, 0)
        if not DOOR_RADIUS_MM[0] * 0.8 <= p[2][2] <= DOOR_RADIUS_MM[1] * 1.3:
            continue
        hinge = p[2][:2]
        if not (box[0] <= hinge[0] <= box[2] and box[1] <= hinge[1] <= box[3]):
            continue
        ends = ix.arc_points(p[2], step=10.0)
        end = min((ends[0], ends[-1]), key=lambda q: walls.distance(Point(q)))
        if walls.distance(Point(end)) > 0.4 * p[2][2]:
            continue
        out.append((hinge, end))
    return out


def _shut(leaf: tuple[tuple, tuple]) -> list[Any]:
    """A closed leaf as lines that surely meet the wall: past both jambs, with a short cross at each end."""
    from shapely.geometry import LineString

    (x0, y0), (x1, y1) = leaf
    long = math.dist(*leaf)
    u, v = ((x1 - x0) / long, (y1 - y0) / long), (-(y1 - y0) / long, (x1 - x0) / long)
    a, b = (x0 - u[0] * 130, y0 - u[1] * 130), (x1 + u[0] * 130, y1 + u[1] * 130)
    return [LineString((a, b))] + [
        LineString(((p[0] - v[0] * 80, p[1] - v[1] * 80), (p[0] + v[0] * 80, p[1] + v[1] * 80))) for p in (a, b)
    ]


def _bridges(parts: list[tuple], reach: float) -> list[tuple[float, tuple, tuple]]:
    """Where a line that stops could go on: (distance, from, to) from the end of every line of 300 mm or more,
    straight ahead, to the first line it meets within reach. An opening in a wall, seen from its jamb."""
    from shapely import STRtree
    from shapely.geometry import LineString, Point

    segs = [LineString(seg) for seg, _ in parts]
    tree = STRtree(segs)
    out = []
    for seg, name in parts:
        long = math.dist(*seg)
        if long < 300.0 or layer_role(name) == "column":
            continue  # a jamb, or the side of a free-standing column: an opening does not start there
        for a, b in (seg, seg[::-1]):
            u = ((b[0] - a[0]) / long, (b[1] - a[1]) / long)
            ray = LineString([(b[0] + u[0] * 0.5, b[1] + u[1] * 0.5), (b[0] + u[0] * reach, b[1] + u[1] * reach)])
            near = None
            for i in tree.query(ray, predicate="intersects"):
                hit = segs[i].intersection(ray)
                d = hit.distance(Point(b)) if not hit.is_empty else None
                if d is not None and (near is None or d < near):
                    near = d
            if near is not None:
                # one millimetre past both ends, so the pieces meet
                out.append((near, (b[0] - u[0], b[1] - u[1]), (b[0] + u[0] * (near + 1.0), b[1] + u[1] * (near + 1.0))))
    return out


class Rooms:
    """The spaces of a view, bounded by the linework of walls, columns and windows (or of layers), doors shut.
    Openings without a leaf are closed straight across, those of a door's width first, until a space closes."""

    def __init__(self, view: View, layers: list[str] | None = None, close_gaps: float | None = None) -> None:
        if close_gaps is not None and not 0.0 <= close_gaps <= 10_000.0:
            raise CadReadError("close_gaps must be 0 to 10000 mm")
        self.view = view
        self.steps = GAPS_MM if close_gaps is None else (close_gaps,)
        full = view.full
        self.reach = (full[0] - 500.0, full[1] - 500.0, full[2] + 500.0, full[3] + 500.0)
        lines = _linework(view, layers, self.reach, ("wall", "column", "window"))
        if not lines:
            raise CadReadError(
                "no wall, column or window layer is recognised by name here: pass layers=[...] with those that bound "
                "the rooms"
            )
        swinging = {n for n, _ in view.sheet.swings}
        self.lines = [self._pieces(lines)]
        if layers is None:  # glass doors drawn as plain lines: used only where the rest does not close
            glass = [
                ln
                for ln in _linework(view, None, self.reach, ("door",))
                if ln[0] not in swinging and not self._tag(ln[0]) and len(ln[2]) < 8 and path_length(ln[2]) > 300.0
            ]
            if glass:
                self.lines.append(self.lines[0] + self._pieces(glass))
        self.leaves = closed_leaves(view, self.reach, self._net(0))
        self.faces: dict[tuple[int, float], tuple[Any, list]] = {}
        self.bridged: dict[int, list] = {}

    def _pieces(self, found: list[tuple]) -> list[tuple]:
        return [
            (seg, name)
            for _, name, pts in found
            for p, q in itertools.pairwise(pts)
            if (seg := clip(p, q, self.reach)) and math.dist(*seg) > 0.5
        ]

    def _tag(self, n: int) -> bool:
        """A door's number in its bubble is not a door."""
        e = self.view.sheet.ents[n]
        return "block" in e and bool(self.view.sheet.texts([n]))

    def _net(self, turn: int) -> Any:
        from shapely.geometry import MultiLineString

        return MultiLineString([seg for seg, _ in self.lines[turn]])

    def _faces(self, turn: int, gap: float) -> tuple[Any, list]:
        """Every face the lines close, openings up to gap closed too, with an index to look them up."""
        from shapely import STRtree, unary_union
        from shapely.geometry import LineString
        from shapely.ops import polygonize

        if (turn, gap) not in self.faces:
            if turn not in self.bridged:
                # the bridges of the walls alone stay: a line added across an opening must not hide it
                before = self.bridged.get(turn - 1, [])
                reach = max(self.steps)
                self.bridged[turn] = before + (_bridges(self.lines[turn], reach) if reach > 0.5 else [])
            seals = [LineString((a, b)) for d, a, b in self.bridged[turn] if d <= gap]
            net = unary_union([self._net(turn), *(ln for leaf in self.leaves for ln in _shut(leaf)), *seals])
            faces = list(polygonize(net))
            self.faces[(turn, gap)] = (STRtree(faces), faces)
        return self.faces[(turn, gap)]

    def at(self, x: float, y: float) -> tuple[Any, float, int] | None:
        """The face around a point, the gap it took and the set of lines; None when nothing closes around it."""
        from shapely.geometry import Point

        here = Point(x, y)
        for turn in range(len(self.lines)):
            for gap in self.steps:
                tree, faces = self._faces(turn, gap)
                hit = [int(i) for i in tree.query(here, predicate="within")]
                if hit:
                    return min((faces[i] for i in hit), key=lambda f: f.area), gap, turn
        return None

    def describe(self, face: Any, gap: float, turn: int, brief: bool = False) -> dict[str, Any]:
        from shapely import STRtree, unary_union
        from shapely.geometry import LineString, Point

        view, parts = self.view, self.lines[turn]
        ring = face.simplify(3.0)
        rim = ring.exterior
        band = rim.buffer(350.0)
        doors: list[list] = []
        for line in (LineString(leaf) for leaf in self.leaves):
            x, y = line.centroid.coords[0]
            if line.intersection(band).length > 0.8 * line.length and not any(
                math.dist((x, y), d[:2]) < 100.0 for d in doors
            ):
                doors.append([*pt((x, y)), num(line.length)])
        solid = unary_union([LineString(seg) for seg, _ in parts if _touches(seg, ring.bounds)]).buffer(15.0)
        gaps = []
        open_rim = rim.difference(solid)
        for piece in getattr(open_rim, "geoms", [open_rim]):
            if piece.is_empty or piece.length <= 350.0:
                continue
            middle = piece.interpolate(0.5, normalized=True).coords[0]
            if any(b[0] - 60 <= middle[0] <= b[2] + 60 and b[1] - 60 <= middle[1] <= b[3] + 60 for b in self.columns):
                continue  # the line crosses a column
            if not any(math.dist(middle, d[:2]) < max(500.0, 0.6 * d[2]) for d in doors):
                gaps.append([*pt(middle), num(piece.length + 30.0)])
        names = [one_line(t["text"]) for t in self.names if ring.contains(Point(view.local(t["at"])))]
        x0, y0, x1, y1 = ring.bounds
        out: dict[str, Any] = {
            "names": names,
            "area_m2": round(ring.area / 1e6, 2),
            "box": [num(v) for v in ring.bounds],
            "doors_x_y_width": doors,
            "openings_x_y_width": gaps,
        }
        if brief:
            return out
        sleeve = rim.buffer(12.0)
        by: dict[str, float] = defaultdict(float)
        for i in STRtree([LineString(seg) for seg, _ in parts]).query(sleeve):
            by[parts[i][1]] += LineString(parts[i][0]).intersection(sleeve).length
        out |= {
            "closed": True,
            "size_mm": [num(x1 - x0), num(y1 - y0)],
            "perimeter_mm": num(rim.length),
            "ring": [[round(p[0]), round(p[1])] for p in list(rim.coords)[:-1]],
            "bounded_by_mm": {k: num(v) for k, v in sorted(by.items(), key=lambda kv: -kv[1]) if v > 100.0},
        }
        if len(out["ring"]) > 60:
            short = ring.simplify(60.0).exterior.coords
            out["ring"] = [[round(p[0]), round(p[1])] for p in list(short)[:-1]]
            out["ring_note"] = "simplified to 60 mm"
        inner = [h for h in ring.interiors if ring_area(list(h.coords)) > 1e4]
        if inner:
            out["islands"] = [[num(v) for v in h.bounds] for h in inner][:20]
        if gaps:
            out["note"] = f"openings without a door leaf, up to {num(gap)} mm, were closed straight across"
        return out

    @cached_property
    def columns(self) -> list[ix.Box]:
        s = self.view.sheet
        return [
            self.view.local_box(s.ents[n]["box"])
            for n in self.view.members()
            if layer_role(s.layer_name(s.ents[n]["l"])) == "column"
        ]

    @cached_property
    def names(self) -> list[dict[str, Any]]:
        s = self.view.sheet
        return [t for t in s.texts(self.view.members()) if text_kind(t["text"]) == "name"]


def _touches(seg: tuple[tuple, tuple], box: ix.Box) -> bool:
    (x0, y0), (x1, y1) = seg
    return (
        min(x0, x1) <= box[2] + 50 and max(x0, x1) >= box[0] - 50
        and min(y0, y1) <= box[3] + 50 and max(y0, y1) >= box[1] - 50
    )  # fmt: skip


def room(view: View, at: Any, layers: list[str] | None = None, close_gaps: float | None = None) -> dict[str, Any]:
    """The room around a point; see Rooms."""
    x, y = _point(at, "at")
    full = view.full
    if not (full[0] - 500 < x < full[2] + 500 and full[1] - 500 < y < full[3] + 500):
        raise CadReadError(f"at {pt((x, y))} lies outside the zone {[num(v) for v in full]}")
    spaces = Rooms(View(view.sheet, view.zone), layers, close_gaps)
    found = spaces.at(x, y)
    if found is None:
        return {
            "closed": False,
            "note": "the space around this point does not close: it is outside, or bounded by other layers, or the "
            "point is on a line. Look at it (image), then pass layers=[...] or close_gaps=<mm>",
        }
    return spaces.describe(*found)


def rooms(view: View, layers: list[str] | None = None, close_gaps: float | None = None) -> dict[str, Any]:
    """Every named space of the view: the room each name stands in, with its area, doors and openings. Names that
    share a space are listed together; names in no closed space apart (exteriors, furniture, notes)."""
    spaces = Rooms(View(view.sheet, view.zone), layers, close_gaps)
    seen: dict[tuple, dict[str, Any]] = {}
    outside = []
    for t in spaces.names:
        x, y = view.local(t["at"])
        if view.box and not (view.box[0] <= x <= view.box[2] and view.box[1] <= y <= view.box[3]):
            continue
        found = spaces.at(x, y)
        if found is None:
            outside.append({"name": one_line(t["text"]), "at": pt((x, y))})
            continue
        key = tuple(round(v / 20.0) for v in found[0].bounds)
        if key not in seen:
            seen[key] = spaces.describe(*found, brief=True)
    listed = sorted(seen.values(), key=lambda r: -r["area_m2"])
    out: dict[str, Any] = {"rooms": listed}
    if outside:
        out["not_enclosed"] = outside
    out["note"] = "areas are inside the finished faces drawn; several names in one room mean no wall between them"
    return out


def spacing(view: View, layers: list[str] | None, low: float = 40.0, high: float = 600.0) -> dict[str, Any]:
    """How far apart the parallel lines of a layer run, by length: on wall layers, the wall thicknesses."""
    from .infer import _fuse, _Line, _pair_faces

    s = view.sheet
    by_layer: dict[str, list] = defaultdict(list)
    for n in view.members():
        for p in view.prims(n):
            name = s.layer_name(p[1])
            if p[0] != "l" or not (matches(name, layers) if layers else layer_role(name) == "wall"):
                continue
            by_layer[name] += [
                _Line(a, b, name, None, None) for a, b in itertools.pairwise(p[2]) if math.dist(a, b) > 1.0
            ]
    if not by_layer:
        raise CadReadError("no lines to pair: pass layers=[...] (overview lists them)")
    out = {}
    for name, lines in by_layer.items():
        if len(lines) > 6000:
            raise CadReadError(f"layer {name} has {len(lines)} lines here: pass a box")
        sums: dict[float, list[float]] = defaultdict(list)
        for piece in _pair_faces(_fuse(lines), low, high, 100.0, False):
            sums[float(round(piece.t / 5.0) * 5)].append(piece.length)
        out[name] = [
            {"gap_mm": num(t), "length_m": round(sum(v) / 1000.0, 1), "pieces": len(v)}
            for t, v in sorted(sums.items(), key=lambda kv: -sum(kv[1]))[:12]
        ]
    return out


NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)?")


def typed(e: dict[str, Any]) -> bool:
    """Whether a person typed the number over the one AutoCAD measures."""
    return bool(NUMBER.search((e.get("override") or "").replace("<>", "")))


def written(view: View, limit: int = 60) -> dict[str, Any]:
    """The dimensions of the view: what each one says against what it measures."""
    s = view.sheet
    ids = [n for n in view.members() if "DIMENSION" in s.ents[n]["t"]]
    rows, wrong, scales = [], [], defaultdict(int)
    for n in ids:
        e = s.ents[n]
        row = {"id": e["id"], "layer": s.layer_name(e["l"]), **dimension_row(view, e)}
        rows.append(row)
        m = NUMBER.search(row.get("written", ""))
        real = row.get("measures")
        if not m or not real or (abs((e.get("lfac") or 1.0) - 1.0) > 1e-6 and not typed(e)):
            continue  # a style with its own length factor writes in a unit of its own
        said = float(m.group().replace(",", "."))
        # the unit the number was written in is the one that comes closest
        unit, k = min(
            (("mm", 1.0), ("cm", 10.0), ("m", 1000.0)), key=lambda u: abs(math.log(max(said * u[1], 1e-6) / real))
        )
        scales[unit] += 1
        decimals = len(m.group().replace(",", ".").partition(".")[2])
        if abs(said * k - real) > max(0.6 * k * 10.0**-decimals, 1.0):
            wrong.append({"id": row["id"], "written": row["written"], "measures": real, "off_mm": num(said * k - real)})
    rows.sort(key=lambda r: -(r.get("measures") or 0))
    out: dict[str, Any] = {"dimensions": len(rows)}
    if scales:
        out["written_in"] = max(scales, key=scales.get)
    out["disagree"] = wrong[:limit]
    out["list"] = rows[:limit]
    if not rows:
        out["note"] = "this view has no DIMENSION entities: measure the linework (cut, points, at)"
    elif len(rows) > limit:
        out["not_listed"] = len(rows) - limit
    return out


def entities(view: View, ids: list[str]) -> dict[str, Any]:
    """Length, area and box of each entity; for two, the gap between them and whether they run parallel."""
    from shapely.geometry import LineString, MultiLineString

    found = {view.sheet.ents[n]["id"].upper(): n for n in select(view, ids=ids)}
    rows, shapes, straight = [], [], []
    for eid in dict.fromkeys(i.upper() for i in ids):
        n = found[eid]
        e = view.sheet.ents[n]
        runs = [ix.prim_points(p) for p in view.prims(n) if p[0] in ("l", "a")]
        runs += [[*ring, ring[0]] for p in view.prims(n) if p[0] == "h" for ring in p[2]]
        b = view.local_box(e["box"])
        row: dict[str, Any] = {"id": e["id"], "type": e["t"], "layer": view.sheet.layer_name(e["l"])}
        row["box"] = [num(v) for v in b]
        row["size_mm"] = [num(b[2] - b[0]), num(b[3] - b[1])]
        if runs:
            row["len"] = num(sum(path_length(r) for r in runs))
            longest = max(runs, key=path_length)
            if math.dist(longest[0], longest[-1]) < 1.0:
                row["area_m2"] = round(ring_area(longest) / 1e6, 3)
            shapes.append(MultiLineString([LineString(r) for r in runs if path_length(r) > 0]))
            straight.append((longest[0], longest[-1]) if len(longest) == 2 else None)
        rows.append(row)
    out: dict[str, Any] = {"entities": rows}
    if len(shapes) == 2:
        out["nearest_mm"] = num(shapes[0].distance(shapes[1]))
        if all(straight):
            (a, b), (c, d) = straight
            ta, tb = math.atan2(b[1] - a[1], b[0] - a[0]), math.atan2(d[1] - c[1], d[0] - c[0])
            turn = abs(math.degrees(ta - tb)) % 180.0
            out["angle_deg"] = round(min(turn, 180.0 - turn), 2)
            if out["angle_deg"] < 0.5:
                u = (math.cos(ta), math.sin(ta))
                out["parallel_gap_mm"] = num(abs((c[0] - a[0]) * -u[1] + (c[1] - a[1]) * u[0]))
    return out
