"""0.7.1: the faults found modelling a real hotel sheet: a cancelled read that kept
running, a repair that looped on a 0 mm fix, walls drawn in two pieces either side of the wall they cross, cars
read as trees, levels only written on the sections, and slab edges (balconies, rounded corners) never read."""

from __future__ import annotations

import asyncio
import math
import time
from pathlib import Path

import ezdxf
import pytest
from shapely.geometry import Polygon

from plomada_bridge.extras import ExtrasOptions, _category, extract_extras
from plomada_bridge.infer import InferError, InferOptions, LayerRoles
from plomada_bridge.levels import parse_level, read_levels
from plomada_bridge.repair import _axis_length, _reversed_axis, merge_through, repair_overlap
from plomada_bridge.worker import run_infer

# --- walls running through a third wall --------------------------------------------------------------------


def _through_plan() -> dict:
    """W1 runs up to the axis of W20 at (3000, 4000); W6 carries on from there: one wall crossing W20."""
    return {
        "walls": [
            {"id": "W20", "axis": [[0, 4000], [6000, 4000]], "thickness": 150},
            {"id": "W1", "axis": [[3000, 0], [3000, 4000]], "thickness": 150},
            {"id": "W6", "axis": [[3000, 8000], [3000, 4000]], "thickness": 150},  # drawn the other way
            {"id": "W9", "axis": [[0, 0], [0, 8000]], "thickness": 200},
        ],
        "openings": [
            {"id": "D1", "wall": "W1", "opening_kind": "door", "offset": 500, "width": 900},
            {"id": "D2", "wall": "W6", "opening_kind": "door", "offset": 1000, "width": 800},
        ],
    }


def test_merge_through_joins_the_two_pieces_and_moves_their_openings() -> None:
    plan, done = merge_through(_through_plan())
    ids = [w["id"] for w in plan["walls"]]
    assert "W6" not in ids and len(done) == 1
    w1 = next(w for w in plan["walls"] if w["id"] == "W1")
    assert [v[:2] for v in w1["axis"]] == [[3000, 0], [3000, 4000], [3000, 8000]]
    d2 = next(o for o in plan["openings"] if o["id"] == "D2")
    # D2 sat 1000 mm from (3000, 8000) on W6, 800 wide: its near jamb is 8000 - 1000 - 800 = 6200 up W1
    assert d2["wall"] == "W1" and d2["offset"] == pytest.approx(6200.0)
    d1 = next(o for o in plan["openings"] if o["id"] == "D1")
    assert d1["offset"] == 500


def test_merge_through_leaves_a_plain_corner_alone() -> None:
    plan = {
        "walls": [
            {"id": "A", "axis": [[0, 0], [4000, 0]], "thickness": 150},
            {"id": "B", "axis": [[4000, 0], [4000, 3000]], "thickness": 150},
        ],
        "openings": [],
    }
    out, done = merge_through(plan)
    assert done == [] and len(out["walls"]) == 2


def test_merge_through_needs_the_same_thickness() -> None:
    plan = _through_plan()
    plan["walls"][2]["thickness"] = 250
    _, done = merge_through(plan)
    assert done == []


def test_reversed_axis_keeps_each_arc() -> None:
    axis = [[0, 0, 0.4142], [1000, 1000], [2000, 1000]]
    rev = _reversed_axis(axis)
    assert [v[:2] for v in rev] == [[2000, 1000], [1000, 1000], [0, 0]]
    assert len(rev[0]) == 2 and rev[1][2] == pytest.approx(-0.4142) and len(rev[2]) == 2
    assert _axis_length(rev) == pytest.approx(_axis_length(axis))


def test_a_zero_mm_fix_joins_instead_of_looping() -> None:
    """The refusal that looped 40 times: W1's end already lies on W20's axis, so moving it changes nothing."""
    msg = "walls W1 and W20 overlap by 12.0 mm2 near (3000.0, 4000.0): end one wall on the axis of the other"
    fixed = repair_overlap(_through_plan(), msg)
    assert fixed is not None
    plan, how = fixed
    assert "joined" in how and "W6" not in [w["id"] for w in plan["walls"]]


def test_a_zero_mm_fix_with_nothing_to_join_gives_up() -> None:
    plan = _through_plan()
    plan["walls"] = [w for w in plan["walls"] if w["id"] != "W6"]
    msg = "walls W1 and W20 overlap by 12.0 mm2 near (3000.0, 4000.0): end one wall on the axis of the other"
    assert repair_overlap(plan, msg) is None


