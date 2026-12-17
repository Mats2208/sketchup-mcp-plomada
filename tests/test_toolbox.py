"""The short list of tools, the toolbox that holds the rest, and the CAD reading tools, through the MCP server."""

from __future__ import annotations

import json
import os

from mcp.client import Client

from cadread_drawings import sheet
from conftest import FakeExtension, make_config
from plomada_bridge.server import INSTRUCTIONS, Bridge, create_server
from plomada_bridge.toolbox import GROUPS, SHOWN

WALL = {"id": "P9", "axis": [[0, 0], [3000, 0]], "thickness": 120}


def _with(run, tmp_path, body, fake=None, **cfg):
    async def go():
        ext = await (fake or FakeExtension()).start()
        bridge = Bridge(make_config(tmp_path, ext.port, **{"tools": "core", **cfg}))
        try:
            async with Client(create_server(bridge)) as client:
                return await body(client)
        finally:
            await bridge.client.close()
            await ext.stop()

    return run(go())


def _text(result) -> str:
    return " ".join(getattr(c, "text", "") for c in result.content)


def test_a_short_list_by_default_and_all_of_it_on_demand(run, tmp_path):
    async def names(client):
        return {t.name: t for t in (await client.list_tools()).tools}

    short = _with(run, tmp_path, names)
    assert sorted(short) == sorted(SHOWN) and len(short) == 16
    assert len(json.dumps([t.input_schema for t in short.values()])) < 45_000  # what an agent reads before it thinks
    assert short["toolbox"].annotations.destructive_hint is True
    whole = _with(run, tmp_path, names, tools="all")
    assert set(short) < set(whole)
    assert {n for names in GROUPS.values() for n in names} < set(whole)


def test_the_variable_lists_everything(monkeypatch):
    from plomada_bridge.config import BridgeConfig

    assert BridgeConfig().tools == "core"
    monkeypatch.setenv("PLOMADA_TOOLS", "ALL")
    assert BridgeConfig().tools == "all"


def test_the_instructions_name_only_what_is_at_hand():
    for word in ("cad_overview", "execute_ruby", "look", "measure", "toolbox", "save_model", "Plomada::Kit"):
        assert word in INSTRUCTIONS
    assert len(INSTRUCTIONS) < 2_500


def test_the_toolbox_lists_explains_and_runs(run, tmp_path):
    fake = FakeExtension(handlers={"add_wall": lambda p: {"built": p["id"]}})

    async def body(client):
        listed = await client.call_tool("toolbox", {})
        one = await client.call_tool("toolbox", {"name": "add_wall"})
        done = await client.call_tool("toolbox", {"name": "add_wall", "arguments": WALL})
        tags = await client.call_tool("toolbox", {"name": "list_tags", "arguments": {}})
        return listed, one, done, tags

    listed, one, done, tags = _with(run, tmp_path, body, fake)
    rows = {n: what for group in json.loads(_text(listed)).values() for n, what in group.items()}
    assert "build_plan" in rows and "use_sketchup" in rows and not set(rows) & set(SHOWN)
    assert "only reads" in rows["get_plan"] and "may replace or erase" in rows["build_plan"]
    assert len(_text(listed)) < 6_500
    schema = json.loads(_text(one))
    assert {"axis", "thickness"} < set(schema["arguments"]["properties"]) and "title" not in json.dumps(schema)
    assert json.loads(_text(done))["built"] == "P9"
    assert fake.seen[-2][0] == "add_wall" and fake.seen[-2][1]["thickness"] == 120
    assert not tags.is_error and fake.seen[-1][0] == "list_tags"


def test_the_toolbox_refuses_with_the_tools_own_checks(run, tmp_path):
    fake = FakeExtension()

    async def body(client):
        return [
            _text(r)
            for r in [
                await client.call_tool("toolbox", {"name": "add_wall", "arguments": {**WALL, "thickness": -5}}),
                await client.call_tool("toolbox", {"name": "add_wall", "arguments": {**WALL, "width": 5}}),
                await client.call_tool("toolbox", {"name": "add_wal"}),
                await client.call_tool("toolbox", {"name": "execute_ruby", "arguments": {"code": "1"}}),
            ]
            if r.is_error
        ]

    wrong, extra, near, own = _with(run, tmp_path, body, fake)
    assert "thickness" in wrong and "greater than 0" in wrong
    assert "does not take width" in extra
    assert "add_wall" in near
    assert "call it directly" in own  # a permission given to the toolbox does not reach the tools of the list
    assert "execute_ruby" not in fake.methods() and "add_wall" not in fake.methods()


def test_the_cad_tools_read_a_drawing_without_sketchup(run, tmp_path, monkeypatch):
    monkeypatch.setenv("PLOMADA_CAD_CACHE", str(tmp_path / "cache"))
    path = str(sheet(tmp_path / "hoja.dxf"))
    fake = FakeExtension()

    async def body(client):
        async def call(tool, **args):
            return await client.call_tool(tool, {"path": path, **args})

        whole = await call("cad_overview")
        zone = json.loads(_text(whole))["zones"][0]["id"]
        return (
            whole,
            await call("cad_image", zone=zone),
            await call("cad_query", zone=zone, types=["LINE"], limit=5),
            await call("cad_measure", zone=zone, points=[[0, 0], [3000, 4000]]),
            await call("cad_hypotheses", zone=zone),
            await call("cad_overview", zone="Z99"),
        )

    whole, image, query, measured, guess, wrong = _with(run, tmp_path, body, fake)
    assert len(json.loads(_text(whole))["zones"]) == 3
    assert [c.type for c in image.content] == ["text", "image"] and image.content[1].mime_type == "image/png"
    assert not query.is_error, _text(query)
    assert "5000" in _text(measured)
    assert not guess.is_error and [c.type for c in guess.content] == ["text", "image"]
    assert wrong.is_error and _text(wrong).startswith("cad_overview: ") and "Z99" in _text(wrong)
    assert not fake.methods()


def test_status_picks_another_sketchup(run, tmp_path):
    tower = f"torre-{os.getpid()}"  # the fakes of another test run may answer on nearby ports

    async def go():
        one = await FakeExtension(handlers={"status": lambda p: {"model_title": "casa", "pid": 11}}).start()
        two = await FakeExtension(handlers={"status": lambda p: {"model_title": tower, "pid": 22}}).start()
        (tmp_path / "instances").mkdir()
        for e, pid in ((one, 11), (two, 22)):
            (tmp_path / "instances" / f"{pid}.json").write_text(json.dumps({"port": e.port, "pid": pid}), "utf-8")
        bridge = Bridge(make_config(tmp_path, one.port))
        try:
            async with Client(create_server(bridge)) as client:
                first = await client.call_tool("status", {})
                second = await client.call_tool("status", {"use": tower})
                wrong = await client.call_tool("status", {"use": "nada"})
                return first, second, bridge.config.port == two.port, wrong, two.port
        finally:
            await bridge.client.close()
            await one.stop()
            await two.stop()

    first, second, moved, wrong, port = run(go())
    assert not first.is_error, _text(first)
    st = first.structured_content
    assert st["model_title"] == "casa" and tower in [
        o["model_title"] for o in st["other_sketchups"] if o["port"] == port
    ]
    assert second.structured_content["model_title"] == tower and moved
    assert wrong.is_error and "casa" in _text(wrong) and tower in _text(wrong)
