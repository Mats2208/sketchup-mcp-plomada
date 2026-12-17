"""look, measure, inspect and compare without SketchUp: the fake extension answers with plain geometry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import ezdxf
import pytest
from PIL import Image, ImageDraw
from shapely.geometry import box

from conftest import FakeExtension
from plomada_bridge import compare as cmp
from plomada_bridge.contact import jpeg, nice_step, sheet, ticks, with_rulers
from plomada_bridge.models import Plan
from test_tools import _session, _text

PLAN: dict[str, Any] = {
    "walls": [
        {"id": "W", "axis": [[100, 100], [7900, 100], [7900, 5900], [100, 5900]], "thickness": 200, "closed": True},
        {"id": "P", "axis": [[4000, 200], [4000, 5800]], "thickness": 100},
    ],
    "openings": [
        {"id": "D1", "wall": "W", "opening_kind": "door", "offset": 900, "width": 900, "height": 2100},
        {"id": "V1", "wall": "W", "opening_kind": "window", "offset": 4900, "width": 1500, "sill": 900, "height": 1200},
        {"id": "V2", "wall": "W", "opening_kind": "window", "offset": 9000, "width": 600, "sill": 1800, "height": 600},
    ],
}


def house(plan: dict[str, Any] = PLAN) -> Any:
    """A fake model built from a plan: slice and measure answer as the extension does. Floor at 0."""
    p = Plan.model_validate(plan)

    def cut(params: dict[str, Any]) -> Any:
        rows = []
        for z in params["z"]:
            segs = [list(s) for s in cmp.outline(cmp.plan_solid(p, z))]
            table = [list(s) for s in cmp.outline(box(1000, 1000, 2000, 2000))]
            pieces = [
                {"piece": "N00_walls", "tag": "Walls", "segments": segs},
                {"piece": "table", "tag": "Furniture", "segments": table},
            ]
            rows.append({"z": z, "pieces": pieces})
        return {"cuts": rows}

    def measure(params: dict[str, Any]) -> Any:
        out = []
        for item in params["items"]:
            x, y, _ = item["at"]
            ends: dict[str, Any] = {"from": "open past 6000", "to": "open past 6000"}
            for o in p.openings:
                wall = next(w for w in p.walls if w.id == o.wall)
                line = cmp.centreline(wall)
                a, b = cmp.stations(wall, o, line)
                q = line.interpolate((a + b) / 2)
                if abs(q.x - x) + abs(q.y - y) < 50:
                    lo, hi = cmp.opening_heights(o)
                    ends = {"from": [lo, "N00_walls"] if lo else "open past 6000", "to": [hi, "N00_walls"]}
            out.append({"z": ends})
        return {"measures": out}

    return FakeExtension(handlers={"slice": cut, "measure": measure})


def ask(run: Any, tmp_path: Path, fake: FakeExtension, tool: str, **args: Any) -> Any:
    async def body(client: Any) -> Any:
        return await client.call_tool(tool, args)

    return run(_session(fake, tmp_path, body))


def answer(result: Any) -> dict[str, Any]:
    assert not result.is_error, _text(result)
    return json.loads(result.content[0].text)


def changed(**by_id: dict[str, Any]) -> dict[str, Any]:
    plan = json.loads(json.dumps(PLAN))
    for o in plan["openings"]:
        o.update(by_id.get(o["id"], {}))
    return plan


def test_a_model_like_its_plan_has_no_differences(run, tmp_path):
    fake = house()
    result = ask(run, tmp_path, fake, "compare", plan=PLAN)
    out = answer(result)
    assert (out["count"], out["match"], out["pieces"]) == (0, 1.0, ["N00_walls"])
    assert Path(out["image"]).is_file() and result.content[1].type == "image"
    # the high window is looked at in a cut of its own
    assert next(p for m, p in fake.seen if m == "slice")["z"] == [1200, 2100]


def test_each_difference_is_named_with_its_size(run, tmp_path):
    model = changed(V1={"offset": 5200}, D1={"height": 1900}, V2={"width": 800, "offset": 8900})
    out = answer(ask(run, tmp_path, house(model), "compare", plan=PLAN))
    said = {d["kind"]: d["say"] for d in out["differences"]}
    assert said["opening_moved"] == "window V1 of wall W: moved 300 mm (+300 in x)"
    assert said["opening_width"] == "window V2 of wall W: 800 mm wide in the model, 600 in the drawing"
    assert said["opening_height"] == "door D1 of wall W: head at 1900 over the floor in the model, 2100 in the drawing"
    assert out["count"] == 3 and [d["n"] for d in out["differences"]] == [1, 2, 3]


def test_a_missing_opening_does_not_take_its_neighbours_gap(run, tmp_path):
    drawn = json.loads(json.dumps(PLAN))
    drawn["openings"].append(
        {"id": "D2", "wall": "W", "opening_kind": "door", "offset": 2100, "width": 900, "height": 2100}
    )
    out = answer(ask(run, tmp_path, house(), "compare", plan=drawn))
    assert [(d["kind"], "D2" in d["say"]) for d in out["differences"]] == [("opening_missing", True)]


def test_walls_missing_and_extra(run, tmp_path):
    less = json.loads(json.dumps(PLAN))
    less["walls"].pop()
    out = answer(ask(run, tmp_path, house(less), "compare", plan=PLAN))
    assert [d["kind"] for d in out["differences"]] == ["wall_missing"] and "wall P" in out["differences"][0]["say"]
    out = answer(ask(run, tmp_path, house(), "compare", plan=less))
    assert [d["kind"] for d in out["differences"]] == ["wall_extra"]


def test_other_origin_is_found_said_and_can_be_refused(run, tmp_path):
    away = json.loads(json.dumps(PLAN))
    for w in away["walls"]:
        w["axis"] = [[x + 12_000, y - 700] for x, y in w["axis"]]
    out = answer(ask(run, tmp_path, house(), "compare", plan=away))
    assert out["count"] == 0 and "moved [-12000.0, 700.0] mm" in out["alignment"]
    out = answer(ask(run, tmp_path, house(), "compare", plan=away, align="none"))
    assert "alignment" not in out and "poor_match" in out and out["count"] > 0


def lines_dxf(path: Path, plan: dict[str, Any], layer: str = "A-WALL") -> Path:
    doc = ezdxf.new("R2013")
    doc.units = ezdxf.units.MM
    for a, b, c, d in cmp.outline(cmp.plan_solid(Plan.model_validate(plan), 1200)):
        doc.modelspace().add_line((a, b), (c, d), dxfattribs={"layer": layer})
    doc.saveas(path)
    return path


def test_an_ordinary_dxf_is_compared_line_by_line(run, tmp_path):
    same = lines_dxf(tmp_path / "same.dxf", PLAN)
    out = answer(ask(run, tmp_path, house(), "compare", path=str(same)))
    assert out["count"] == 0 and out["layers"] == ["A-WALL"]
    other = lines_dxf(tmp_path / "other.dxf", changed(V1={"offset": 5200}))
    out = answer(ask(run, tmp_path, house(), "compare", path=str(other)))
    said = sorted(d["say"].split(" (")[0].split(":")[0] for d in out["differences"])
    assert said == ["open in the model, solid in the drawing", "solid in the model, open in the drawing"]


def test_what_cannot_be_compared_says_why(run, tmp_path):
    odd = lines_dxf(tmp_path / "odd.dxf", PLAN, layer="LAYER7")
    result = ask(run, tmp_path, house(), "compare", path=str(odd))
    assert result.is_error and "pass layers" in _text(result) and "LAYER7" in _text(result)
    result = ask(run, tmp_path, house(), "compare")
    assert result.is_error and "give path" in _text(result)
    nothing = FakeExtension(handlers={"slice": lambda p: {"cuts": [{"z": z, "pieces": []} for z in p["z"]]}})
    result = ask(run, tmp_path, nothing, "compare", plan=PLAN, elevation=3000)
    assert result.is_error and "nothing at z 4200" in _text(result)


def test_piece_shape_keeps_holes_and_reports_open_outlines():
    segs = cmp.outline(box(0, 0, 100, 100).difference(box(40, 40, 60, 60)))
    shape, closed = cmp.piece_shape(segs)
    assert closed and shape.area == pytest.approx(9600)
    assert cmp.piece_shape([(0, 0, 100, 0), (100, 0, 100, 100)]) == (cmp.Polygon(), False)


def test_turned_drawing_lands():
    ref = cmp.outline(cmp.plan_solid(Plan.model_validate(PLAN), 1200))
    model = cmp.moved(cmp.turned(ref, 90), 500, 250)
    land = cmp.align(model, ref, 20)
    assert land["turn"] == 90 and land["move"] == [500.0, 250.0] and land["match"] > 0.99


def test_look_makes_a_sheet_and_short_rows(run, tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir()

    def take(params: dict[str, Any]) -> Any:
        rows = []
        for i, name in enumerate(["front", "room", "void"]):
            img = Image.new("RGB", (300, 200), "white")
            if name != "void":
                ImageDraw.Draw(img).rectangle([50, 50, 200, 150], fill="red")
            path = folder / f"{name}.jpg"
            img.save(path)
            row = {"name": name, "path": str(path), "style": "shaded", "notes": ["said of all"]}
            if not i:
                row["frame"] = {"u": ["x", 0, 3000], "v": ["z", 0, 2000]}
            rows.append(row)
        return {"images": rows, "job_id": "j1", "hidden_tags": {"Old": 2}}

    fake = FakeExtension(handlers={"look": take})
    result = ask(run, tmp_path, fake, "look", views=["front", {"from": "left", "cut": {"axis": "z", "at": 1200}}])
    out = answer(result)
    sent = next(p for m, p in fake.seen if m == "look")
    assert sent["views"] == ["front", {"from": "left", "cut": {"axis": "z", "at": 1200.0}}]
    assert out["images"][0] == {"name": "front", "file": "front.jpg", "shows_mm": {"x": [0, 3000], "z": [0, 2000]}}
    assert "blank" in out["images"][2]["notes"][0] and out["notes"] == ["said of all"]
    assert out["hidden_tags"] == {"Old": 2} and (tmp_path / "shots").is_dir() and result.content[1].type == "image"


def test_inspect_answers_short_and_keeps_everything_in_a_file(run, tmp_path):
    where = [{"piece": f"p{i}", "say": "x"} for i in range(40)]
    full = {
        "summary": {"pieces": 90},
        "problems": {"found": [{"kind": "empty", "count": 40, "where": where}], "clean": []},
        "items": [{"name": f"p{i}"} for i in range(90)],
    }
    out = answer(ask(run, tmp_path, FakeExtension(handlers={"inspect": lambda p: full}), "inspect", limit=10))
    assert len(out["items"]) == 10 and out["items_not_listed"] == 80
    assert len(out["problems"]["found"][0]["where"]) == 5
    kept = json.loads(Path(out["everything_in"]).read_text(encoding="utf-8"))
    assert len(kept["items"]) == 90 and len(kept["problems"]["found"][0]["where"]) == 40


def test_measure_sends_only_what_was_given(run, tmp_path):
    fake = FakeExtension(handlers={"measure": lambda p: {"measures": [{"size": 1}]}})
    answer(ask(run, tmp_path, fake, "measure", items=[{"size": "tag:Walls"}, {"between": ["a", [0, 0, 0]]}]))
    sent = next(p for m, p in fake.seen if m == "measure")
    assert sent == {"items": [{"size": "tag:Walls"}, {"between": ["a", [0, 0, 0]]}]}


def test_export_model_takes_glb_and_drawings_take_levels(run, tmp_path):
    fake = FakeExtension(
        handlers={
            "export_model": lambda p: {"path": p["path"], "bytes": 1},
            "export_drawings": lambda p: {"dir": p["dir"], "images": [{"path": "C:/x/planta_P1_linea.png"}]},
        }
    )
    answer(ask(run, tmp_path, fake, "export_model", path="C:/x/a.glb", format="glb", hide="tag:Context"))
    level = {"name": "P1", "elevation": 450}
    out = answer(ask(run, tmp_path, fake, "export_drawings", dir="C:/x", levels=[level], fit="walls"))
    sent = dict(fake.seen)
    assert sent["export_model"] == {"path": "C:/x/a.glb", "format": "glb", "hide": "tag:Context"}
    assert sent["export_drawings"]["levels"] == [level] and "px_per_m" not in sent["export_drawings"]
    assert out["images"] == ["planta_P1_linea.png"]


def test_rulers_and_sheet():
    assert nice_step(18_000, 900) == 2000 and ticks(3000, -1000, 1000) == [-1000, 0, 1000, 2000, 3000]
    img = with_rulers(Image.new("RGB", (900, 600), "white"), {"u": ["x", 18_000, 0], "v": ["z", 0, 12_000]})
    assert img.size == (960, 630)
    page = sheet([(str(i), img) for i in range(6)])
    assert max(page.size) <= 1568 and len(jpeg(page)) <= 350_000


# --- zones, boxes and the sorting of differences --------------------------------------------------------


def sheet_dxf(path: Path, shift: tuple[float, float] = (40_000.0, 0.0)) -> Path:
    """Two plans side by side with titles: PLAN at the origin without its partition, and PLAN itself, shifted."""
    doc = ezdxf.new("R2013")
    doc.units = ezdxf.units.MM
    msp = doc.modelspace()
    less = json.loads(json.dumps(PLAN))
    less["walls"].pop()
    for title, plan, (dx, dy) in (("PLANTA BAJA", less, (0.0, 0.0)), ("PLANTA ALTA", PLAN, shift)):
        for a, b, c, d in cmp.outline(cmp.plan_solid(Plan.model_validate(plan), 1200)):
            msp.add_line((a + dx, b + dy), (c + dx, d + dy), dxfattribs={"layer": "A-WALL"})
        msp.add_text(title, height=300, dxfattribs={"layer": "TEXT"}).set_placement((2000 + dx, -900 + dy))
        for x in (1000, 5200, 6500):  # door swings, what makes it read as a plan
            msp.add_arc((x + dx, 200 + dy), 900, 0, 90, dxfattribs={"layer": "A-DOOR"})
    doc.saveas(path)
    return path


def test_a_zone_is_compared_in_its_own_coordinates(run, tmp_path):
    path = str(sheet_dxf(tmp_path / "sheet.dxf"))
    seen = answer(ask(run, tmp_path, house(), "cad_overview", path=path))
    assert len(seen["zones"]) == 2
    refused = ask(run, tmp_path, house(), "compare", path=path, layers=["A-WALL"])
    assert refused.is_error and "pass the zone" in _text(refused) and "Z2" in _text(refused)
    high = max(seen["zones"], key=lambda z: z["entities"])["id"]  # the one with the partition
    # the model in the coordinates cad_query answers for that zone
    lines = answer(ask(run, tmp_path, house(), "cad_query", path=path, zone=high, layers=["A-WALL"], limit=200))
    pts = [p for g in lines["groups"] for i in g["items"] for p in i["pts"]]
    x0, y0 = min(p[0] for p in pts), min(p[1] for p in pts)
    model = json.loads(json.dumps(PLAN))
    for w in model["walls"]:
        w["axis"] = [[x + x0, y + y0] for x, y in w["axis"]]
    out = answer(ask(run, tmp_path, house(model), "compare", path=path, zone=high, align="none"))
    assert (out["count"], out["match"], out["frame"]["zone"]) == (0, 1.0, high)
    low = next(z["id"] for z in seen["zones"] if z["id"] != high)
    out = answer(ask(run, tmp_path, house(), "compare", path=path, zone=low))
    assert [d["kind"] for d in out["differences"]] == ["wall"] and "solid in the model" in out["differences"][0]["say"]
    # only the half without the partition, the box written in either way
    for box_ in ([4500, -500, 9000, 7000], [[4500, -500], [9000, 7000]]):
        assert answer(ask(run, tmp_path, house(), "compare", path=path, zone=low, box=box_))["count"] == 0


def test_boxes_take_both_shapes_and_say_the_right_one(run, tmp_path):
    fake = FakeExtension(handlers={"inspect": lambda p: {"items": [], "summary": {}}})
    for inside in ([0, 0, 0, 100, 200, 300], [[100, 200, 0], [0, 0, 300]]):
        answer(ask(run, tmp_path, fake, "inspect", inside=inside))
    sent = [p["inside"] for m, p in fake.seen if m == "inspect"]
    assert sent == [[[0, 0, 0], [100, 200, 300]]] * 2
    for tool, args in (("inspect", {"inside": [0, 0, 5, 5]}), ("compare", {"path": "x.dxf", "box": [[0, 0], "x"]})):
        result = ask(run, tmp_path, fake, tool, **args)
        assert result.is_error and "refused its arguments" in _text(result) and "a box" in _text(result)
        assert "pydantic" not in _text(result)


def test_an_error_of_plomada_itself_is_not_raw_python(run, tmp_path, monkeypatch):
    def fails(*_: Any) -> Any:
        raise TypeError("float() argument must be a string")

    monkeypatch.setattr(cmp, "pick_pieces", fails)
    result = ask(run, tmp_path, house(), "compare", plan=PLAN)
    said = _text(result)
    assert result.is_error and "failed inside Plomada" in said and "float()" not in said
    assert "float()" in Path(said.rsplit("bug report: ", 1)[1].strip()).read_text(encoding="utf-8")


def pieces_of(*rows: tuple[str, str, Any]) -> list[dict[str, Any]]:
    return [{"piece": n, "tag": t, "segments": [list(s) for s in cmp.outline(shape)]} for n, t, shape in rows]


def sorted_out(model: list[dict[str, Any]], walls: Any, windows: list[Any], others: dict[str, Any]) -> list[Any]:
    soft = [s for w in windows for s in cmp.outline(w)]
    solid, _ = cmp.solid_of(model)
    layers = {n: cmp.outline(g) for n, g in others.items()}
    return cmp.compare_lines(solid, model, cmp.outline(walls) + soft, 20.0, soft, layers).differences


def test_differences_are_told_apart_from_details():
    wall, far_wall = box(0, 0, 4000, 200), box(0, 5000, 4000, 5200)
    pane, frame = box(4000, 90, 6000, 110), box(4000, 0, 6000, 200)
    leaf = box(1000, 210, 1040, 1100)
    model = pieces_of(("walls", "Walls", wall), ("glazing/(unnamed group)", "", pane), ("door leaf", "", leaf))
    rows = sorted_out(model, wall, [frame], {"A-DOOR": leaf})
    assert {r["kind"] for r in rows} == {"detail"}
    whys = " ".join(r["why"] for r in rows)
    assert "built another way" in whys and "layer A-DOOR" in whys
    # a wall the model lacks and a window with nothing near stay on top
    rows = sorted_out(model, cmp.unary_union([wall, far_wall]), [frame, box(8000, 0, 9000, 200)], {"A-DOOR": leaf})
    assert sorted(r["kind"] for r in rows if r["kind"] != "detail") == ["joinery", "wall"]
    assert next(r for r in rows if r["kind"] == "joinery")["say"].startswith("window or door: ")
    assert all(r["pieces"] for r in rows if r["only_in_model_mm"])


def test_look_sends_the_light_and_says_what_the_model_had(run, tmp_path):
    def take(params: dict[str, Any]) -> Any:
        path = tmp_path / "a.jpg"
        Image.new("RGB", (30, 20), "red").save(path)
        row = {"name": "a", "path": str(path), "style": "shaded", "light": "sun from west, 42 degrees high"}
        return {"images": [row], "shadows_in_model": "the model has its shadows on"}

    fake = FakeExtension(handlers={"look": take})
    out = answer(ask(run, tmp_path, fake, "look", views=["front"]))
    assert "shadows on" in out["shadows_in_model"] and out["images"][0]["light"].startswith("sun from west")
    sun = {"from": "east", "height": 30}
    answer(ask(run, tmp_path, fake, "look", views=[{"from": "left", "light": "model"}], light=sun))
    first, second = (p for m, p in fake.seen if m == "look")
    assert first["light"] == "even" and second["light"] == {"from": "east", "height": 30.0, "shadows": True}
    assert second["views"] == [{"from": "left", "light": "model"}]