def test_build_repaired_stops_when_a_fix_repeats(monkeypatch) -> None:
    from mcp.server.mcpserver.exceptions import ToolError

    from plomada_bridge import server

    calls = []

    class Refuses:
        async def mutate(self, tool, method, params, ctx, deadline_ms):
            calls.append(params["plan"])
            raise ToolError("build_plan refused its input (-32004): walls A and B overlap by 3 mm2 near (0, 0)")

    flip = [{"walls": [{"id": "A"}], "x": 1}, {"walls": [{"id": "A"}], "x": 2}]
    monkeypatch.setattr(server, "repair_overlap", lambda wire, msg: (flip[len(calls) % 2], "same two fixes"))
    monkeypatch.setattr(server, "merge_through", lambda wire: (wire, []))
    with pytest.raises(ToolError, match="no repair changes this junction"):
        asyncio.run(server.build_repaired(Refuses(), {"walls": [{"id": "A"}]}, {}, None, 1000))
    assert len(calls) <= 3


# --- vehicles are not trees ----------------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["COCHE11", "AUTO SEDAN", "car_top", "SUV 02", "CAMIONETA", "Moto-1", "PICKUP"])
def test_vehicle_blocks_by_name(name: str) -> None:
    assert _category(name, "12. BLOQUES")[0] == "vehicle"


@pytest.mark.parametrize("name", ["AUTOCAD_LOGO", "ESCARAPELA", "CARTEL", "PLANTA"])
def test_vehicle_names_do_not_catch_others(name: str) -> None:
    assert _category(name, "12. BLOQUES")[0] != "vehicle"


def _detailed_block(doc, name: str, w: float, d: float) -> None:
    """A block drawn with many short segments, as a detailed car or a tree canopy is (metres)."""
    blk = doc.blocks.new(name)
    n = 120
    for i in range(n):  # a wiggly outline of the w x d box
        t0, t1 = i / n, (i + 1) / n

        def at(t):
            per = 2 * (w + d)
            s = t * per
            if s < w:
                return (s - w / 2, -d / 2 + 0.03 * math.sin(s * 40))
            s -= w
            if s < d:
                return (w / 2, s - d / 2)
            s -= d
            if s < w:
                return (w / 2 - s, d / 2)
            s -= w
            return (-w / 2, d / 2 - s)

        blk.add_line(at(t0), at(t1))


def test_an_elongated_detailed_block_is_a_car_not_a_tree(tmp_path: Path) -> None:
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 6
    _detailed_block(doc, "A$C0AEB58EA", 4.6, 1.9)  # unnamed, car-sized and long
    _detailed_block(doc, "A$C11111111", 4.0, 4.0)  # unnamed, round enough: a canopy
    msp = doc.modelspace()
    msp.add_blockref("A$C0AEB58EA", (10, 10), dxfattribs={"layer": "12. BLOQUES"})
    msp.add_blockref("A$C11111111", (30, 10), dxfattribs={"layer": "12. BLOQUES"})
    walls = [{"id": "W", "axis": [[0, 0], [40000, 0], [40000, 20000], [0, 20000]], "thickness": 200, "closed": True}]
    ex = extract_extras(list(msp), 1000.0, ExtrasOptions(furniture=["12. BLOQUES"]), walls)
    cats = {o["name"]: o.get("category") for o in ex.objects}
    assert cats["A$C0AEB58EA"] == "vehicle"
    assert cats["A$C11111111"] != "vehicle"  # a square block is never taken for a car


# --- levels --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("+6.01", 6.01),
        ("-1.74", -1.74),
        ("±0.00", 0.0),
        ("+/-0.00", 0.0),
        ("NPT +1.26", 1.26),
        ("+12,51", 12.51),
        ("N.P.T. -0.15", -0.15),
        ("+3500 mm", 3.5),
    ],
)
def test_parse_level(text: str, value: float) -> None:
    assert parse_level(text) == pytest.approx(value)


@pytest.mark.parametrize("text", ["+3", "CORTE A-A", "1:50", "HAB 12", "15", "PDTE 10%"])
def test_parse_level_ignores_other_text(text: str) -> None:
    assert parse_level(text) is None


def test_read_levels_clusters_the_marks_of_every_section(tmp_path: Path) -> None:
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    mark = doc.blocks.new("NIVEL")
    mark.add_attdef("COTA", (0, 0))
    for x in (0, 50):  # two sections, the same levels
        for v in ("-1.74", "+1.26", "+6.01", "+9.26"):
            msp.add_text(v, dxfattribs={"insert": (x, float(v))})
    ref = msp.add_blockref("NIVEL", (100, 0))
    ref.add_attrib("COTA", "+15.76", (100, 0))
    msp.add_text("CORTE A-A", dxfattribs={"insert": (0, 20)})
    path = tmp_path / "cortes.dxf"
    doc.saveas(path)
    out = read_levels(path)
    assert [lv["level_m"] for lv in out["levels"]] == [-1.74, 1.26, 6.01, 9.26, 15.76]
    assert out["levels"][2]["marks"] == 2
    assert [r["rise_mm"] for r in out["rises"]] == [3000, 4750, 3250, 6500]
    only = read_levels(path, region=(-5, -5, 10, 15))
    assert [lv["level_m"] for lv in only["levels"]] == [-1.74, 1.26, 6.01, 9.26]


