"""0.8: a drawing ready to be asked: units with their evidence, the zones of the sheet, and one frame of
coordinates per zone.

A sheet often holds several drawings side by side (plans, sections, elevations, details). zones() separates them
by the empty space between them, looks inside a frame drawn around several, names each with its most likely title
and guesses what it is, always with the reason.

Coordinates. Every cadread function speaks millimetres LOCAL to a zone: local = drawing * mm_per_unit - origin.
Zones that share grid axes (the bubbles A, B, C / 1, 2, 3) get origins that put those axes on top of each other, so
the same local point is the same place of the building on every floor.
"""

from __future__ import annotations

import itertools
import math
import re
import statistics
from collections import Counter, defaultdict
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

from . import cadread_index as ix
from .cadread_index import Box, CadReadError, box_of, join_boxes
from .infer import ANNOTATION_TEXT, AREA_TEXT, DIMENSION_TEXT, INSUNITS, NUMBER_TEXT, SCALES, UNIT_MM, _token_role
from .levels import parse_level

ZONE_GAP_MM = 2000.0  # empty space that separates two drawings of a sheet
ZONE_MIN = 15  # a cluster with fewer entities is a loose note, not a drawing
ZONE_REACH_MM = 4000.0  # loose pieces this close to a zone belong to it
DOOR_RADIUS_MM = (550.0, 1300.0)
ALIGN_TOL_MM = 30.0  # shared axes may disagree this much and still align two zones
NEAR_ZERO_MM = 5000.0  # a drawing this close to the file's origin keeps the file's coordinates

TITLE = (
    (re.compile(r"\b(CORTE|SECCI[OÓ]N|SECTION)\b", re.I), "section"),
    (re.compile(r"\b(FACHADA|ELEVACI[OÓ]N|ELEVATION|ALZADO|VISTA)\b", re.I), "elevation"),
    (re.compile(r"\b(DETALLE|DETAIL|AXONOM\w*|ISOM[EÉ]TRIC\w*|PERSPECTIVA)\b", re.I), "detail"),
    (
        re.compile(
            r"\b(PLANTA|PLANO|PLAN|NIVEL|LEVEL|FLOOR|PISO\s+\d+|\d+\S{0,3}\s+PISO|SUBSUELO|S[OÓ]TANO|BASEMENT|MEZZANINE|ENTREPISO|CUBIERTAS?|"
            r"AZOTEA|TECHOS?|ROOF|EMPLAZAMIENTO|IMPLANTACI[OÓ]N|SITE)\b",
            re.I,
        ),
        "plan",
    ),
)
NOT_A_TITLE = re.compile(r"PROYECCI|\bPDTE\b|PENDIENTE|SEPARADA|\d\s*%|\bINGRESO\b|\bACCESO\b|\bESCALERA", re.I)
SCALE_TEXT = re.compile(r"\bESC(?:ALA)?\.?\s*:?\s*1\s*[:/]\s*\d+", re.I)
AXIS_LAYER = re.compile(r"\bEJES?\b|AXIS|AXES|GRID", re.I)
AXIS_TEXT = re.compile(r"^([A-Z]{1,2}|\d{1,2})['\u00b4`]?$")


def num(v: float) -> float | int:
    """A length for the answer: whole millimetres, or one decimal when it carries one."""
    r = round(v, 1)
    return int(r) if r == int(r) else r


def pt(p: tuple[float, float]) -> list[float | int]:
    return [num(p[0]), num(p[1])]


def one_line(text: str) -> str:
    return " ".join(text.split())


