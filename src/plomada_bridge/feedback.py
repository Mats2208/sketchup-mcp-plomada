"""look, measure, inspect and compare: what the agent asks after it made something, on any model.

They change nothing in the model and judge nothing: they show, measure and point. server.py registers them.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

from . import compare as cmp
from .boxes import SPACE, Frame, PlanBox, SpaceBox
from .compare_image import picture
from .contact import finish, jpeg, new_folder
from .errors import BridgeError, describe
from .rubyrun import keep_alive

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
SURVEY_TIMEOUT_S = 90.0
LOOK_TIMEOUT_S = 240.0
WHERE_SHOWN = 5  # examples of one kind of problem in the answer; the file has them all
ROWS_SHOWN = 30  # differences in the answer of compare
MEASURES_PER_CALL = 40

SELECTOR = (
    'a piece by name ("Sofa", "N00_*", "House/door*" = a door* inside House, at any depth), "tag:Walls" or '
    '"id:123" (persistent id)'
)
Point = Annotated[list[float], Field(min_length=3, max_length=3)]
Side = Literal["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]
Pieces = str | int | list[str | int]


class Cut(BaseModel):
    """A section plane: axis and at, or any plane by point and normal."""

    model_config = ConfigDict(extra="forbid")
    axis: Literal["x", "y", "z"] | None = None
    at: Annotated[float | None, Field(description="mm, where the plane crosses the axis (world, not over a floor)")] = (
        None
    )
    look: Annotated[
        Literal["east", "west", "north", "south", "down", "up"] | None,
        Field(description="what stays: the side you look at; default west for x, north for y, down for z"),
    ] = None
    point: Annotated[Point | None, Field(description="a point of a free plane")] = None
    normal: Annotated[Point | None, Field(description="its normal, toward what stays")] = None


class Sun(BaseModel):
    """A sun of your own. Left out, it comes over the left shoulder of each view, 42 degrees high."""

    model_config = ConfigDict(extra="forbid")
    from_: Annotated[
        Side | float | None,
        Field(alias="from", description="where it comes from; degrees are clockwise from +y"),
    ] = None
    height: Annotated[float | None, Field(ge=0, le=85, description="degrees over the horizon")] = None
    time: Annotated[
        str | None,
        Field(description='"MM-DD HH:MM" in the place and with the north of the model, in place of from and height'),
    ] = None
    shadows: Annotated[bool, Field(description="cast them")] = True
    light: Annotated[float | None, Field(ge=0, le=100, description="strength of the sun; default 72")] = None
    dark: Annotated[float | None, Field(ge=0, le=100, description="light in the shade; default 48")] = None


Lit = Literal["even", "sun", "model"] | Sun


class LookView(BaseModel):
    """One view. Give eye and target, or from, or scene, or just a cut."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    name: Annotated[str | None, Field(max_length=60, description="label of the image and its file")] = None
    from_: Annotated[
        str | None,
        Field(
            alias="from",
            description="front (= seen from the south), back, left, right, north, south, east, west, top, bottom: "
            "parallel, with rulers; aerial, aerial_se, aerial_ne, aerial_nw: perspective; current: the user's camera",
        ),
    ] = None
    eye: Annotated[Point | None, Field(description="camera position, mm; eye height is about 1600 over the floor")] = (
        None
    )
    target: Annotated[Point | None, Field(description="what it looks at, mm")] = None
    fov: Annotated[float | None, Field(gt=0, le=150, description="vertical degrees; default 60 with eye")] = None
    scene: Annotated[str | None, Field(description="an existing scene")] = None
    cut: Annotated[Cut | None, Field(description="alone it is seen square on; with from or eye, from there")] = None
    fit: Annotated[
        Frame,
        Field(description=f"what fills the frame: pieces, or a box {SPACE} in mm; default all that shows"),
    ] = None
    only: Annotated[Pieces | None, Field(description="show only these pieces")] = None
    hide: Annotated[Pieces | None, Field(description="hide these pieces")] = None
    style: Literal["shaded", "line", "mono", "xray"] | None = None
    light: Lit | None = None