# --- slab edges ----------------------------------------------------------------------------------------------


def test_slab_edges_add_a_rounded_balcony_and_report_open_lines(tmp_path: Path) -> None:
    """A 10 x 8 m box of walls; on the edge layer a balcony 2 m deep in front of the south wall with rounded
    corners, and a lone line far away (the edge of the floor below) that closes nothing."""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    edge = {"layer": "5. PROYECCIONES"}
    # balcony: from (0,0) down to (0,-1), arc to (1,-2), along to (9,-2), arc to (10,-1), up to (10,0) (metres)
    msp.add_lwpolyline(
        [(0, 0, 0), (0, -1, 0.4142), (1, -2, 0), (9, -2, 0.4142), (10, -1, 0), (10, 0, 0)],
        format="xyb",
        dxfattribs=edge,
    )
    msp.add_line((-6, 20), (-6, 30), dxfattribs=edge)
    walls = [{"id": "W", "axis": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200, "closed": True}]
    ex = extract_extras(list(msp), 1000.0, ExtrasOptions(slab_edges=["5. PROY*"]), walls)
    assert ex.slabs, ex.report
    slab = Polygon(ex.slabs[0]["outline"])
    assert slab.area / 1e6 == pytest.approx(10.2 * 8.1 + 10 * 2 - (4 - math.pi), abs=1.5)
    assert slab.bounds[1] == pytest.approx(-2000, abs=60)
    rep = ex.report["slab_edges"]
    assert len(rep["parts_added"]) >= 1
    assert any(c["length"] == pytest.approx(10000, abs=50) for c in rep["open_chains"])


def test_without_slab_edges_the_slab_is_the_walls_outline() -> None:
    walls = [{"id": "W", "axis": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200, "closed": True}]
    ex = extract_extras([], 1000.0, ExtrasOptions(), walls)
    assert ex.slabs and "slab_edges" not in ex.report
    assert Polygon(ex.slabs[0]["outline"]).bounds[1] == pytest.approx(-100, abs=30)


def test_layer_roles_take_slab_edges() -> None:
    assert LayerRoles(slab_edges=["5*"]).slab_edges == ["5*"]


# --- the reader runs in a process that a cancellation kills ----------------------------------------------


def test_run_infer_returns_the_plan(tmp_path: Path) -> None:
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for off in (0, 200):
        msp.add_lwpolyline(
            [(-off, -off), (6000 + off, -off), (6000 + off, 4000 + off), (-off, 4000 + off)],
            close=True,
            dxfattribs={"layer": "MUROS"},
        )
    path = tmp_path / "caja.dxf"
    doc.saveas(path)
    out = asyncio.run(run_infer(str(path), InferOptions(units="mm", layers=LayerRoles(walls=["MUROS"]))))
    assert out["plan"]["walls"] and "report" in out


def test_run_infer_raises_infer_error(tmp_path: Path) -> None:
    path = tmp_path / "vacio.dxf"
    ezdxf.new("R2018").saveas(path)
    with pytest.raises(InferError):
        asyncio.run(run_infer(str(path), InferOptions(units="mm")))


def test_cancelling_run_infer_kills_the_reader(tmp_path: Path, monkeypatch) -> None:
    """The child is killed on cancel: nothing keeps running once the call is cancelled."""
    import plomada_bridge.worker as worker

    started = []
    real = asyncio.create_subprocess_exec

    async def spawn(*args, **kw):
        # a reader that would take a minute
        proc = await real(args[0], "-c", "import time; time.sleep(60)", **kw)
        started.append(proc)
        return proc

    monkeypatch.setattr(worker.asyncio, "create_subprocess_exec", spawn)

    async def go() -> float:
        task = asyncio.create_task(run_infer(str(tmp_path / "x.dxf"), InferOptions()))
        while not started:
            await asyncio.sleep(0.05)
        t = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return time.monotonic() - t

    took = asyncio.run(go())
    assert took < 5.0
    assert started[0].returncode is not None  # the process is gone


def test_a_rectangle_crossed_by_its_diagonals_is_a_void() -> None:
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    edge = {"layer": "5. PROYECCIONES"}
    msp.add_lwpolyline([(3, 3), (7, 3), (7, 5), (3, 5)], close=True, dxfattribs=edge)
    msp.add_line((3, 3), (7, 5), dxfattribs=edge)
    msp.add_line((3, 5), (7, 3), dxfattribs=edge)
    walls = [{"id": "W", "axis": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200, "closed": True}]
    ex = extract_extras(list(msp), 1000.0, ExtrasOptions(slab_edges=["5. PROY*"]), walls)
    holes = ex.slabs[0].get("holes")
    assert holes and len(holes) == 1
    assert Polygon(holes[0]).area / 1e6 == pytest.approx(8.0, abs=0.2)
    assert ex.report["slab_edges"]["parts_added"] == []  # the void's triangles are not slab


