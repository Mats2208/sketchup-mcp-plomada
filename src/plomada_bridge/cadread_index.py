"""0.8: a drawing as plain data, read once and kept: what every cadread function looks at.

build_index reads a DXF or DWG (cadfile and dxf.load_drawing) and keeps every model space entity with its handle,
type, layer, box and geometry. Blocks are stored once and placed with a 2D affine, so a sheet with hundreds of
plants stays small. load_index answers from memory, then from a file in %TEMP%\\plomada-cad-cache keyed by path,
size and date, then from the drawing.

Everything here is in DRAWING units and drawing coordinates; cadread.Sheet scales to mm. The geometry of an entity
is a list of primitives:

    ("l", layer, [(x, y), ...])                     a polyline
    ("a", layer, (cx, cy, r, start, sweep))         an arc, radians, counter-clockwise; sweep 2 pi is a circle
    ("h", layer, [ring, ...], solid)                a hatch or a solid
    ("t", layer, (x, y, height, rotation, text, hx, vy, width))   a text; hx, vy 0..1 is the anchor in its box

layer is an index into index["layers"]; INHERIT inside a block means "the layer of the insert".
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import itertools
import math
import os
import pickle
import re
import tempfile
import textwrap
from collections import Counter, OrderedDict
from pathlib import Path
from typing import Any

INDEX_VERSION = 5  # raise it when the shape of the index changes: old cache files are then ignored
INHERIT = -1
CACHE_FILES = 16  # index files kept in the cache folder
MEMORY_FILES = 4  # indexes kept in memory
MAX_DEPTH = 8
BLOCK_PRIMS_MAX = 20_000  # a block definition with more primitives than this is cut, and said so
PARAGRAPH = re.compile(r"\\p[^;]*?q([cr])")  # \pxqc; centres an MTEXT paragraph, \pxqr; flushes it right
ARC_STEP = math.radians(7.5)

Box = tuple[float, float, float, float]
Affine = tuple[float, float, float, float, float, float]  # x' = a x + c y + e; y' = b x + d y + f
IDENTITY: Affine = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


class CadReadError(ValueError):
    """A refusal a caller can act on: the message says what is wrong and what to do."""


# --- small geometry ------------------------------------------------------------------------


def arc_points(arc: tuple[float, float, float, float, float], step: float = ARC_STEP) -> list[tuple[float, float]]:
    cx, cy, r, t0, sweep = arc
    n = max(2, math.ceil(abs(sweep) / step))
    return [(cx + r * math.cos(t0 + sweep * i / n), cy + r * math.sin(t0 + sweep * i / n)) for i in range(n + 1)]


def prim_points(prim: tuple) -> list[tuple[float, float]]:
    """Points that bound a primitive (and draw it, for a line or an arc)."""
    kind = prim[0]
    if kind == "l":
        return prim[2]
    if kind == "a":
        return arc_points(prim[2])
    if kind == "h":
        return [p for ring in prim[2] for p in ring]
    return text_corners(prim[2])


def text_size(t: tuple) -> tuple[float, float]:
    """Approximate width and height of a text in drawing units (0.62 of the height per character)."""
    rows = t[4].split("\n")
    return max(len(r) for r in rows) * t[2] * 0.62, t[2] * (1.0 + 1.5 * (len(rows) - 1))


def text_corners(t: tuple) -> list[tuple[float, float]]:
    w, h = text_size(t)
    c, s = math.cos(t[3]), math.sin(t[3])
    xs, ys = (-t[5] * w, (1.0 - t[5]) * w), (-t[6] * h, (1.0 - t[6]) * h)
    return [
        (t[0] + x * c - y * s, t[1] + x * s + y * c)
        for x, y in ((xs[0], ys[0]), (xs[1], ys[0]), (xs[1], ys[1]), (xs[0], ys[1]))
    ]


def box_of(points: Any) -> Box | None:
    pts = list(points)
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def join_boxes(boxes: Any) -> Box | None:
    bs = [b for b in boxes if b is not None]
    if not bs:
        return None
    return (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))


def compose(outer: Affine, inner: Affine) -> Affine:
    a, b, c, d, e, f = outer
    A, B, C, D, E, F = inner
    return (a * A + c * B, b * A + d * B, a * C + c * D, b * C + d * D, a * E + c * F + e, b * E + d * F + f)


def apply(m: Affine, p: tuple[float, float]) -> tuple[float, float]:
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


def place(prims: list[tuple], m: Affine, layer: int) -> list[tuple]:
    """The primitives of a block under the affine m, INHERIT resolved to layer. An arc stays an arc under a
    similarity; a stretched one becomes a polyline."""
    sx, sy = math.hypot(m[0], m[1]), math.hypot(m[2], m[3])
    similar = abs(sx - sy) <= 1e-4 * max(sx, sy, 1e-12) and abs(m[0] * m[2] + m[1] * m[3]) <= 1e-4 * max(sx * sy, 1e-12)
    mirror = m[0] * m[3] - m[1] * m[2] < 0
    rot = math.atan2(m[1], m[0])
    out: list[tuple] = []
    for prim in prims:
        kind, li = prim[0], layer if prim[1] == INHERIT else prim[1]
        if kind == "l":
            out.append(("l", li, [apply(m, p) for p in prim[2]]))
        elif kind == "a":
            cx, cy, r, t0, sweep = prim[2]
            if similar:
                x, y = apply(m, (cx, cy))
                start = rot + t0 if not mirror else rot - (t0 + sweep)
                out.append(("a", li, (x, y, r * sx, start % math.tau, sweep)))
            else:
                out.append(("l", li, [apply(m, p) for p in arc_points(prim[2])]))
        elif kind == "h":
            out.append(("h", li, [[apply(m, p) for p in ring] for ring in prim[2]], prim[3]))
        else:
            x, y, h, tr, text, hx, vy, w = prim[2]
            px, py = apply(m, (x, y))
            ux, uy = math.cos(tr), math.sin(tr)
            vx, vyy = m[0] * ux + m[2] * uy, m[1] * ux + m[3] * uy
            out.append(("t", li, (px, py, h * sy, math.atan2(vyy, vx), text, hx, vy, w * sx)))
    return out


# --- reading -------------------------------------------------------------------------------


class _Builder:
    def __init__(self, doc: Any) -> None:
        self.doc = doc
        self.layers: list[dict[str, Any]] = []
        self.at: dict[str, int] = {}
        self.blocks: dict[str, dict[str, Any]] = {}
        self.unread: Counter[str] = Counter()
        self.notes: list[str] = []
        self.open: list[str] = []

    def layer(self, name: str) -> int:
        key = name.lower()
        if key not in self.at:
            lay = self.doc.layers.get(name) if self.doc.layers.has_entry(name) else None
            self.at[key] = len(self.layers)
            self.layers.append(
                {
                    "name": lay.dxf.name if lay is not None else name,
                    "aci": abs(int(lay.dxf.get("color", 7))) if lay is not None else 7,
                    "shown": lay is None or not (lay.is_off() or lay.is_frozen()),
                    "plots": lay is None or lay.dxf.get("plot", 1) != 0,
                }
            )
        return self.at[key]

    def own_layer(self, e: Any, inside: bool) -> int:
        name = e.dxf.get("layer", "0")
        return INHERIT if inside and name == "0" else self.layer(name)

    def block(self, name: str) -> dict[str, Any]:
        """The definition of a block: its primitives (nested blocks placed) in its own coordinates."""
        key = name.lower()
        if key in self.blocks:
            return self.blocks[key]
        entry: dict[str, Any] = {"name": name, "prims": [], "box": None, "types": {}, "inner": {}}
        if key in self.open or len(self.open) > MAX_DEPTH or name not in self.doc.blocks:
            return entry
        self.open.append(key)
        types: Counter[str] = Counter()
        inner: Counter[str] = Counter()
        for e in self.doc.blocks.get(name):
            types[e.dxftype()] += 1
            if e.dxftype() == "INSERT":
                inner[e.dxf.name] += 1
            if len(entry["prims"]) > BLOCK_PRIMS_MAX:
                self.notes.append(f"block {name!r} is very heavy: only its first {BLOCK_PRIMS_MAX} pieces were read")
                break
            entry["prims"].extend(self.prims(e, self.own_layer(e, True), True))
        self.open.pop()
        entry["types"], entry["inner"] = dict(types), dict(inner)
        entry["box"] = box_of(p for prim in entry["prims"] if prim[0] != "t" for p in prim_points(prim)) or box_of(
            p for prim in entry["prims"] for p in prim_points(prim)
        )
        self.blocks[key] = entry
        return entry

    @staticmethod
    def affines(e: Any) -> list[Affine]:
        out = []
        for ins in e.multi_insert() if e.mcount > 1 else (e,):
            m = ins.matrix44()
            out.append(tuple(float(m[i]) for i in ((0, 0), (0, 1), (1, 0), (1, 1), (3, 0), (3, 1))))
        return out

    def prims(self, e: Any, li: int, inside: bool = False) -> list[tuple]:
        """The primitives of one entity; an entity ezdxf cannot read is counted in unread, never fatal."""
        try:
            return self._prims(e, li, inside)
        except Exception as exc:
            self.unread[f"{e.dxftype()} ({type(exc).__name__})"] += 1
            return []

    def _prims(self, e: Any, li: int, inside: bool) -> list[tuple]:
        kind = e.dxftype()
        if kind == "LINE":
            a, b = e.dxf.start, e.dxf.end
            return [("l", li, [(a.x, a.y), (b.x, b.y)])]
        if kind in ("ARC", "CIRCLE"):
            from .infer import _arc_geometry

            (cx, cy), r, t0, sweep = _arc_geometry(e)
            return [("a", li, (cx, cy, r, t0, sweep))]
        if kind in ("LWPOLYLINE", "POLYLINE"):
            if kind == "POLYLINE" and not (e.is_2d_polyline or e.is_3d_polyline):
                return self.children(e, li, inside)
            return self.polyline(e, li)
        if kind == "INSERT":
            definition = self.block(e.dxf.name)
            out = [p for m in self.affines(e) for p in place(definition["prims"], m, li)]
            for att in e.attribs:
                if not att.is_invisible:
                    out.extend(self.prims(att, li if att.dxf.layer == "0" else self.layer(att.dxf.layer), inside))
            return out
        if kind in ("TEXT", "ATTRIB", "MTEXT"):
            return self.text(e, li)
        if kind == "ATTDEF":
            return []  # the prompt of a block definition; the insert carries the value
        if kind in ("ELLIPSE", "SPLINE"):
            return self.curve(e, li)
        if kind in ("HATCH", "MPOLYGON"):
            return self.hatch(e, li)
        if kind in ("SOLID", "TRACE", "3DFACE"):
            return [("h", li, [[(p.x, p.y) for p in e.wcs_vertices()]], kind != "3DFACE")]
        if kind == "LEADER":
            return [("l", li, [(p[0], p[1]) for p in e.vertices])]
        if kind == "POINT":
            p = e.dxf.location
            return [("l", li, [(p.x, p.y), (p.x, p.y)])]
        if kind in ("DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "MLINE", "MULTILEADER", "MLEADER"):
            return self.children(e, li, inside)
        self.unread[kind] += 1
        return []

    def children(self, e: Any, li: int, inside: bool) -> list[tuple]:
        out: list[tuple] = []
        for ch in e.virtual_entities():
            name = ch.dxf.get("layer", "0")
            if ch.dxftype() != "POINT":
                out.extend(self.prims(ch, li if name == "0" else self.layer(name), inside))
        return out

    @staticmethod
    def polyline(e: Any, li: int) -> list[tuple]:
        from .infer import _bulge_arc

        flip = e.dxf.extrusion.z < 0
        if e.dxftype() == "LWPOLYLINE":
            raw = [(float(x), float(y), float(b)) for x, y, b in e.get_points("xyb")]
            closed = bool(e.closed)
        else:
            raw = [(v.dxf.location.x, v.dxf.location.y, v.dxf.get("bulge", 0.0)) for v in e.vertices]
            closed = bool(e.is_closed)
        if flip:
            raw = [(-x, y, -b) for x, y, b in raw]
        ring = [*raw, raw[0]] if closed and raw else raw
        pts = [ring[0][:2]] if ring else []
        for (x0, y0, b), (x1, y1, _) in itertools.pairwise(ring):
            if abs(b) > 1e-9 and math.dist((x0, y0), (x1, y1)) > 1e-9:
                c, r, t0, sweep = _bulge_arc((x0, y0), (x1, y1), b)
                arc = arc_points((*c, r, t0, sweep))
                pts.extend((arc if b > 0 else arc[::-1])[1:])
            else:
                pts.append((x1, y1))
        return [("l", li, pts)] if len(pts) > 1 else []

    @staticmethod
    def curve(e: Any, li: int) -> list[tuple]:
        if e.dxftype() == "ELLIPSE":
            major = e.dxf.major_axis
            r, ratio = math.hypot(major.x, major.y), float(e.dxf.ratio)
            c = e.dxf.center
            if ratio > 0.98 and e.dxf.extrusion.z > 0:
                sweep = (float(e.dxf.end_param) - float(e.dxf.start_param)) % math.tau or math.tau
                t0 = math.atan2(major.y, major.x) + float(e.dxf.start_param)
                return [("a", li, (c.x, c.y, r * (1.0 + ratio) / 2.0, t0, sweep))]
            t0 = float(e.dxf.start_param)
            sweep = (float(e.dxf.end_param) - t0) % math.tau or math.tau
            n = max(4, math.ceil(sweep / ARC_STEP))
            return [("l", li, [(p.x, p.y) for p in e.vertices([t0 + sweep * i / n for i in range(n + 1)])])]
        box = box_of((float(p[0]), float(p[1])) for p in [*e.control_points, *e.fit_points])
        size = max(box[2] - box[0], box[3] - box[1]) if box else 1.0
        return [("l", li, [(p.x, p.y) for p in e.flattening(max(size * 0.003, 1e-9))])]

    @staticmethod
    def hatch(e: Any, li: int) -> list[tuple]:
        from ezdxf import path as ezpath

        rings = []
        for p in ezpath.from_hatch(e):
            ctrl = box_of((v.x, v.y) for v in p.control_vertices())
            if ctrl is None:
                continue
            size = max(ctrl[2] - ctrl[0], ctrl[3] - ctrl[1], 1e-9)
            pts = [(v.x, v.y) for v in p.flattening(size * 0.005)]
            if len(pts) > 2:
                rings.append(pts)
        return [("h", li, rings, bool(e.dxf.get("solid_fill", 0)))] if rings else []

    @staticmethod
    def text(e: Any, li: int) -> list[tuple]:
        if e.dxftype() == "MTEXT":
            raw = e.plain_text(split=False)
            at, h = e.dxf.insert, float(e.dxf.get("char_height", 0.0) or 0.0)
            ap = int(e.dxf.get("attachment_point", 1)) - 1
            hx, vy = (ap % 3) / 2.0, 1.0 - (ap // 3) / 2.0
            rot, width = math.radians(e.get_rotation()), float(e.dxf.get("width", 0.0) or 0.0)
            x, y = at.x, at.y
            if width > 0.0 and (asked := PARAGRAPH.search(e.text)):  # a paragraph centred or flushed in its column
                where = {"c": 0.5, "r": 1.0}[asked.group(1)]
                x, y = x + (where - hx) * width * math.cos(rot), y + (where - hx) * width * math.sin(rot)
                hx = where
            if width > 0.0 and h > 0.0:
                room = max(8, int(1.15 * width / (0.5 * h)))
                raw = "\n".join(
                    w for row in raw.split("\n") for w in (textwrap.wrap(row, room, break_long_words=False) or [""])
                )
        else:
            raw = e.plain_text()
            hal, val = int(e.dxf.get("halign", 0)), int(e.dxf.get("valign", 0))
            at = e.dxf.get("align_point") if (hal or val) and e.dxf.hasattr("align_point") else e.dxf.insert
            at = e.ocs().to_wcs(at)
            x, y = at.x, at.y
            h = float(e.dxf.get("height", 0.0) or 0.0)
            hx = {1: 0.5, 2: 1.0, 4: 0.5}.get(hal, 0.0)
            vy = 0.5 if hal == 4 else {2: 0.5, 3: 1.0}.get(val, 0.0)
            rot, width = math.radians(float(e.dxf.get("rotation", 0.0) or 0.0)), 0.0
        raw = raw.replace("\\U+00B2", "²").replace("\\U+00b2", "²").replace("\r", "")
        raw = "\n".join(row.strip() for row in raw.strip().split("\n"))
        return [("t", li, (x, y, h, rot, raw, hx, vy, width))] if raw else []

    def entity(self, e: Any, n: int) -> dict[str, Any]:
        """One model space entity: id (its handle), t(ype), l(ayer), box, and what its type adds."""
        kind = e.dxftype()
        li = self.layer(e.dxf.get("layer", "0"))
        out: dict[str, Any] = {"id": e.dxf.get("handle") or f"#{n}", "t": kind, "l": li}
        if kind == "INSERT":
            definition = self.block(e.dxf.name)
            ms = self.affines(e)
            p = e.ocs().to_wcs(e.dxf.insert)
            out |= {"block": e.dxf.name, "at": (p.x, p.y), "m": ms}
            attribs = [a for a in e.attribs if not a.is_invisible]
            if attribs:
                out["tags"] = {a.dxf.tag: a.plain_text() for a in attribs if a.plain_text().strip()}
                out["prims"] = [
                    p for a in attribs for p in self.prims(a, li if a.dxf.layer == "0" else self.layer(a.dxf.layer))
                ]
            corners = definition["box"]
            if corners:
                x0, y0, x1, y1 = corners
                # tight when turned: the box of the placed points, not of the placed box
                turned = any(abs(m[1]) > 1e-9 and abs(m[0]) > 1e-9 for m in ms)
                pts = (
                    [p for prim in definition["prims"] if prim[0] != "t" for p in prim_points(prim)] if turned else []
                ) or [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
                out["box"] = box_of(apply(m, p) for m in ms for p in pts)
            else:
                out["box"] = box_of(p for prim in out.get("prims", []) for p in prim_points(prim)) or (
                    p.x,
                    p.y,
                    p.x,
                    p.y,
                )
            return out
        prims = self.prims(e, li)
        out["prims"] = prims
        out["box"] = box_of(p for prim in prims for p in prim_points(prim))
        if kind in ("LWPOLYLINE", "POLYLINE") and prims:
            out["closed"] = bool(e.closed if kind == "LWPOLYLINE" else e.is_closed)
            out["bulged"] = bool(e.has_arc)
        elif kind in ("HATCH", "MPOLYGON"):
            out["pattern"] = "SOLID" if e.dxf.get("solid_fill", 0) else str(e.dxf.get("pattern_name", ""))
        elif "DIMENSION" in kind:
            out |= self.dimension(e)
        return out

    @staticmethod
    def dimension(e: Any) -> dict[str, Any]:
        out: dict[str, Any] = {"override": e.dxf.get("text", "") or "", "lfac": 1.0}
        with contextlib.suppress(Exception):
            out["lfac"] = float(e.override().get("dimlfac", 1.0) or 1.0)
        with contextlib.suppress(Exception):
            value = e.get_measurement()
            out["measured"] = float(value) if isinstance(value, (int, float)) else None
        out["dimtype"] = int(e.dimtype)
        out["ends"] = [(e.dxf.get(a).x, e.dxf.get(a).y) for a in ("defpoint2", "defpoint3") if e.dxf.hasattr(a)]
        return out


def build_index(path: Path) -> dict[str, Any]:
    """The whole drawing as plain data (see the module docstring); reads the file, never writes it."""
    from .dxf import DxfPlanError, load_drawing

    try:
        doc = load_drawing(path)
    except DxfPlanError as exc:
        raise CadReadError(str(exc)) from None
    b = _Builder(doc)
    ents = [b.entity(e, n) for n, e in enumerate(doc.modelspace())]
    used = {e["block"].lower() for e in ents if "block" in e}
    sheets = []
    for lay in doc.layouts:
        if lay.name == "Model":
            continue
        views = []
        for v in lay.query("VIEWPORT"):
            if v.dxf.get("id", 0) == 1 or v.dxf.get("status", 1) == 0 or not v.dxf.get("view_height", 0):
                continue
            h = float(v.dxf.view_height)
            w = h * float(v.dxf.width) / max(float(v.dxf.height), 1e-9)
            c, t = v.dxf.get("view_center_point"), v.dxf.get("view_target_point")
            cx, cy = (c.x + (t.x if t else 0.0)), (c.y + (t.y if t else 0.0))
            views.append((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
        sheets.append({"name": lay.name, "entities": len(lay), "views": views})
    return {
        "version": INDEX_VERSION,
        "dxf": doc.dxfversion,
        "insunits": int(doc.header.get("$INSUNITS", 0) or 0),
        "layers": b.layers,
        "all_layers": len(doc.layers),
        "blocks": {k: v for k, v in b.blocks.items() if k in used},
        "ents": ents,
        "sheets": sheets,
        "unread": dict(b.unread),
        "notes": sorted(set(b.notes)),
    }


# --- cache ---------------------------------------------------------------------------------


class _PlainUnpickler(pickle.Unpickler):
    """The index is lists, dicts, tuples, numbers and texts; anything else in the file is refused."""

    def find_class(self, module: str, name: str) -> Any:
        raise pickle.UnpicklingError(f"{module}.{name} has no place in a cadread cache")


_memory: OrderedDict[str, dict[str, Any]] = OrderedDict()


def cache_dir() -> Path:
    return Path(os.environ.get("PLOMADA_CAD_CACHE") or Path(tempfile.gettempdir()) / "plomada-cad-cache")


def _key(path: Path) -> str:
    st = path.stat()
    text = f"{INDEX_VERSION}|{os.path.normcase(path.resolve())}|{st.st_size}|{st.st_mtime_ns}"
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def load_index(path: str | Path) -> dict[str, Any]:
    """The index of the drawing at path, from memory, from the cache folder or read now. A file changed on disk
    is read again; a cache that cannot be read or written is skipped."""
    p = Path(path)
    if not p.is_file():
        raise CadReadError(f"path {str(p)!r} is not a file")
    if p.suffix.lower() not in (".dxf", ".dwg"):
        raise CadReadError(f"{p.name} is not a .dxf or .dwg file")
    key = _key(p)
    if key in _memory:
        _memory.move_to_end(key)
        return _memory[key]
    folder = cache_dir()
    stored = folder / f"{key}.idx"
    index: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        index = _PlainUnpickler(io.BytesIO(stored.read_bytes())).load()
        os.utime(stored)
    if index is None or index.get("version") != INDEX_VERSION:
        index = build_index(p)
        with contextlib.suppress(OSError):
            folder.mkdir(parents=True, exist_ok=True)
            part = folder / f"{key}.{os.getpid()}.part"
            part.write_bytes(pickle.dumps(index, protocol=5))
            part.replace(stored)
            for old in sorted(folder.glob("*.idx"), key=lambda f: -f.stat().st_mtime)[CACHE_FILES:]:
                old.unlink(missing_ok=True)
    _memory[key] = index
    while len(_memory) > MEMORY_FILES:
        _memory.popitem(last=False)
    return index