class Measurement(BaseModel):
    """Exactly one of between, at, passage, along or size."""

    model_config = ConfigDict(extra="forbid")
    name: Annotated[str | None, Field(max_length=60, description="label, echoed back")] = None
    between: Annotated[
        list[Pieces | Point] | None,
        Field(min_length=2, max_length=2, description="two pieces or points: shortest distance and gap per axis"),
    ] = None
    at: Annotated[
        Point | None,
        Field(
            description="a point in the air: clear space around it along x, y and z. In the middle of an opening, with "
            "of = the walls: its width, sill and head"
        ),
    ] = None
    passage: Annotated[
        Point | None,
        Field(description="a point in a corridor or a doorway: the narrowest way through, and the headroom"),
    ] = None
    along: Annotated[
        list[Point] | None,
        Field(
            min_length=2,
            max_length=2,
            description="from a point to another: what the line goes through, with thicknesses and the air between. "
            "Straight down through a house: floor heights, slabs, clear heights",
        ),
    ] = None
    size: Annotated[Pieces | None, Field(description="pieces: box, area, volume, thickness")] = None
    of: Annotated[Pieces | None, Field(description="only these pieces count (at, passage, along)")] = None
    ignore: Annotated[Pieces | None, Field(description="these do not count (doors, rugs...)")] = None
    reach: Annotated[float | None, Field(gt=0, description="mm a ray may travel; default 50000")] = None
    heights: Annotated[
        list[float] | None,
        Field(min_length=2, max_length=2, description="passage: mm over the floor to look at; default [50, 2000]"),
    ] = None


