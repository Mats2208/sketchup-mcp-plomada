"""cad_overview, cad_image, cad_query, cad_measure, cad_hypotheses: cadread.py as tools. They only read the file;
SketchUp is not involved. server.py registers them.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, ToolAnnotations
from pydantic import Field

from . import cadread
from .boxes import PlanBox
from .feedback import text
from .rubyrun import keep_alive

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
EXPECTED_S = 60.0  # the scale of the progress shown while a heavy drawing is read; not a limit

DrawingPath = Annotated[str, Field(min_length=1, description="a .dxf or .dwg")]
Zone = Annotated[str | None, Field(description="id of one drawing of the sheet, from cad_overview (Z1...)")]
Area = PlanBox
Layers = list[str] | None
Units = Annotated[
    Literal["auto", "mm", "cm", "dm", "m", "in", "ft"],
    Field(description="when cad_overview reads the unit wrong"),
]
LocalPoint = Annotated[list[float], Field(min_length=2, max_length=2)]


def png(path: str) -> Any:
    return Image(data=Path(path).read_bytes(), format="png").to_image_content()


def register(mcp: MCPServer, guard: Callable[..., Any]) -> None:
    async def ask(tool: str, function: str, ctx: Context, path: str, **arguments: Any) -> dict[str, Any]:
        try:
            async with keep_alive(ctx, EXPECTED_S, tool):
                return await cadread.run(function, path=path, **arguments)
        except cadread.CadReadError as exc:
            raise ToolError(f"{tool}: {exc}") from None

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def cad_overview(path: DrawingPath, ctx: Context, zone: Zone = None, units: Units = "auto") -> CallToolResult:
        """Start here with any CAD file, whoever drew it: its units and how sure they are, every drawing of the sheet
        (zones: plans, sections, elevations, details) with title and size, layers, blocks and levels. With a zone,
        that drawing: axes, room names and notes with their place, blocks with their size. Coordinates are mm local
        to the zone; plans marked aligned share one origin."""
        return CallToolResult(content=[text(await ask("cad_overview", "overview", ctx, path, zone=zone, units=units))])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def cad_image(
        path: DrawingPath,
        ctx: Context,
        zone: Zone = None,
        box: Area = None,
        layers: Annotated[Layers, Field(description="only these layers (* allowed)")] = None,
        hide: Annotated[Layers, Field(description="without these layers")] = None,
        highlight: Annotated[list[str] | None, Field(description="entity ids (from cad_query) drawn in red")] = None,
        show_ids: Annotated[bool, Field(description="write each entity's id; with a small box")] = False,
        marks: Annotated[
            list[dict[str, Any]] | None,
            Field(
                description='your notes on it: {"at": [x, y]}, {"line": [[x, y], ...]} or {"box": [...]}, with "label"'
            ),
        ] = None,
        texts: bool = True,
        grid_mm: Annotated[float | None, Field(ge=1, description="step of the ruler")] = None,
        side_px: Annotated[int, Field(ge=300, le=3000, description="longest side")] = 1500,
        out: Annotated[str | None, Field(description="where to write the PNG; default %TEMP%")] = None,
        units: Units = "auto",
    ) -> CallToolResult:
        """Looks at a drawing: a zone, or a box of it for the detail, with a ruler in mm, a colour per layer and a
        legend. With several zones and none asked, the map of the sheet."""
        got = await ask(
            "cad_image",
            "image",
            ctx,
            path,
            zone=zone,
            box=box,
            layers=layers,
            hide=hide,
            highlight=highlight,
            show_ids=show_ids,
            marks=marks,
            texts=texts,
            grid_mm=grid_mm,
            side_px=side_px,
            units=units,
            out=out,
        )
        return CallToolResult(content=[text(got), png(got["path"])])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def cad_query(
        path: DrawingPath,
        ctx: Context,
        zone: Zone = None,
        box: Area = None,
        layers: Layers = None,
        types: Annotated[list[str] | None, Field(description="LINE, ARC, LWPOLYLINE, INSERT, HATCH, TEXT...")] = None,
        blocks: Annotated[list[str] | None, Field(description="block names (* allowed)")] = None,
        find: Annotated[str | None, Field(description="text to look for, also inside blocks; case ignored")] = None,
        ids: list[str] | None = None,
        inside: Annotated[bool, Field(description="open blocks and dimensions into their pieces")] = False,
        hidden: Annotated[bool, Field(description="also layers that are off")] = False,
        limit: Annotated[int, Field(ge=1, le=1000)] = 80,
        offset: Annotated[int, Field(ge=0, description="next_offset of the page before")] = 0,
        detail: Annotated[
            bool, Field(description="whole outlines of hatches and long polylines; large, use with ids or a box")
        ] = False,
        units: Units = "auto",
    ) -> CallToolResult:
        """The entities themselves with exact geometry in mm, those that pass every filter, grouped by layer, type and
        block: the coordinates of a wall, an arc's centre and radius, where each door block stands, its rotation in
        degrees and whether it is mirrored."""
        got = await ask(
            "cad_query",
            "query",
            ctx,
            path,
            zone=zone,
            box=box,
            layers=layers,
            types=types,
            blocks=blocks,
            text=find,
            ids=ids,
            inside=inside,
            hidden=hidden,
            limit=limit,
            offset=offset,
            detail=detail,
            units=units,
        )
        return CallToolResult(content=[text(got)])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def cad_measure(
        path: DrawingPath,
        ctx: Context,
        zone: Zone = None,
        box: Area = None,
        points: Annotated[
            list[LocalPoint] | None, Field(description="distances along them and the area closed")
        ] = None,
        cut: Annotated[
            list[LocalPoint] | None,
            Field(
                min_length=2,
                max_length=2,
                description="a segment: each line it crosses and the space to the next (thicknesses, clear widths)",
            ),
        ] = None,
        at: Annotated[LocalPoint | None, Field(description="the room around a point: area, contour, doors")] = None,
        rooms: Annotated[bool, Field(description="every named room that way")] = False,
        ids: Annotated[list[str] | None, Field(description="entities: length, area, box; of two, their gap")] = None,
        spacing: Annotated[bool, Field(description="how far apart the parallel lines of the wall layers run")] = False,
        dimensions: Annotated[bool, Field(description="written dimensions against what they measure")] = False,
        layers: Annotated[
            Layers, Field(description="limits cut and spacing; for rooms, the layers that bound them")
        ] = None,
        close_gaps: Annotated[float | None, Field(gt=0, description="mm, widest opening closed to shut a room")] = None,
        units: Units = "auto",
    ) -> CallToolResult:
        """Measures the drawing in mm: distances, what a cut crosses, rooms and their areas, usual wall thicknesses,
        dimensions that do not agree with the linework. Ask one thing or several at once."""
        got = await ask(
            "cad_measure",
            "measure",
            ctx,
            path,
            zone=zone,
            box=box,
            points=points,
            cut=cut,
            at=at,
            rooms=rooms,
            ids=ids,
            spacing=spacing,
            dimensions=dimensions,
            layers=layers,
            close_gaps=close_gaps,
            units=units,
        )
        return CallToolResult(content=[text(got)])

    @mcp.tool(annotations=READ, structured_output=False)
    @guard
    async def cad_hypotheses(
        path: DrawingPath,
        ctx: Context,
        zone: Zone = None,
        box: Area = None,
        wall_layers: Annotated[Layers, Field(description="when the names do not tell which layers hold walls")] = None,
        door_layers: Layers = None,
        window_layers: Layers = None,
        thickness: Annotated[
            list[float], Field(min_length=2, max_length=2, description="thinnest and thickest wall, mm")
        ] = [60.0, 600.0],  # noqa: B006 - pydantic copies defaults
        picture: Annotated[bool, Field(description="also draw them over the drawing")] = True,
        limit: Annotated[int, Field(ge=1, le=400, description="rows of each kind")] = 15,
        units: Units = "auto",
    ) -> CallToolResult:
        """Guesses, not facts: the walls, openings, rooms, stairs, curves and voids the linework suggests, each with its
        evidence and how sure it is, and the doubts. Contrast them with cad_image and cad_measure and keep what
        convinces you; nothing here has to be built as it says."""
        got = await ask(
            "cad_hypotheses",
            "hypotheses",
            ctx,
            path,
            zone=zone,
            box=box,
            wall_layers=wall_layers,
            door_layers=door_layers,
            window_layers=window_layers,
            thickness=thickness,
            picture=picture,
            limit=limit,
            units=units,
        )
        shot = [png(got["picture"]["path"])] if got.get("picture") else []
        return CallToolResult(content=[text(got), *shot])
