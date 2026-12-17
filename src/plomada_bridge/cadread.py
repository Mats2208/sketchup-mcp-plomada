"""0.8: understanding a drawing before modelling it. Five questions, none of them needs SketchUp:

- overview: what is in the file: units and how sure they are, the drawings of the sheet, layers, blocks, names,
  levels; with a zone, that drawing in detail;
- image: a picture of it, with a ruler in the same mm the other answers use;
- query: the entities themselves, by zone, box, layer, type, block or text;
- measure: distances, cuts, rooms and their areas, wall thicknesses, written dimensions against measured ones;
- hypotheses: the walls, openings, rooms, stairs and curves the linework suggests, with evidence and doubts.

Every function takes the path of a DXF or DWG first, only reads it, and returns plain JSON data. Coordinates are
mm local to a zone (see cadread_sheet): what the image's ruler shows is what box, cut, at and points take. Plans
of one building share their origin whenever common axes or walls allow it.

A refusal is a CadReadError whose message says what to change. The drawing is read once and cached by path, size
and date. ``await run("overview", path=...)`` does the same in a child process that a cancellation kills.
"""

from __future__ import annotations

import contextlib
import hashlib
import itertools
import json
from collections import Counter, defaultdict
from typing import Any

from . import cadread_index as ix
from . import cadread_measure as ms
from .cadread_image import draw_view, matches, save
from .cadread_index import CadReadError
from .cadread_query import run_query
from .cadread_sheet import DOOR_RADIUS_MM, Sheet, View, clip, layer_role, num, one_line, pt, text_kind
from .levels import parse_level

FUNCTIONS = ("overview", "image", "query", "measure", "hypotheses", "lines")
Box = list[float] | tuple[float, float, float, float]
BLOCKS_MAX = 30
GUESS_VERSION = 2  # raise it when hypotheses answers differently: stored ones are then ignored
NAMES_MAX = 60


# --- overview ------------------------------------------------------------------------------