def given(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(by_alias=True, exclude_none=True)


def lines(value: Any, indent: int = 0, wide: int = 250) -> str:
    """JSON with short things on one line: cheap to read, still JSON."""
    flat = json.dumps(value, ensure_ascii=False)
    if len(flat) + indent <= wide or not isinstance(value, dict | list) or not value:
        return flat
    pad = " " * (indent + 1)
    if isinstance(value, dict):
        rows = [f"{pad}{json.dumps(k, ensure_ascii=False)}: {lines(v, indent + 1, wide)}" for k, v in value.items()]
        return "{\n" + ",\n".join(rows) + "\n" + " " * indent + "}"
    if all(not isinstance(v, dict | list) for v in value):
        return flat
    return "[\n" + ",\n".join(pad + lines(v, indent + 1, wide) for v in value) + "\n" + " " * indent + "]"


def text(value: Any) -> TextContent:
    return TextContent(type="text", text=lines(value))


def picture_of(data: bytes) -> Any:
    return Image(data=data, format="jpeg").to_image_content()


def write_json(folder: Path, name: str, value: Any) -> str:
    path = folder / name
    path.write_text(lines(value), encoding="utf-8", newline="\n")
    return path.as_posix()


def look_rows(images: list[dict[str, Any]], style: str) -> list[dict[str, Any]]:
    """One short row per image: the file name in place of the path, what is not obvious about it."""
    out = []
    for row in images:
        new = {"name": row["name"], "file": Path(row["path"]).name}
        if row["style"] != style:
            new["style"] = row["style"]
        if frame := row.get("frame"):
            new["shows_mm"] = {f[0]: [round(f[1]), round(f[2])] for f in (frame["u"], frame["v"])}
        new |= {k: row[k] for k in ("eye_mm", "target_mm", "light", "notes") if k in row}
        out.append(new)
    return out


def shorten_survey(out: dict[str, Any], limit: int) -> dict[str, Any]:
    """The answer of inspect: a few examples per problem and the first items; everything goes to a file."""
    found = (out.get("problems") or {}).get("found", [])
    items = out.get("items", [])
    if len(items) > limit or any(len(p["where"]) > WHERE_SHOWN for p in found):
        full = write_json(new_folder("inspect"), "inspect.json", out)
        out = dict(out)
        if found:
            rows = [{**p, "where": p["where"][:WHERE_SHOWN]} for p in found]
            out["problems"] = {**out["problems"], "found": rows}
        if len(items) > limit:
            out["items"] = items[:limit]
            out["items_not_listed"] = len(items) - limit
        out["everything_in"] = full
    return out


def detail_rows(details: list[dict[str, Any]]) -> dict[str, Any]:
    """{why: [{n, say, box}, ...]}: the details by what explains them."""
    out: dict[str, Any] = {}
    for d in details:
        out.setdefault(d["why"], []).append({k: d[k] for k in ("n", "say", "box", "pieces") if k in d})
    return out


def register(mcp: MCPServer, b: Any, guard: Callable[..., Any]) -> None:
    async def ask(tool: str, method: str, params: dict[str, Any], timeout: float, ctx: Context | None = None) -> Any:
        """A read that may take a while: nothing in the model changes, so a stale socket may be retried."""

        async def progress(done: float, total: float | None, message: str | None) -> None:
            if ctx is not None:
                await ctx.report_progress(done, total, message)

        try:
            return await b.client.call(
                method,
                params,
                read_only=True,
                timeout=timeout,
                deadline_ms=int(timeout * 1000),
                on_progress=progress if ctx is not None else None,
            )
        except BridgeError as err:
            raise ToolError(describe(err, tool)) from None

    async def awake(tool: str) -> None:
        """Connects (and moves to the one SketchUp left, when the one in use is gone) with the bridge's own rules."""
        await b.read(tool, "status", {})

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def look(
        ctx: Context,
        views: Annotated[
            list[str | LookView] | None,
            Field(
                min_length=1,
                max_length=24,
                description='strings or objects. Strings: "front", "top", "aerial_se", "z@1650" (plan cut at that '
                'world height), "x@6600:west" (section, what stays is west), "aerial+z@4650" (opened from above), '
                '"scene:Name", "scenes" (all of them). Default one aerial',
            ),
        ] = None,
        only: Annotated[Pieces | None, Field(description="in every view, show only these: " + SELECTOR)] = None,
        hide: Annotated[Pieces | None, Field(description="in every view, hide these")] = None,
        style: Annotated[
            Literal["shaded", "line", "mono", "xray"],
            Field(description="shaded: materials; line: black hidden-line drawing; mono: no materials; xray"),
        ] = "shaded",
        light: Annotated[
            Lit,
            Field(
                description="even: soft daylight without shadows, floors and rooms readable; sun: the same side, with "
                "cast shadows; model: the model's own sun and shadows; or an object"
            ),
        ] = "even",
        width: Annotated[int, Field(ge=64, le=4096, description="px of each image")] = 960,
        height: Annotated[int, Field(ge=64, le=4096, description="px of each image")] = 640,
        dir: Annotated[str | None, Field(description="folder for the images; default one in %TEMP%")] = None,
    ) -> CallToolResult:
        """Sees any model from several named cameras in one call: sides, corners, eye level, cuts, scenes, pieces on
        their own. Answers one light contact sheet and the file of each image. Parallel views and cuts carry rulers
        in model mm, so a place in the image is a coordinate. What dwarfs the rest (a lawn, neighbours) is left out
        of the frame and the notes say so; fit chooses. Nothing in the model, its camera, its sun or its undo list
        changes."""
        folder = Path(dir) if dir else new_folder("look")
        wanted = [v if isinstance(v, str) else given(v) for v in views or ["aerial"]]
        params: dict[str, Any] = {"views": wanted, "dir": folder.as_posix(), "width": width, "height": height}
        lit = given(light) if isinstance(light, Sun) else light
        params |= {k: v for k, v in {"only": only, "hide": hide, "style": style, "light": lit}.items() if v is not None}
        await awake("look")
        out = await ask("look", "look", params, LOOK_TIMEOUT_S, ctx)
        data = finish(out["images"])
        answer: dict[str, Any] = {"folder": folder.as_posix(), "images": look_rows(out["images"], style)}
        if len(out["images"]) > 1:
            (folder / "sheet.jpg").write_bytes(data)
            answer["sheet"] = "sheet.jpg"
        said = Counter(n for row in out["images"] for n in row.get("notes", []))
        if shared := [n for n, times in said.items() if times > 1]:
            answer["notes"] = shared
            for row in answer["images"]:
                if left := [n for n in row.pop("notes", []) if n not in shared]:
                    row["notes"] = left
        answer |= {k: out[k] for k in ("shadows_in_model", "hidden_tags") if out.get(k)}
        return CallToolResult(content=[text(answer), picture_of(data)])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def measure(
        items: Annotated[list[Measurement], Field(min_length=1, max_length=40, description="several in one call")],
    ) -> CallToolResult:
        """Measures the real geometry, in mm, whoever made it: distance between pieces or points, the clear space at
        a point (an opening's width, sill and head), the narrowest way through a corridor with its headroom, what a
        line goes through (storey heights, wall and slab thickness), and the size, area, volume and thickness of
        pieces. Hidden pieces do not count."""
        await awake("measure")
        return CallToolResult(
            content=[text(await ask("measure", "measure", {"items": [given(m) for m in items]}, SURVEY_TIMEOUT_S))]
        )

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def inspect(
        what: Annotated[Pieces | None, Field(description="only these pieces and what is in them: " + SELECTOR)] = None,
        inside: Annotated[
            SpaceBox | None, Field(description=f"only what reaches this box, {SPACE} in mm; box_mm as answered will do")
        ] = None,
        depth: Annotated[int, Field(ge=1, le=10, description="levels of nesting listed in items")] = 1,
        checks: Annotated[
            bool
            | list[
                Literal[
                    "open_solids",
                    "empty",
                    "duplicates",
                    "overlaps",
                    "floating",
                    "hidden",
                    "origin",
                    "loose",
                    "far",
                    "tiny",
                ]
            ],
            Field(description="what to look for; true: all, false: only the inventory"),
        ] = True,
        limit: Annotated[int, Field(ge=0, le=300, description="items listed in the answer")] = 40,
    ) -> CallToolResult:
        """What is in the model and what looks wrong in it, at any depth: totals per tag, then observations with a
        place (pieces that do not close, copies on top of each other, pieces running into each other, pieces in the
        air, tags switched off, things left at the origin), then the items. They are observations, not errors: some
        are meant. Short here; a file has everything."""
        params: dict[str, Any] = {"depth": depth, "checks": checks}
        params |= {k: v for k, v in {"what": what, "inside": inside}.items() if v is not None}
        await awake("inspect")
        out = await ask("inspect", "inspect", params, SURVEY_TIMEOUT_S)
        return CallToolResult(content=[text(shorten_survey(out, limit))])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def compare(
        ctx: Context,
        path: Annotated[
            str | None, Field(description="the drawing: .dxf, .dwg or a plan .json (PlanInput: walls, openings)")
        ] = None,
        plan: Annotated[dict[str, Any] | None, Field(description="or the plan itself, mm")] = None,
        elevation: Annotated[
            float | None, Field(description="mm of that floor in the model; default the plan's storey, else 0")
        ] = None,
        cut: Annotated[float, Field(gt=0, le=10_000, description="mm over the floor where the model is cut")] = 1200.0,
        what: Annotated[
            Pieces | None, Field(description="the pieces to compare; default those named or tagged like walls")
        ] = None,
        zone: Annotated[
            str | None,
            Field(
                description="DXF: the drawing of the sheet to compare with, as cad_overview names it (Z1...). Its "
                "coordinates are those of the cad_ tools: a model made in them lands by itself"
            ),
        ] = None,
        box: PlanBox = None,
        layers: Annotated[
            list[str] | None,
            Field(
                description="DXF: compare the lines of these layers (* allowed), say walls, columns and windows; "
                "default the plan in it, else walls"
            ),
        ] = None,
        units: Literal["auto", "mm", "cm", "dm", "m", "in", "ft"] = "auto",
        tolerance: Annotated[float, Field(gt=0, le=500, description="mm a difference must pass to be listed")] = 20.0,
        align: Annotated[
            Literal["auto", "none"] | list[float],
            Field(
                description="auto: if the origins differ, the drawing is moved onto the model and the answer says by "
                "how much; none: compare where they are; or [dx, dy] in mm"
            ),
        ] = "auto",
    ) -> CallToolResult:
        """The model cut in plan against a drawing: one image of both, with the differences numbered, and the list
        with place and size. A plan names them (an opening moved, its width, sill or head, a wall missing or extra);
        an ordinary DXF gives the places where the lines do not match: differences are walls and windows missing,
        extra or elsewhere; details, after them, what is only drawn another way (a frame, a leaf, a pane), small, or
        on a layer not compared. It informs, it never blocks: a difference may be your design."""
        try:
            async with keep_alive(ctx, LOOK_TIMEOUT_S, "compare"):
                ref = await cmp.load(path, plan, layers, units, zone, box)
        except cmp.CompareError as exc:
            raise ToolError(f"compare refused its input: {exc}") from None
        if isinstance(align, list) and len(align) != 2:
            raise ToolError("compare refused its input: align must be auto, none or [dx, dy] in mm")
        floor = elevation
        if floor is None:
            storey = ref.plan.storey if ref.plan else None
            floor = storey.elevation if storey and storey.elevation is not None else 0.0
        heights = cmp.cut_heights(ref.plan, cut) if ref.plan else {}
        zs = [cut, *sorted(set(heights.values()) - {cut})][:12]
        ask_for: dict[str, Any] = {"z": [floor + z for z in zs]}
        if what is not None:
            ask_for["what"] = what
        await awake("compare")
        cuts = (await ask("compare", "slice", ask_for, SURVEY_TIMEOUT_S))["cuts"]
        pieces, note = cmp.pick_pieces(cuts[0]["pieces"], what is not None)
        if not pieces:
            raise ToolError(
                f"the model has nothing at z {floor + cut:g} mm ({cut:g} over {floor:g}): pass the elevation of that "
                "floor in the model, or check what with inspect"
            )
        names = {p["piece"] for p in pieces}
        shapes: dict[float, Any] = {}
        open_ones: set[str] = set()
        for z, c in zip(zs, cuts, strict=True):
            shapes[z], bad = cmp.solid_of([p for p in c["pieces"] if p["piece"] in names])
            open_ones.update(bad)
        held = Counter(cmp.holder(p) for p in pieces)
        out: dict[str, Any] = {"drawing": ref.name}
        if ref.frame:
            out["frame"] = {k: ref.frame[k] for k in ("zone", "origin_mm", "unit")}
        out |= {"cut_z": floor + cut, "pieces": [f"{n} x{c}" if c > 1 else n for n, c in sorted(held.items())[:12]]}
        if len(held) > 12:
            out["pieces_not_listed"] = len(held) - 12
        segs = (
            cmp.outline(shapes[cut])
            if ref.plan and not shapes[cut].is_empty
            else [tuple(s) for p in pieces for s in p["segments"]]
        )
        ref_segs = cmp.outline(cmp.plan_solid(ref.plan, cut)) if ref.plan else ref.lines
        tol = tolerance
        if align == "auto":
            land = cmp.align(segs, ref_segs, max(tol, 5.0))
        else:
            move = [0.0, 0.0] if align == "none" else [float(v) for v in align]
            land = {"move": move, "turn": 0, "match": cmp.match(segs, cmp.moved(ref_segs, *move), max(tol, 5.0))}
        go = cmp.mover(land["move"], land["turn"])
        out["match"] = round(land["match"], 3)
        if align == "auto" and (any(land["move"]) or land["turn"]):
            turn = f" after turning it {land['turn']} degrees" if land["turn"] else ""
            out["alignment"] = (
                f"the origins differ: the drawing was moved {land['move']} mm{turn} to land on the model (match "
                f"{land['match_unmoved']:.0%} before, {land['match']:.0%} after). Coordinates here are the model's. "
                "align=none compares without it; to make the files agree, move the model by the opposite"
            )

        def there(some: list[cmp.Segment]) -> list[cmp.Segment]:
            return cmp.moved(cmp.turned(some, land["turn"]), *land["move"])

        if box is not None:  # what is outside was not asked about
            zone_box = go(cmp.box(*box))
            pieces = cmp.inside(pieces, zone_box)
            shapes[cut] = shapes[cut].intersection(zone_box)
            if not pieces:
                raise ToolError("the model has nothing in that box at this cut: check box, zone, elevation and what")
            land["match"] = cmp.match(
                [tuple(s) for p in pieces for s in p["segments"]], there(ref.lines), max(tol, 5.0)
            )
            out["match"] = round(land["match"], 3)
        if land["match"] < 0.5:
            out["poor_match"] = (
                "less than half of the model's lines are in the drawing: check elevation, cut, what, units or that "
                "it is the same floor"
            )
        if ref.plan:
            res, found = cmp.compare_plan(ref.plan, shapes, cut, go, tol)
            res.differences += await sills(found, sorted(names), floor, tol)
        else:
            others = {n: there(v) for n, v in ref.others.items()}
            res = await asyncio.to_thread(
                cmp.compare_lines, shapes[cut], pieces, there(ref.lines), tol, there(ref.joinery), others
            )
            out["layers"] = ref.layers
        order = sorted(res.differences, key=lambda d: (d["kind"] == "detail", d["kind"] == "wall_extra", -d["size_mm"]))
        out["checked"] = res.checked | {"tolerance": tol}
        shown = [{"n": i + 1, **{k: v for k, v in d.items() if k != "size_mm"}} for i, d in enumerate(order)]
        main = [d for d in shown if d["kind"] != "detail"]
        details = shown[len(main) :]
        out["count"] = len(main)
        folder = new_folder("compare")
        out["differences"] = main[:ROWS_SHOWN]
        if details:
            out["details_count"] = len(details)
            out["details"] = detail_rows(details[:ROWS_SHOWN])
        if max(len(main), len(details)) > ROWS_SHOWN:
            out["all_in"] = write_json(folder, "differences.json", shown)
        res.differences = [*details[:ROWS_SHOWN], *main[:ROWS_SHOWN]]
        notes = [*ref.notes, *([note] if note else [])]
        if open_ones:
            notes.append(f"not closed, so not filled in the image: {', '.join(sorted(open_ones)[:5])}")
        if notes:
            out["notes"] = notes
        image = picture(res)
        png = folder / "compare.png"
        image.save(png)
        out["image"] = png.as_posix()
        return CallToolResult(content=[text(out), picture_of(jpeg(image))])

    async def sills(found: list[dict[str, Any]], names: list[str], floor: float, tol: float) -> list[Any]:
        """Each opening found, measured up and down in the walls alone."""
        of = names[:50]
        items = [{"at": [*f["at"], floor + f["z"]], "of": of, "reach": 6000} for f in found]
        rows: list[Any] = []
        for i in range(0, len(items), MEASURES_PER_CALL):
            part = items[i : i + MEASURES_PER_CALL]
            rows += (await ask("compare", "measure", {"items": part}, SURVEY_TIMEOUT_S))["measures"]
        return cmp.sill_rows(found, rows, floor, tol)
