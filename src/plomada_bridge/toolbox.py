"""A short list of tools at hand, the rest one call away.

An agent reads the schema of every tool it is given before it thinks about the building: 45 of them took most of
that attention, and pushed it to fill in forms. SHOWN is what is listed; the others stay registered and run through
``toolbox``, with their own validation. PLOMADA_TOOLS=all lists everything.
"""

from __future__ import annotations

import difflib
import re
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.tools.base import Tool
from mcp_types import CallToolResult, ToolAnnotations
from mcp_types import Tool as MCPTool
from pydantic import Field, ValidationError

from .feedback import text

SHOWN = (
    "status",
    "execute_ruby",
    "look",
    "measure",
    "inspect",
    "compare",
    "cad_overview",
    "cad_image",
    "cad_query",
    "cad_measure",
    "cad_hypotheses",
    "export_drawings",
    "export_model",
    "save_model",
    "undo",
    "toolbox",
)

GROUPS = {
    "plans as data (PlanInput) and the builders that read them": (
        "build_plan",
        "build_from_autocad",
        "plan_from_dxf",
        "levels_from_dxf",
        "preview_plan",
        "write_plan_dxf",
        "get_plan",
        "stack_storeys",
        "revit_batches",
    ),
    "edits of what the builders made": (
        "add_wall",
        "add_opening",
        "move_opening",
        "set_wall_height",
        "add_slab",
        "set_slab",
        "add_roof",
        "add_terrain",
        "set_material",
        "reset_plomada",
    ),
    "scenes and images": (
        "create_scene",
        "auto_scenes",
        "axonometric_scenes",
        "export_scene_images",
        "capture_view",
    ),
}
REST = "the model, the session and files"


class ShortListServer(MCPServer):
    """An MCPServer that lists only some of its tools; the others still answer to their name."""

    shown: tuple[str, ...] | None = None  # None: all of them

    async def list_tools(self) -> list[MCPTool]:
        tools = await super().list_tools()
        return tools if self.shown is None else [t for t in tools if t.name in self.shown]

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context | None = None) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if not isinstance(exc.__cause__, ValidationError):
                raise
            raise ToolError(f"{name} refused its arguments: {wrong(exc.__cause__)}") from exc.__cause__


def wrong(err: ValidationError) -> str:
    """What does not fit, by argument, without the library's own wording around it."""
    rows: dict[str, str] = {}
    for e in err.errors(include_url=False, include_context=False):
        path = ".".join(str(p) for p in e["loc"])
        rows.setdefault(path, f"{path}: {e['msg'].removeprefix('Value error, ')}")
    said = list(rows.values())
    return "; ".join(said[:5]) + (f"; and {len(said) - 5} more" if len(said) > 5 else "")


def first_sentence(doc: str) -> str:
    flat = " ".join(doc.split())
    m = re.match(r".*?[.:](?= [A-Z{]|$)", flat)
    said = (m.group(0) if m else flat).rstrip(".:")
    return said if len(said) <= 170 else said[:167].rsplit(" ", 1)[0] + "..."


def effect(a: ToolAnnotations | None) -> str:
    if a is None or (not a.read_only_hint and a.destructive_hint):
        return "changes, may replace or erase"
    return "only reads" if a.read_only_hint else "changes, erases nothing"


def without_titles(schema: Any) -> Any:
    """The schema without the titles pydantic writes, which repeat the names."""
    if isinstance(schema, dict):
        return {
            k: {n: without_titles(s) for n, s in v.items()} if k in ("properties", "$defs") else without_titles(v)
            for k, v in schema.items()
            if not (k == "title" and isinstance(v, str))
        }
    return [without_titles(v) for v in schema] if isinstance(schema, list) else schema


def register(mcp: ShortListServer, guard: Any) -> None:
    def others() -> dict[str, Tool]:
        return {t.name: t for t in mcp._tool_manager.list_tools() if t.name not in SHOWN}

    @mcp.tool(
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
        ),
        structured_output=False,
    )
    @guard
    async def toolbox(
        ctx: Context,
        name: Annotated[str | None, Field(description="a tool of the list")] = None,
        arguments: Annotated[
            dict[str, Any] | None, Field(description="run it with these ({} for none); left out, its schema")
        ] = None,
    ) -> CallToolResult:
        """Ready-made tools for when they fit; none is needed, execute_ruby can do the same freely. Parametric builders
        from a plan (walls, openings, slabs, roofs, stairs), their edits, plan to DXF or Revit, scenes, component
        library, file version, job control. No arguments: the list. name: what it takes. name and arguments: runs it."""
        tools = others()
        if name is None:
            groups = {title: [n for n in names if n in tools] for title, names in GROUPS.items()}
            placed = {n for names in groups.values() for n in names}
            groups[REST] = [n for n in tools if n not in placed]
            return CallToolResult(
                content=[
                    text(
                        {
                            title: {
                                n: f"{first_sentence(tools[n].description)} ({effect(tools[n].annotations)})"
                                for n in names
                            }
                            for title, names in groups.items()
                        }
                    )
                ]
            )
        tool = tools.get(name)
        if tool is None:
            if name in SHOWN:
                raise ToolError(f"{name} is a tool of its own: call it directly")
            close = difflib.get_close_matches(name, tools, 3, 0.4)
            raise ToolError(f"no tool {name!r} in the toolbox{f'; near: {chr(44).join(close)}' if close else ''}")
        takes = tool.parameters.get("properties", {})
        if arguments is None:
            return CallToolResult(
                content=[
                    text(
                        {
                            "name": name,
                            "what": " ".join(tool.description.split()),
                            "effect": effect(tool.annotations),
                            "arguments": without_titles(tool.parameters),
                        }
                    )
                ]
            )
        if extra := [k for k in arguments if k not in takes]:
            raise ToolError(f"{name} does not take {', '.join(extra)}; it takes {', '.join(takes) or 'no arguments'}")
        try:
            return await mcp.call_tool(name, arguments, ctx)
        except ToolError as exc:
            raise ToolError(str(exc).removeprefix(f"Error executing tool {name}: ")) from exc