class Sheet:
    """A drawing, its unit and its zones. units: "auto" or one of mm, cm, dm, m, in, ft."""

    def __init__(self, path: str | Path, units: str = "auto") -> None:
        self.path = Path(path)
        if units != "auto" and units not in UNIT_MM:
            raise CadReadError(f"units {units!r} is not one of auto, {', '.join(UNIT_MM)}")
        self.index = ix.load_index(self.path)
        self.ents: list[dict[str, Any]] = self.index["ents"]
        self.layers: list[dict[str, Any]] = self.index["layers"]
        if not any(e["box"] for e in self.ents):
            raise CadReadError(f"{self.path.name} has nothing readable in model space")
        self.units = self._units(units)
        self.k: float = self.units["mm_per_unit"]

    # --- geometry ------------------------------------------------------------------------

    def prims(self, e: dict[str, Any]) -> list[tuple]:
        """The primitives of an entity in drawing units, its block placed."""
        if "block" not in e:
            return e["prims"]
        definition = self.index["blocks"][e["block"].lower()]
        return [p for m in e["m"] for p in ix.place(definition["prims"], m, e["l"])] + e.get("prims", [])

    def layer_name(self, i: int) -> str:
        return self.layers[i]["name"]

    def shown(self, e: dict[str, Any]) -> bool:
        return self.layers[e["l"]]["shown"]

    @cached_property
    def shown_ents(self) -> list[int]:
        return [n for n, e in enumerate(self.ents) if e["box"] and self.shown(e)]

    def texts(self, ids: Any) -> list[dict[str, Any]]:
        """Every text of those entities, also inside blocks: text, at and height in drawing units, entity."""
        out = []
        for n in ids:
            e = self.ents[n]
            if "block" in e and not e.get("prims") and not self._block_has_text(e["block"]):
                continue
            for p in self.prims(e):
                if p[0] == "t":
                    out.append({"text": p[2][4], "at": p[2][:2], "h": p[2][2], "e": n, "l": p[1]})
        return out

    def _block_has_text(self, name: str) -> bool:
        cache = self.__dict__.setdefault("_with_text", {})
        key = name.lower()
        if key not in cache:
            cache[key] = any(p[0] == "t" for p in self.index["blocks"][key]["prims"])
        return cache[key]

    # --- units ---------------------------------------------------------------------------

    @cached_property
    def swings(self) -> list[tuple[int, tuple]]:
        """Arcs of about a quarter turn: door swings, whatever their size."""
        low, high = math.radians(70), math.radians(110)
        by_block: dict[str, bool] = {}
        out = []
        for n in self.shown_ents:
            e = self.ents[n]
            if "block" in e:
                key = e["block"].lower()
                if key not in by_block:
                    by_block[key] = any(
                        p[0] == "a" and low <= p[2][4] <= high for p in self.index["blocks"][key]["prims"]
                    )
                if not by_block[key]:
                    continue
            out += [(n, p[2]) for p in self.prims(e) if p[0] == "a" and low <= p[2][4] <= high]
        return out

    def _units(self, asked: str) -> dict[str, Any]:
        header = INSUNITS.get(self.index["insunits"])
        names = {v: n for n, v in UNIT_MM.items()}
        if asked != "auto":
            return {"unit": asked, "mm_per_unit": UNIT_MM[asked], "source": "asked", "header": header, "sure": True}
        lo, hi = DOOR_RADIUS_MM
        radii = [a[2] for _, a in self.swings]
        doors = {k: sum(lo <= r * k <= hi for r in radii) for k in SCALES}
        evidence, doubts = [], []
        best = max(SCALES, key=lambda k: doors[k])
        hk = UNIT_MM[header] if header else None
        sure = False
        if doors[best] >= 2 and (hk is None or doors[hk] < 0.34 * doors[best]):
            k, source = best, "door swings"
            if header:
                doubts.append(f"the header says {header} but door swings only make sense in {names[best]}")
            else:
                doubts.append("the header states no unit")
        elif hk:
            k, source = hk, "header"
            sure = doors[hk] >= 2
        else:
            walls = self._wall_votes()
            k = max(SCALES, key=lambda s: (walls[s], s == 1.0))
            source = "wall thickness" if walls[k] else "nothing: mm assumed"
            doubts.append("the header states no unit and no door swing confirms one")
            if walls[k]:
                evidence.append(f"{walls[k]} pairs of parallel lines are a wall apart in {names[k]}")
        if doors[k]:
            size = statistics.median(r * k for r in radii if lo <= r * k <= hi)
            evidence.append(f"{doors[k]} quarter arcs are door sized in {names[k]} (median radius {size:.0f} mm)")
        box = join_boxes(self.ents[n]["box"] for n in self.shown_ents)
        if box:
            w, h = (box[2] - box[0]) * k / 1000.0, (box[3] - box[1]) * k / 1000.0
            evidence.append(f"the whole drawing measures {w:.1f} x {h:.1f} m")
            if max(w, h) < 2.0 or max(w, h) > 5000.0:
                sure = False
                doubts.append(f"{w:.1f} x {h:.1f} m is an odd size for a building sheet")
        if not sure and not doubts:
            doubts.append("nothing but the header backs the unit: check a known length (a door, a written dimension)")
        out = {"unit": names[k], "mm_per_unit": k, "source": source, "header": header, "sure": sure}
        out["evidence"] = evidence
        if doubts:
            out["doubts"] = doubts
        return out

    def _wall_votes(self) -> dict[float, int]:
        from .infer import _fuse, _Line, _pair_faces

        lines = [
            _Line(p[2][0], p[2][1], "", None, None)
            for n in self.shown_ents
            if self.ents[n]["t"] == "LINE"
            for p in self.ents[n]["prims"]
            if math.dist(p[2][0], p[2][1]) > 1e-9
        ]
        lines = sorted(lines, key=lambda ln: -ln.length)[:800]
        votes = {}
        for k in SCALES:
            scaled = [_Line((ln.a[0] * k, ln.a[1] * k), (ln.b[0] * k, ln.b[1] * k), "", None, None) for ln in lines]
            votes[k] = len(_pair_faces(_fuse(scaled), 60.0, 600.0, 150.0, mark=False))
        return votes

    # --- zones ---------------------------------------------------------------------------

    def _clusters(self, ids: list[int], gap_mm: float) -> list[list[int]]:
        """Entities grouped by the space between them: the cells their linework touches, joined to neighbours."""
        c = gap_mm / 2.0 / self.k
        cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for n in ids:
            e = self.ents[n]
            x0, y0, x1, y1 = e["box"]
            if "block" in e or e["t"] in ("TEXT", "MTEXT", "HATCH"):
                across = (
                    range(math.floor(x0 / c), math.floor(x1 / c) + 1),
                    range(math.floor(y0 / c), math.floor(y1 / c) + 1),
                )
                if len(across[0]) * len(across[1]) <= 4000:
                    for cell in itertools.product(*across):
                        cells[cell].append(n)
                    continue
            for prim in e.get("prims", []):
                for p, q in itertools.pairwise(ix.prim_points(prim)):
                    m = min(max(1, math.ceil(math.dist(p, q) / c)), 5000)
                    for i in range(m + 1):
                        cells[
                            (
                                math.floor((p[0] + (q[0] - p[0]) * i / m) / c),
                                math.floor((p[1] + (q[1] - p[1]) * i / m) / c),
                            )
                        ].append(n)
        seen: set[tuple[int, int]] = set()
        out = []
        for start in cells:
            if start in seen:
                continue
            seen.add(start)
            stack, members = [start], set()
            while stack:
                cell = stack.pop()
                members.update(cells[cell])
                for dx, dy in itertools.product((-1, 0, 1), repeat=2):
                    near = (cell[0] + dx, cell[1] + dy)
                    if near in cells and near not in seen:
                        seen.add(near)
                        stack.append(near)
            out.append(sorted(members))
        return sorted(out, key=lambda m: -len(m))

    def _separate(self, ids: list[int], gap_mm: float, depth: int = 0) -> list[list[int]]:
        """_clusters, and again inside a frame: lines about as long as the cluster are set aside, and when what is
        left falls into two drawings or more they were a frame around them."""
        out = []
        for members in self._clusters(ids, gap_mm):
            if depth >= 8 or len(members) < 2 * ZONE_MIN:
                out.append(members)
                continue
            parts = self._inside_frame(members, gap_mm)
            if parts is None:
                out.append(members)
                continue
            for part in parts:
                out += self._separate(part, gap_mm, depth + 1)
        return out

    def _inside_frame(self, members: list[int], gap_mm: float) -> list[list[int]] | None:
        """The drawings a frame holds together, or None when the cluster is one drawing. Its longest lines are set
        aside, down to three lengths; the one that leaves more drawings apart is kept, the
        shortest on a tie: _give_back returns the walls it took."""
        box = join_boxes(self.ents[n]["box"] for n in members)
        w, h = box[2] - box[0], box[3] - box[1]
        best: tuple[list[list[int]], list[list[int]], list[int]] | None = None
        for share in (0.9, 0.65, 0.45):
            frame = []
            for n in members:
                b = self.ents[n]["box"]
                if self.ents[n]["t"] in ("LINE", "LWPOLYLINE", "POLYLINE", "INSERT") and (
                    b[2] - b[0] > share * w or b[3] - b[1] > share * h
                ):
                    frame.append(n)
            if not frame or len(frame) == len(members):
                continue
            aside = set(frame)
            parts = self._clusters([n for n in members if n not in aside], gap_mm)
            big = [p for p in parts if len(p) >= max(ZONE_MIN, 0.08 * len(parts[0]))]
            if len(big) >= 2 and self._apart(big) and (best is None or len(big) >= len(best[1])):
                best = (parts, big, frame)
        if best is None:
            return None
        self.frames += best[2]
        return best[0]

    def _give_back(self, groups: list[list[int]], gap_mm: float) -> None:
        """A long line set aside that stands inside one drawing is a wall of it, not a frame."""
        boxes = [(g, join_boxes(self.ents[n]["box"] for n in g)) for g in groups if len(g) >= ZONE_MIN]
        boxes.sort(key=lambda gb: (gb[1][2] - gb[1][0]) * (gb[1][3] - gb[1][1]))
        left = []
        for n in self.frames:
            mine = self.ents[n]["box"]
            home = next((g for g, b in boxes if _inside(mine, _grown(b, gap_mm / 2.0 / self.k))), None)
            (left if home is None else home).append(n)
        self.frames = left

    def _unframed(self, groups: list[list[int]], gap_mm: float) -> list[list[int]]:
        """A frame that touches only one of the drawings it goes around stays with that one, whose box then
        swallows the others: its lines are taken away."""
        big = [g for g in groups if len(g) >= ZONE_MIN]
        boxes = {id(g): join_boxes(self.ents[n]["box"] for n in g) for g in big}
        out = []
        for g in groups:
            b = boxes.get(id(g))
            held = [boxes[id(o)] for o in big if o is not g and b and _inside(boxes[id(o)], b)]
            if not held:
                out.append(g)
                continue
            w, h = b[2] - b[0], b[3] - b[1]
            sizes = {n: self.ents[n]["box"] for n in g}
            core = [n for n, e in sizes.items() if e[2] - e[0] <= 0.9 * w and e[3] - e[1] <= 0.9 * h]
            inner = join_boxes(sizes[n] for n in core)
            if inner is None or any(_inside(o, inner) for o in held):
                out.append(g)
                continue
            kept = set(core)
            self.frames += [n for n in g if n not in kept]
            out += self._clusters(core, gap_mm)  # what only the frame held together comes apart
        return out

    def _apart(self, parts: list[list[int]]) -> bool:
        """Whether the parts are drawings side by side and not pieces of one: their boxes barely overlap."""
        boxes = [join_boxes(self.ents[n]["box"] for n in p) for p in parts]
        for a, b in itertools.combinations(boxes, 2):
            w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
            small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
            if w > 0 and h > 0 and w * h > 0.2 * small:
                return False
        return True

    @cached_property
    def zones(self) -> list[dict[str, Any]]:
        """The drawings of the sheet, left to right in rows from the top: id, members, box (drawing units), title,
        kind, why, axes and origin (mm)."""
        cache = self.index.setdefault("zones", {})
        if self.k in cache:
            return cache[self.k]
        self.frames: list[int] = []
        groups = self._unframed(self._separate(self.shown_ents, ZONE_GAP_MM), ZONE_GAP_MM)
        self._give_back(groups, ZONE_GAP_MM)
        fences = self._fences()
        boxes = [join_boxes(self.ents[n]["box"] for n in g) for g in groups]
        side = [max(b[2] - b[0], b[3] - b[1]) * self.k for b in boxes]
        main = [i for i, g in enumerate(groups) if len(g) >= ZONE_MIN and side[i] > 1000.0] or [0]
        reach = ZONE_REACH_MM / self.k
        members = {i: list(groups[i]) for i in main}
        loose: list[int] = []
        # small ones nearest a zone are its notes; a drawing lying inside another's box is a piece of it
        for i, g in enumerate(groups):
            if i in members:
                continue
            near = min(
                main,
                key=lambda j: (
                    _crossed(fences, boxes[i], boxes[j]) > 0, _distance(boxes[i], boxes[j]), boxes[j][2] - boxes[j][0]
                ),
            )  # fmt: skip
            if _distance(boxes[i], boxes[near]) <= reach and not _crossed(fences, boxes[i], boxes[near]):
                members[near] += g
            else:
                loose += g
        for i in sorted(main, key=lambda i: len(groups[i])):
            for j in main:
                if j != i and j in members and i in members and _inside(boxes[i], boxes[j]):
                    members[j] += members.pop(i)
                    break
        zones = [self._zone(sorted(m)) for m in members.values()]
        zones.sort(key=lambda z: -z["box"][3])
        rows: list[list[dict]] = []
        for z in zones:
            row = next((r for r in rows if z["box"][3] > (r[0]["box"][1] + r[0]["box"][3]) / 2.0), None)
            if row is None:
                rows.append([z])
            else:
                row.append(z)
        zones = [z for r in rows for z in sorted(r, key=lambda z: z["box"][0])]
        for n, z in enumerate(zones, 1):
            z["id"] = f"Z{n}"
        self._sheet_titles(zones, loose, fences)
        self._origins(zones)
        self.index["loose"] = loose
        cache[self.k] = zones
        return zones

    def _fences(self) -> list[tuple]:
        """The lines of the frames set aside: what separates one cell of the sheet from the next."""
        return [
            (a, b)
            for n in self.frames
            for p in self.ents[n].get("prims", [])
            if p[0] == "l"
            for a, b in itertools.pairwise(p[2])
        ]

    def _sheet_titles(self, zones: list[dict[str, Any]], loose: list[int], fences: list[tuple]) -> None:
        """Titles written away from their drawing, in its cell of the sheet or in a title strip. A sheet writes
        them all over or all under the drawings: both are tried and the one that names more zones, then the
        nearest, is kept. They beat a title found among a drawing's own texts."""
        found = []
        for t in self.texts(loose):
            text = one_line(t["text"])
            kind = next((k for rx, k in TITLE if rx.search(text)), None)
            if kind and len(text) <= 70 and not NOT_A_TITLE.search(text):
                found.append((t["at"], text, kind))
        best: tuple[int, float, dict[str, tuple[str, str]]] = (0, 0.0, {})
        for over in (False, True):
            pairs = []
            for i, ((x, y), _, _) in enumerate(found):
                for z in zones:
                    x0, y0, x1, y1 = z["box"]
                    w, h = x1 - x0, y1 - y0
                    if not x0 - 0.5 * w <= x <= x1 + 0.5 * w or (y < y1 - 0.1 * h if over else y > y0 + 0.1 * h):
                        continue
                    far = _distance((x, y, x, y), z["box"])
                    if far <= max(w, h):
                        pairs.append((_crossed(fences, (x, y, x, y), z["box"]), far, i, z["id"]))
            taken: set[int] = set()
            got: dict[str, tuple[str, str]] = {}
            total = 0.0
            for lines, far, i, zid in sorted(pairs):
                if lines <= 2 and i not in taken and zid not in got:
                    taken.add(i)
                    got[zid] = found[i][1:]
                    total += far
            if (len(got), -total) > (best[0], -best[1]):
                best = (len(got), total, got)
        named = best[2]
        for z in zones:
            if z["id"] in named:
                z["title"] = named[z["id"]][0]
                z["kind"], z["why"] = self._kind(z["members"], self.texts(z["members"]), *named[z["id"]])

    def _zone(self, members: list[int]) -> dict[str, Any]:
        box = join_boxes(self.ents[n]["box"] for n in members)
        texts = self.texts(members)
        title, words = self._title(texts, box)
        kind, why = self._kind(members, texts, title, words)
        return {
            "members": members,
            "box": box,
            "title": title,
            "kind": kind,
            "why": why,
            "axes": self._axes(members, texts, box),
        }

    def _title(self, texts: list[dict], box: Box) -> tuple[str | None, str | None]:
        """The text that most looks like the drawing's title: a title word, large, near an edge."""
        best = (0.0, None, None)
        tall = max((t["h"] for t in texts), default=0.0) or 1.0
        usual = statistics.median([t["h"] for t in texts if len(t["text"]) > 3] or [0.0])
        for t in texts:
            text = one_line(t["text"])
            if len(text) > 70 or NOT_A_TITLE.search(text) or t["h"] < 1.25 * usual:
                continue  # a title is written larger than the notes around it
            kind = next((k for rx, k in TITLE if rx.search(text)), None)
            if kind is None:
                continue
            h = max(box[3] - box[1], 1e-9)
            edge = min(t["at"][1] - box[1], box[3] - t["at"][1]) / h
            score = 1.0 + 2.0 * t["h"] / tall + max(0.0, 1.0 - 4.0 * max(edge, 0.0)) - 0.02 * len(text)
            if score > best[0]:
                best = (score, text, kind)
        return best[1], best[2]

    def _kind(self, members: list[int], texts: list[dict], title: str | None, named: str | None) -> tuple[str, str]:
        mine = set(members)
        lo, hi = DOOR_RADIUS_MM
        swings = sum(n in mine and lo <= a[2] * self.k <= hi for n, a in self.swings)
        levels = sum(parse_level(t["text"]) is not None for t in texts)
        bits = [f"title {title!r}"] if title else []
        bits += [f"{swings} door swings"] if swings else []
        bits += [f"{levels} level marks"] if levels else []
        if (swings >= 3 and swings >= levels) or (swings >= 2 and levels < 3):
            return "plan", ", ".join(bits)
        if named in ("section", "elevation", "detail"):
            return named, ", ".join(bits)
        if levels >= 3:
            return "section or elevation", ", ".join(bits)
        if named:
            return named, ", ".join(bits)
        return "unknown", ", ".join(bits) or "no title, no door swings, no level marks"

    def _axes(self, members: list[int], texts: list[dict], box: Box) -> dict[str, dict[str, float]]:
        """Grid axes from their bubbles (a short label in a circle): {"x": {label: x}, "y": {label: y}} in drawing
        units. Labels in a horizontal row name vertical axes."""
        circles = []
        for n in members:
            e = self.ents[n]
            if e["t"] == "CIRCLE" or ("block" in e and len(self.index["blocks"][e["block"].lower()]["prims"]) <= 12):
                circles += [
                    p[2] for p in self.prims(e) if p[0] == "a" and p[2][4] > 6.2 and 150 <= p[2][2] * self.k <= 1500
                ]
        marks = []
        for t in texts:
            label = one_line(t["text"]).upper()
            if not AXIS_TEXT.match(label):
                continue
            ring = next((c for c in circles if math.dist(c[:2], t["at"]) <= c[2]), None)
            if ring:
                marks.append((label, ring[0], ring[1], ring[2], t["l"]))
        named = [m for m in marks if self.layer_name(m[4]) and AXIS_LAYER.search(self.layer_name(m[4]))]
        marks = named if len(named) >= 4 else marks  # parking bays and door numbers wear bubbles too
        out: dict[str, dict[str, float]] = {"x": {}, "y": {}}
        for along, across, name in ((1, 2, "x"), (2, 1, "y")):
            rows: list[list[tuple]] = []
            for m in sorted(marks, key=lambda m: m[across]):
                if rows and abs(m[across] - rows[-1][-1][across]) <= m[3] * 0.5:
                    rows[-1].append(m)
                else:
                    rows.append([m])
            for row in sorted(rows, key=len, reverse=True):
                # a row of axes holds different labels of one kind, spread over the drawing
                letters = [m for m in row if m[0][0].isalpha()]
                best = max((letters, [m for m in row if m not in letters]), key=len)
                if len({m[0] for m in best}) < 2 or len({m[0] for m in best}) < len(best):
                    continue
                taken = out["x"] if name == "y" else {}
                at = statistics.median(m[across] for m in best)
                low, high = box[across - 1], box[across + 1]
                if min(at - low, high - at) > 0.25 * (high - low) or any(m[0] in taken for m in best):
                    continue  # axes are labelled along the edges of the drawing, each label in one direction
                for m in best:
                    out[name].setdefault(m[0], m[along])
        return {a: dict(sorted(v.items(), key=lambda kv: kv[1])) for a, v in out.items() if v}

    def _origins(self, zones: list[dict[str, Any]]) -> None:
        """The origin of every zone in mm (see _corner); zones sharing two axes or more
        with the best gridded one take the origin that makes those axes coincide."""
        for z in zones:
            z["origin"] = _corner(z["box"], self.k)
        self._align_by_axes([z for z in zones if z["axes"].get("x") and z["axes"].get("y")])
        self._align_by_walls([z for z in zones if z["kind"] == "plan"])

    @staticmethod
    def _join(z: dict[str, Any], ref: dict[str, Any], shift: tuple[float, float], how: dict[str, Any]) -> None:
        z["origin"] = (ref["origin"][0] + shift[0], ref["origin"][1] + shift[1])
        z["aligned"] = {"to": ref["id"], **how}
        ref.setdefault("aligned", {"to": ref["id"], "by": "reference"})

    def _align_by_walls(self, zones: list[dict[str, Any]]) -> None:
        """Plans without common axes: the shift that puts most corners of walls and columns (the stair and lift
        core, the facade) on top of those of the reference plan, when one shift clearly wins."""
        corners: dict[str, set[tuple[float, float]]] = {}
        for z in zones:
            pts = set()
            for n in z["members"]:
                e = self.ents[n]
                if layer_role(self.layer_name(e["l"])) in ("wall", "column") and e["t"] in (
                    "LINE",
                    "LWPOLYLINE",
                    "INSERT",
                ):
                    for p in self.prims(e):
                        if p[0] == "l" and len(p[2]) <= 12:
                            pts.update((round(x * self.k), round(y * self.k)) for x, y in p[2])
            corners[z["id"]] = set(sorted(pts)[:: max(1, len(pts) // 900)]) if len(pts) > 900 else pts
        usable = [z for z in zones if len(corners[z["id"]]) >= 12]
        if len(usable) < 2:
            return
        ref = next((z for z in usable if "aligned" in z), None) or max(usable, key=lambda z: len(corners[z["id"]]))
        for z in usable:
            if z is ref or "aligned" in z:
                continue
            mine, theirs = corners[z["id"]], corners[ref["id"]]
            votes = Counter((round((a[0] - b[0]) / 20), round((a[1] - b[1]) / 20)) for a in mine for b in theirs)
            (gx, gy), _ = votes.most_common(1)[0]
            near = [
                (a[0] - b[0], a[1] - b[1])
                for a in mine
                for b in theirs
                if abs((a[0] - b[0]) / 20 - gx) <= 1.0 and abs((a[1] - b[1]) / 20 - gy) <= 1.0
            ]
            rival = max((v for k, v in votes.items() if max(abs(k[0] - gx), abs(k[1] - gy)) > 5), default=0)
            small = min(len(mine), len(theirs))
            if len(near) >= max(10, 0.15 * small) and len(near) >= 1.6 * rival:
                shift = (statistics.median(d[0] for d in near), statistics.median(d[1] for d in near))
                self._join(z, ref, shift, {"by": "walls", "corners_matched": len(near), "of": small})

    def _align_by_axes(self, with_axes: list[dict[str, Any]]) -> None:
        if len(with_axes) < 2:
            return
        ref = max(with_axes, key=lambda z: sum(len(v) for v in z["axes"].values()))
        for z in with_axes:
            if z is ref:
                continue
            shift, used, off = [], [], 0.0
            for a in ("x", "y"):
                common = [label for label in z["axes"][a] if label in ref["axes"][a]]
                deltas = [(z["axes"][a][label] - ref["axes"][a][label]) * self.k for label in common]
                if not deltas:
                    break
                mid = statistics.median(deltas)
                agree = [c for c, d in zip(common, deltas, strict=True) if abs(d - mid) <= ALIGN_TOL_MM]
                if len(agree) < max(1, len(common) - 1) or (len(agree) < 2 and len(common) > 1):
                    break
                shift.append(mid)
                used += agree
                off = max([off, *(abs(d - mid) for d in deltas)])
            if len(shift) == 2 and len(used) >= 3:
                self._join(z, ref, tuple(shift), {"by": "axes " + " ".join(used), "worst_mm": num(off)})

    def zone(self, name: str) -> dict[str, Any]:
        for z in self.zones:
            if z["id"].lower() == name.strip().lower():
                return z
        raise CadReadError(f"zone {name!r} does not exist; the zones are {', '.join(z['id'] for z in self.zones)}")

    def view(self, zone: str | None = None, box: Any = None) -> View:
        """What a question is about: a zone, the whole sheet (zone None with several, or "all"), a box of it."""
        z = None
        if zone is not None and zone.strip().lower() != "all":
            z = self.zone(zone)
        elif zone is None and len(self.zones) == 1:
            z = self.zones[0]
        return View(self, z, box)


def _corner(box: Box, k: float) -> tuple[float, float]:
    """The origin of a drawing on its own: the file's, when the drawing stands at it (its coordinates are then the
    ones the author used); else its lower left corner, down to the metre."""
    if _distance(box, (0.0, 0.0, 0.0, 0.0)) * k <= NEAR_ZERO_MM:
        return (0.0, 0.0)
    return (math.floor(box[0] * k / 1000.0) * 1000.0, math.floor(box[1] * k / 1000.0) * 1000.0)


def _distance(a: Box, b: Box) -> float:
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def clip(a: tuple[float, float], b: tuple[float, float], box: Box) -> tuple[tuple, tuple] | None:
    """The part of segment a-b inside the box, or None."""
    t0, t1 = 0.0, 1.0
    for i in (0, 1):
        d = b[i] - a[i]
        lo, hi = box[i] - a[i], box[i + 2] - a[i]
        if abs(d) < 1e-12:
            if lo > 0 or hi < 0:
                return None
            continue
        u, v = sorted((lo / d, hi / d))
        t0, t1 = max(t0, u), min(t1, v)
        if t0 > t1:
            return None
    return (
        (a[0] + (b[0] - a[0]) * t0, a[1] + (b[1] - a[1]) * t0),
        (a[0] + (b[0] - a[0]) * t1, a[1] + (b[1] - a[1]) * t1),
    )


def _crossed(fences: list[tuple], a: Box, b: Box) -> int:
    """How many fence lines cut the way from the middle of a to the nearest point of b, and on to its middle."""
    if not fences:
        return 0
    p = ((a[0] + a[2]) / 2.0, (a[1] + a[3]) / 2.0)
    q = ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)

    def side(u: tuple, v: tuple, w: tuple) -> float:
        return (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])

    return sum(side(p, q, u) * side(p, q, v) < 0 and side(u, v, p) * side(u, v, q) < 0 for u, v in fences if u != v)


def _grown(b: Box, by: float) -> Box:
    return (b[0] - by, b[1] - by, b[2] + by, b[3] + by)


def _inside(a: Box, b: Box) -> bool:
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


class View:
    """The entities of a zone (or of the sheet) in local mm, cut to an optional box [x0, y0, x1, y1]."""

    def __init__(self, sheet: Sheet, zone: dict[str, Any] | None, box: Any = None) -> None:
        self.sheet, self.zone, self.k = sheet, zone, sheet.k
        whole = zone["box"] if zone else join_boxes(z["box"] for z in sheet.zones)
        self.origin: tuple[float, float] = zone["origin"] if zone else _corner(whole, self.k)
        self.full: Box = self.local_box(whole)
        self.box: Box | None = None
        if box is not None:
            try:
                x0, y0, x1, y1 = (float(v) for v in box)
            except (TypeError, ValueError):
                raise CadReadError("box must be [x0, y0, x1, y1] in mm of the zone") from None
            self.box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            if self.box[2] - self.box[0] < 1.0 or self.box[3] - self.box[1] < 1.0:
                raise CadReadError("box is empty: [x0, y0, x1, y1] in mm, at least 1 mm a side")

    def members(self, hidden: bool = False) -> list[int]:
        s = self.sheet
        base = self.zone["members"] if self.zone else s.shown_ents
        if hidden:
            base = [n for n, e in enumerate(s.ents) if e["box"] and (self.zone is None or self._mine(e))]
        if self.box is None:
            return list(base)
        near = ((n, self.local_box(s.ents[n]["box"])) for n in base)
        return [n for n, b in near if _distance(b, self.box) <= 0.0 and (_inside(b, self.box) or self._enters(n))]

    def _enters(self, n: int) -> bool:
        """Whether the linework of entity n really comes into the box, and not only its own box."""
        for p in self.prims(n):
            if p[0] in ("t", "h"):
                b = box_of(ix.prim_points(p))
                if b and _distance(b, self.box) <= 0.0:
                    return True
            elif any(clip(a, b, self.box) for a, b in itertools.pairwise(ix.prim_points(p))):
                return True
        return False

    def _mine(self, e: dict[str, Any]) -> bool:
        b, z = e["box"], self.zone["box"]
        return z[0] <= (b[0] + b[2]) / 2.0 <= z[2] and z[1] <= (b[1] + b[3]) / 2.0 <= z[3]

    def local(self, p: tuple[float, float]) -> tuple[float, float]:
        return (p[0] * self.k - self.origin[0], p[1] * self.k - self.origin[1])

    def local_box(self, b: Box) -> Box:
        return (*self.local((b[0], b[1])), *self.local((b[2], b[3])))

    def drawing(self, p: tuple[float, float]) -> tuple[float, float]:
        return ((p[0] + self.origin[0]) / self.k, (p[1] + self.origin[1]) / self.k)

    @cached_property
    def affine(self) -> ix.Affine:
        return (self.k, 0.0, 0.0, self.k, -self.origin[0], -self.origin[1])

    def prims(self, n: int) -> list[tuple]:
        """The primitives of entity n in local mm."""
        return ix.place(self.sheet.prims(self.sheet.ents[n]), self.affine, 0)

    def frame(self) -> dict[str, Any]:
        """How to read the coordinates of an answer."""
        u = self.sheet.units
        out: dict[str, Any] = {
            "zone": self.zone["id"] if self.zone else "all",
            "coordinates": "mm, local to the zone" if self.zone else "mm, local to the sheet",
            "origin_mm": pt(self.origin),
            "unit": u["unit"],
        }
        if not u["sure"]:
            out["unit_doubt"] = "; ".join(u.get("doubts", []))
        return out

    def axes(self) -> dict[str, dict[str, float | int]]:
        if not self.zone:
            return {}
        return {
            a: {label: num(v * self.k - self.origin[0 if a == "x" else 1]) for label, v in labels.items()}
            for a, labels in self.zone["axes"].items()
        }


# --- texts ---------------------------------------------------------------------------------


def text_kind(text: str) -> str:
    """name (a room, an access), note (slopes, projections, scales), level, area or number."""
    t = one_line(text)
    if parse_level(t) is not None:
        return "level"
    if AREA_TEXT.match(t):
        return "area"
    if DIMENSION_TEXT.match(t) or NUMBER_TEXT.match(t) or not any(c.isalpha() for c in t) or len(t) == 1:
        return "number"
    if ANNOTATION_TEXT.search(t) or SCALE_TEXT.search(t) or len(t) > 60:
        return "note"
    return "name"


@lru_cache(maxsize=2048)
def layer_role(name: str) -> str | None:
    """The role infer and extras read in a layer's name: wall, door, window, room, column, ignore; None without."""
    from .extras import COLUMN_TOKENS, _has_token

    if _has_token(name, COLUMN_TOKENS):
        return "column"
    role = _token_role(name)
    return {"ignore": "annotation", "room": "texts", "other": None}.get(role, role)


__all__ = ["CadReadError", "Sheet", "View", "box_of", "layer_role", "num", "one_line", "pt", "text_kind"]