def test_the_slab_follows_curved_walls_not_their_chords() -> None:
    """A round-ended room: the slab around it keeps the half circle (it used to be cut to the chord)."""
    walls = [
        {
            "id": "W",
            "axis": [[0, 0], [8000, 0, 1.0], [8000, 6000], [0, 6000]],
            "thickness": 200,
            "closed": True,
        }
    ]
    ex = extract_extras([], 1000.0, ExtrasOptions(), walls)
    slab = Polygon(ex.slabs[0]["outline"])
    assert slab.bounds[2] == pytest.approx(8000 + 3000 + 100, abs=60)  # the half circle bulges 3 m beyond x 8000


def test_a_slab_ring_never_crosses_itself() -> None:
    """A planter circle tangent to the slab edge made a ring touching itself, which the builder dropped."""
    from shapely.geometry import Point, box

    from plomada_bridge.extras import _ring

    touching = box(0, 0, 10000, 8000).union(Point(5000, 8000 + 1000).buffer(1000))  # tangent at one point
    out = _ring(Polygon(touching.exterior) if isinstance(touching, Polygon) else touching.geoms[0], tol=25.0)
    assert out is not None and Polygon(out).is_valid


def test_a_slab_edge_that_stops_short_is_bridged() -> None:
    """A garden's edge drawn as an arc from the building that stops 2 m short of it: bridged, the garden joins."""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    edge = {"layer": "5. PROYECCIONES"}
    # from the west wall at (0, 7) out to (-4, 4) and back toward (0, 1), stopping at (-1.6, 1.2): 1.6 m short
    msp.add_lwpolyline([(0, 7), (-4, 4), (-1.6, 1.2)], dxfattribs=edge)
    walls = [{"id": "W", "axis": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200, "closed": True}]
    ex = extract_extras(list(msp), 1000.0, ExtrasOptions(slab_edges=["5. PROY*"]), walls)
    rep = ex.report["slab_edges"]
    assert len(rep["bridges"]) == 1
    assert Polygon(ex.slabs[0]["outline"]).bounds[0] == pytest.approx(-4000, abs=150)


def test_objects_false_keeps_the_building_light(tmp_path: Path) -> None:
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for off in (0, 200):
        msp.add_lwpolyline(
            [(-off, -off), (6000 + off, -off), (6000 + off, 4000 + off), (-off, 4000 + off)],
            close=True,
            dxfattribs={"layer": "MUROS"},
        )
    chair = doc.blocks.new("SILLA")
    chair.add_lwpolyline([(-250, -250), (250, -250), (250, 250), (-250, 250)], close=True)
    msp.add_blockref("SILLA", (2000, 2000), dxfattribs={"layer": "MOBILIARIO"})
    path = tmp_path / "caja.dxf"
    doc.saveas(path)
    roles = LayerRoles(walls=["MUROS"], furniture=["MOBILIARIO"])
    from plomada_bridge.infer import infer_plan

    full = infer_plan(path, InferOptions(units="mm", layers=roles, extras=True)).wire()["plan"]
    light = infer_plan(path, InferOptions(units="mm", layers=roles, extras=True, objects=False)).wire()["plan"]
    assert full.get("objects") and not light.get("objects")


def test_curved_glazing_stays_curved() -> None:
    """A rounded glass front drawn as two concentric arcs (and a polyline with a bulge): curved curtain walls."""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    glass = {"layer": "8. VENTANAS"}
    msp.add_arc((20, 0), 3.0, 180, 270, dxfattribs=glass)  # quarter circle, outside the building
    msp.add_arc((20, 0), 3.05, 180, 270, dxfattribs=glass)
    msp.add_lwpolyline([(30, 0, 1.0), (36, 0, 0)], format="xyb", dxfattribs=glass)  # half circle below y 0
    walls = [{"id": "W", "axis": [[0, 0], [10000, 0], [10000, 8000], [0, 8000]], "thickness": 200, "closed": True}]
    ex = extract_extras(list(msp), 1000.0, ExtrasOptions(windows=["8. VENTANAS"]), walls)
    curved = [cw for cw in ex.curtain_walls if any(len(v) > 2 and abs(v[2]) > 0.1 for v in cw["path"])]
    assert len(curved) == 2, ex.curtain_walls
    quarter = next(cw for cw in curved if cw["path"][0][0] < 25000)
    assert quarter["path"][0][2] == pytest.approx(math.tan(math.radians(90) / 4), abs=0.01)
    assert math.dist(quarter["path"][0][:2], (17000 - 25, 0)) < 60