def _levels(view: View, texts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The level marks of a view, equal ones together, with the height they are drawn at."""
    found: dict[float, list[tuple[float, float]]] = defaultdict(list)
    for t in texts:
        value = parse_level(t["text"])
        if value is not None and abs(value) < 500.0:
            found[round(value, 2)].append(view.local(t["at"]))
    rows = [{"level_m": v, "marks": len(at), "at": pt(at[0])} for v, at in sorted(found.items())]
    for a, b in itertools.pairwise(rows):
        b["above_previous_mm"] = round((b["level_m"] - a["level_m"]) * 1000.0)
    return rows


def _layers(sheet: Sheet, ids: list[int]) -> list[dict[str, Any]]:
    types: dict[int, Counter[str]] = defaultdict(Counter)
    for n in ids:
        types[sheet.ents[n]["l"]][sheet.ents[n]["t"]] += 1
    rows = []
    for li, kinds in sorted(types.items(), key=lambda kv: -kv[1].total()):
        name = sheet.layer_name(li)
        row: dict[str, Any] = {"name": name, "entities": kinds.total(), "types": dict(kinds.most_common(5))}
        if role := layer_role(name):
            row["reads_like"] = role
        if not sheet.layers[li]["shown"]:
            row["hidden"] = True
        rows.append(row)
    return rows


def _blocks(sheet: Sheet, ids: list[int], most: int = BLOCKS_MAX) -> dict[str, Any]:
    from .extras import GENERIC, _category

    counts: Counter[str] = Counter()
    where: dict[str, int] = {}
    for n in ids:
        e = sheet.ents[n]
        if "block" in e:
            counts[e["block"]] += len(e["m"])
            where.setdefault(e["block"], n)
    rows = []
    for name, count in counts.most_common(most):
        e = sheet.ents[where[name]]
        definition = sheet.index["blocks"][name.lower()]
        row: dict[str, Any] = {"name": name, "count": count}
        if b := definition["box"]:
            m = e["m"][0]
            sx, sy = (m[0] ** 2 + m[1] ** 2) ** 0.5, (m[2] ** 2 + m[3] ** 2) ** 0.5
            row["size_mm"] = [round((b[2] - b[0]) * sx * sheet.k), round((b[3] - b[1]) * sy * sheet.k)]
        role, kind = layer_role(name), _category(name, sheet.layer_name(e["l"]))[0]
        if role in ("door", "window", "column") or kind != GENERIC[0]:
            row["reads_like"] = role if role in ("door", "window", "column") else kind
        row["layer"] = sheet.layer_name(e["l"])
        rows.append(row)
    out: dict[str, Any] = {"different": len(counts), "list": rows}
    if len(counts) > most:
        out["not_listed"] = len(counts) - most
    return out


def _zone_row(sheet: Sheet, z: dict[str, Any]) -> dict[str, Any]:
    b = z["box"]
    row: dict[str, Any] = {
        "id": z["id"],
        "title": z["title"],
        "kind": z["kind"],
        "why": z["why"],
        "size_m": [round((b[2] - b[0]) * sheet.k / 1000.0, 1), round((b[3] - b[1]) * sheet.k / 1000.0, 1)],
        "entities": len(z["members"]),
    }
    if "aligned" in z:
        row["aligned"] = z["aligned"]
    return row


def overview(path: str, zone: str | None = None, units: str = "auto") -> dict[str, Any]:
    """What the drawing holds. Without a zone, the whole file: units with their evidence and doubts, every drawing
    of the sheet (zone) with title, kind and size, layers, blocks and levels. With a zone (or when there is only
    one), that drawing: its axes, names and notes with their place, layers, blocks with their size, levels."""
    sheet = Sheet(path, units)
    view = sheet.view(zone)
    index = sheet.index
    out: dict[str, Any] = {"file": sheet.path.name, "units": sheet.units}
    if view.zone is None:
        out["zones"] = [_zone_row(sheet, z) for z in sheet.zones]
        out["how_to_read"] = (
            "zones are the separate drawings found on the sheet. Plans marked aligned share one origin: the same "
            "[x, y] is the same place of the building in all of them"
        )
        ids = sheet.shown_ents
    else:
        z = view.zone
        out["zone"] = _zone_row(sheet, z)
        out["frame"] = view.frame()
        out["box_mm"] = [num(v) for v in view.full]
        ids = view.members()
        if axes := view.axes():
            out["axes_mm"] = axes
    texts = sheet.texts(ids)
    if view.zone is not None:
        kinds: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for t in texts:
            kinds[text_kind(t["text"])].append(t)
        names = sorted(kinds["name"], key=lambda t: -t["at"][1])
        out["names"] = [[one_line(t["text"]), *pt(view.local(t["at"]))] for t in names[:NAMES_MAX]]
        if len(names) > NAMES_MAX:
            out["names_not_listed"] = len(names) - NAMES_MAX
        if kinds["note"]:
            out["notes"] = [[one_line(t["text"])[:120], *pt(view.local(t["at"]))] for t in kinds["note"][:25]]
        if kinds["area"]:
            out["areas_written"] = [[one_line(t["text"]), *pt(view.local(t["at"]))] for t in kinds["area"][:40]]
        others = Counter(one_line(t["text"]) for t in kinds["number"])
        if others:
            out["numbers_written"] = dict(others.most_common(20))
        members = set(ids)
        low, high = DOOR_RADIUS_MM
        out["door_swings"] = sum(n in members and low <= a[2] * sheet.k <= high for n, a in sheet.swings)
        out["dimensions"] = sum("DIMENSION" in sheet.ents[n]["t"] for n in ids)
    if levels := _levels(view, texts):
        out["levels"] = levels
        if view.zone is not None and view.zone["kind"] != "plan" and len(levels) >= 2:
            # on a section the marks stand at their height: where 0.00 is, and whether the drawing is to scale
            zeros = sorted(r["at"][1] - 1000.0 * r["level_m"] for r in levels)
            middle = zeros[len(zeros) // 2]
            out["level_zero_at_y"] = {
                "y": num(middle),
                "marks_agree_within_mm": num(max(abs(z - middle) for z in zeros)),
            }
    out["layers"] = _layers(sheet, ids)
    hidden = [n for n, e in enumerate(sheet.ents) if not sheet.shown(e)]
    if view.zone is None:
        if hidden:
            out["hidden_layers"] = dict(Counter(sheet.layer_name(sheet.ents[n]["l"]) for n in hidden).most_common())
        if sheet.index.get("loose"):
            out["loose_entities"] = len(sheet.index["loose"])
        papers = [{"layout": s["name"], "viewports": len(s["views"])} for s in index["sheets"] if s["entities"]]
        if papers:
            out["paper_layouts"] = papers
    out["blocks"] = _blocks(sheet, ids, BLOCKS_MAX if view.zone else 20)
    if index["unread"]:
        out["not_read"] = index["unread"]
    if index["notes"]:
        out["reading_notes"] = index["notes"]
    return out


# --- image ---------------------------------------------------------------------------------


def _stem(sheet: Sheet, *what: Any) -> str:
    key = hashlib.sha256(json.dumps([str(sheet.path), *what], default=str).encode()).hexdigest()[:8]
    return f"{''.join(c if c.isalnum() or c in '-_' else '_' for c in sheet.path.stem)[:40]}_{key}"


def image(
    path: str,
    zone: str | None = None,
    box: Box | None = None,
    layers: list[str] | None = None,
    hide: list[str] | None = None,
    highlight: list[str] | None = None,
    show_ids: bool = False,
    marks: list[dict[str, Any]] | None = None,
    texts: bool = True,
    grid_mm: float | None = None,
    side_px: int = 1500,
    units: str = "auto",
    out: str | None = None,
) -> dict[str, Any]:
    """A PNG of a zone, or of a box of it, with a ruler in local mm, a colour per layer and a legend. With several
    zones and none asked, the map of the sheet with every zone framed and named.

    layers and hide filter by name (* wildcards); highlight draws those entities in red; show_ids writes the id of
    every entity (use a small box); marks draws your own notes: {"at": [x, y]}, {"line": [[x, y], ...]} or
    {"box": [...]}, each with an optional "label". The file is written to out, or to the temp folder."""
    sheet = Sheet(path, units)
    if grid_mm is not None and grid_mm < 1.0:
        raise CadReadError("grid_mm must be 1 or more")
    view = sheet.view(zone, box)
    marks = list(marks or [])
    for m in marks:
        if not isinstance(m, dict) or not ({"at", "line", "box"} & set(m)):
            raise CadReadError('each mark needs "at", "line" or "box"')
    is_map = view.zone is None and view.box is None and len(sheet.zones) > 1
    if is_map:
        for z in sheet.zones:
            marks.append({"box": view.local_box(z["box"]), "label": f"{z['id']} {z['title'] or z['kind']}"})
    drawn = draw_view(view, layers, hide, side_px, grid_mm, texts and not is_map, highlight, show_ids, marks)
    png = drawn.pop("png")
    name = _stem(sheet, zone, box, layers, hide, highlight, show_ids, marks, texts, grid_mm, side_px, units)
    where = save(png, name, out)
    return {"path": str(where), "frame": view.frame(), **({"map_of_zones": True} if is_map else {}), **drawn}


# --- query and measure ----------------------------------------------------------------------


def query(
    path: str,
    zone: str | None = None,
    box: Box | None = None,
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
    units: str = "auto",
) -> dict[str, Any]:
    """The entities that pass every filter, grouped by layer, type and block, longest first (texts top to bottom),
    with their geometry in mm. box keeps what really enters it; text ignores case and accents and looks inside
    blocks; inside=True opens blocks and dimensions into their pieces; hidden=True includes layers that are off;
    detail=True writes the outlines of fills and long polylines whole. Blocks say their rotation and mirror.
    next_offset asks for the next page."""
    view = Sheet(path, units).view(zone, box)
    return run_query(view, layers, types, blocks, text, ids, inside, hidden, limit, offset, detail)


def measure(
    path: str,
    zone: str | None = None,
    box: Box | None = None,
    points: list[list[float]] | None = None,
    cut: list[list[float]] | None = None,
    at: list[float] | None = None,
    rooms: bool = False,
    ids: list[str] | None = None,
    spacing: bool = False,
    dimensions: bool = False,
    layers: list[str] | None = None,
    close_gaps: float | None = None,
    units: str = "auto",
) -> dict[str, Any]:
    """Measures; ask one thing or several at once.

    points: distances along them, and the area they close. cut: every line a segment crosses and the space to the
    next (wall thicknesses and clear widths in one go). at: the room around a point: area, contour, doors,
    openings. rooms: every named room that way. ids: length, area and box of entities; of two, the gap between
    them. spacing: how far apart the parallel lines of the wall layers (or of layers) run. dimensions: what the
    written dimensions say against what they measure. layers limits cut and spacing, and for rooms names the
    layers that bound them; close_gaps (mm) is the widest opening closed across to shut a room."""
    view = Sheet(path, units).view(zone, box)
    if view.zone is None and (at or rooms or cut or points) and len(view.sheet.zones) > 1:
        raise CadReadError(f"the sheet holds {len(view.sheet.zones)} drawings: pass zone (overview lists them)")
    out: dict[str, Any] = {"frame": view.frame()}
    if points:
        out["points"] = ms.along(points)
    if cut:
        out["cut"] = ms.cut(view, cut, layers)
    if at:
        out["room"] = ms.room(view, at, layers, close_gaps)
    if rooms:
        out["rooms"] = ms.rooms(view, layers, close_gaps)
    if ids:
        out["entities"] = ms.entities(view, ids)
    if spacing:
        out["spacing"] = ms.spacing(view, layers)
    if dimensions:
        out["dimensions"] = ms.written(view)
    if len(out) == 1:
        raise CadReadError("nothing to measure: pass points, cut, at, rooms, ids, spacing or dimensions")
    return out


# --- lines ----------------------------------------------------------------------------------


def lines(
    path: str, zone: str | None = None, box: Box | None = None, layers: list[str] | None = None, units: str = "auto"
) -> dict[str, Any]:
    """The linework of a zone as plain segments {layer: [[x0, y0, x1, y1], ...]} in its local mm, arcs divided, for
    compare. Layers that are off are left out unless named in layers; those not named still come, in ``others``."""
    sheet = Sheet(path, units)
    view = sheet.view(zone, box)
    if view.zone is None and len(sheet.zones) > 1 and box is None:
        names = ", ".join(f"{z['id']} {z['title'] or z['kind']}" for z in sheet.zones[:12])
        raise CadReadError(f"the sheet holds {len(sheet.zones)} drawings: pass the zone to compare with ({names})")
    chosen: dict[str, list[list[float]]] = defaultdict(list)
    others: dict[str, list[list[float]]] = defaultdict(list)
    off = []
    for n in view.members(hidden=layers is not None):
        seen = sheet.shown(sheet.ents[n])
        for p in view.prims(n):
            if p[0] not in ("l", "a"):
                continue
            name = sheet.layer_name(p[1])
            named = layers is not None and matches(name, layers)
            if not seen and not named:
                continue
            if not seen:
                off.append(name)
            into = chosen if named or layers is None else others
            for a, b in itertools.pairwise(ix.prim_points(p)):
                cut = (a, b) if view.box is None else clip(a, b, view.box)
                if cut and (cut[0][0] - cut[1][0]) ** 2 + (cut[0][1] - cut[1][1]) ** 2 > 1.0:
                    into[name].append([round(v, 2) for q in cut for v in q])
    return {
        "frame": view.frame(),
        "layers": chosen,
        "others": others,
        "roles": {name: layer_role(name) for name in {*chosen, *others}},
        "layers_off": sorted(set(off)),
    }


# --- hypotheses ----------------------------------------------------------------------------


def hypotheses(
    path: str,
    zone: str | None = None,
    box: Box | None = None,
    wall_layers: list[str] | None = None,
    door_layers: list[str] | None = None,
    window_layers: list[str] | None = None,
    thickness: tuple[float, float] | list[float] = (60.0, 600.0),
    picture: bool = False,
    limit: int = 40,
    units: str = "auto",
) -> dict[str, Any]:
    """What the linework suggests: walls, openings and rooms as infer.py deduces them, each with evidence and how
    sure it is; stairs, curves, slanted walls, crossed rectangles (voids, shafts) and notes about other storeys;
    and the doubts: gaps, doors without an opening, lines that pair with nothing, pieces left out. Nothing here has
    to be used. picture=True draws it all over the drawing, the quickest way to see what was missed."""
    from .cadread_guess import guess, overlay
    from .infer import InferOptions, LayerRoles

    sheet = Sheet(path, units)
    view = sheet.view(zone, box)
    if view.zone is None and len(sheet.zones) > 1:
        raise CadReadError(f"the sheet holds {len(sheet.zones)} drawings: pass one zone (overview lists them)")
    low, high = (float(v) for v in thickness)
    if not 10.0 <= low < high <= 2000.0:
        raise CadReadError("thickness must be [thinnest, thickest] in mm, between 10 and 2000")
    if not 1 <= limit <= 400:
        raise CadReadError("limit must be 1 to 400")
    roles = None
    if wall_layers or door_layers or window_layers:
        names = [lay["name"] for lay in sheet.layers]
        for asked in (wall_layers, door_layers, window_layers):
            if asked and not any(matches(n, asked) for n in names):
                raise CadReadError(f"no layer matches {asked}; overview lists them")
        roles = LayerRoles(walls=wall_layers, doors=door_layers, windows=window_layers)
    options = InferOptions(units=sheet.units["unit"], layers=roles, thickness_min=low, thickness_max=high, extras=False)
    what = [
        ix._key(sheet.path),
        zone,
        box,
        wall_layers,
        door_layers,
        window_layers,
        low,
        high,
        limit,
        sheet.k,
        GUESS_VERSION,
    ]
    stored = ix.cache_dir() / f"{hashlib.sha256(json.dumps(what, default=str).encode()).hexdigest()[:24]}.guess.json"
    found: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        found = json.loads(stored.read_text(encoding="utf-8"))
    if found is None:
        found = guess(view, options, limit)
        with contextlib.suppress(OSError):
            stored.parent.mkdir(parents=True, exist_ok=True)
            stored.write_text(json.dumps(found), encoding="utf-8")
            for old in sorted(stored.parent.glob("*.guess.json"), key=lambda f: -f.stat().st_mtime)[60:]:
                old.unlink(missing_ok=True)
    if picture:
        drawn = draw_view(view, faint=True, marks=overlay(view, found))
        where = save(drawn.pop("png"), _stem(sheet, "hypotheses", what))
        found["picture"] = {
            "path": str(where),
            "colours": "walls blue (pale when less sure), doors green, windows cyan, steps orange, doubts red",
            **{k: drawn[k] for k in ("px", "shows_mm", "grid_mm")},
        }
    return found


# --- in a child process ---------------------------------------------------------------------


async def run(function: str, **arguments: Any) -> dict[str, Any]:
    """One of FUNCTIONS in a child process: a cancelled call really stops, however heavy the drawing. The same
    arguments, answer and CadReadError as the function itself."""
    from .worker import ask

    if function not in FUNCTIONS:
        raise CadReadError(f"{function!r} is not one of {', '.join(FUNCTIONS)}")
    answer = await ask("plomada_bridge.cadread_worker", {"function": function, "arguments": arguments})
    if "error" in answer:
        if answer.get("kind") == "CadReadError":
            raise CadReadError(answer["error"])
        broken = RuntimeError(answer["error"])
        broken.add_note(answer.get("trace", ""))
        raise broken
    return answer["result"]


__all__ = ["FUNCTIONS", "CadReadError", "hypotheses", "image", "lines", "measure", "overview", "query", "run"]
