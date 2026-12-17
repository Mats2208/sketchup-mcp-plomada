"""Live check of the feedback tools (look, measure, inspect, compare, export_drawings, export_model) in a real
SketchUp, on a small house written in plain Ruby: nothing in it was made by Plomada.

    uv run python scripts/live_feedback.py              the development SketchUp (scripts/sketchup-dev.cmd, port 7884)
    uv run python scripts/live_feedback.py look scene   only the cases whose name contains one of these words

Needs "Allow execute_ruby", and refuses a model that already holds something. It leaves the model empty. The images
stay in %TEMP%/plomada_look and plomada_compare. Ends with a table and exit code 1 if anything failed.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import traceback
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev  # sets the development port and home before the bridge reads them  # noqa: F401, I001
from mcp.client import Client
from PIL import Image, ImageStat

from plomada_bridge.server import create_server

CLEAN = "m = Sketchup.active_model\nm.entities.clear!\nm.pages.to_a.each { |p| m.pages.erase(p) }\nnil"

# An 8 x 6 m storey and one above, walls 200 thick; a door 900 x 2100 at x 1000 and a window 1500 x 1100 on a sill
# of 1000 at x 4000, both in the south wall; a corridor 1100 wide; furniture, one piece of it in the air.
HOUSE = """
m = Sketchup.active_model
box = lambda do |ents, name, a, b, tag = nil|
  g = ents.add_group
  g.name = name
  g.layer = (m.layers[tag] || m.layers.add(tag)) if tag
  f = g.entities.add_face([[a[0], a[1]], [b[0], a[1]], [b[0], b[1]], [a[0], b[1]]].map { |x, y| [x.mm, y.mm, a[2].mm] })
  f.reverse! if f.normal.z < 0
  f.pushpull((b[2] - a[2]).mm)
  g
end
wall = lambda do |name, z, top, shift|
  g = m.entities.add_group
  g.name = name
  g.layer = m.layers['Walls'] || m.layers.add('Walls')
  e = g.entities
  out = e.add_face([[0, 0], [8000, 0], [8000, 6000], [0, 6000]].map { |x, y| [x.mm, y.mm, z.mm] })
  hole = e.add_face([[200, 200], [7800, 200], [7800, 5800], [200, 5800]].map { |x, y| [x.mm, y.mm, z.mm] })
  hole.erase!
  out.reverse! if out.normal.z < 0
  out.pushpull((top - z).mm)
  [[1000, 1900, z, z + 2100], [4000 + shift, 5500 + shift, z + 1000, z + 2100]].each do |x0, x1, z0, z1|
    f = e.add_face([[x0, z0], [x1, z0], [x1, z1], [x0, z1]].map { |x, q| [x.mm, 0, q.mm] })
    f.pushpull(f.normal.y > 0 ? 200.mm : -200.mm)
  end
  g
end
box.call(m.entities, 'slab_0', [0, 0, -150], [8000, 6000, 0], 'Slabs')
wall.call('walls_0', 0, 2700, args['shift'].to_i)
box.call(m.entities, 'slab_1', [0, 0, 2700], [8000, 6000, 2850], 'Slabs')
wall.call('walls_1', 2850, 5550, 0)
box.call(m.entities, 'roof', [0, 0, 5550], [8000, 6000, 5700], 'Slabs')
rooms = m.entities.add_group
rooms.name = 'furniture'
box.call(rooms.entities, 'corridor_side', [200, 3600, 0], [7800, 3700, 2700])
box.call(rooms.entities, 'cupboard', [200, 4800, 0], [7800, 5800, 2200])
box.call(rooms.entities, 'table', [3000, 1200, 0], [4600, 2000, 750])
box.call(rooms.entities, 'shelf_in_the_air', [6000, 1500, 900], [7000, 1800, 940])
2.times { box.call(rooms.entities, 'twice', [500, 2500, 0], [900, 2900, 450]) }
box.call(rooms.entities, 'sunk', [4400, 1700, 300], [5000, 2300, 600])
off = box.call(m.entities, 'spare', [9000, 0, 0], [9500, 500, 500], 'Hidden things')
off.layer.visible = false
m.entities.length
"""

PLAN: dict[str, Any] = {
    "walls": [{"id": "W", "axis": [[100, 100], [7900, 100], [7900, 5900], [100, 5900]], "thickness": 200, "closed": 1}],
    "openings": [
        {"id": "D1", "wall": "W", "opening_kind": "door", "offset": 900, "width": 900, "height": 2100},
        {
            "id": "V1",
            "wall": "W",
            "opening_kind": "window",
            "offset": 3900,
            "width": 1500,
            "sill": 1000,
            "height": 1100,
        },
    ],
}
STATE = """
m = Sketchup.active_model
c = m.active_view.camera
ro = m.rendering_options
[[c.eye, c.target].map { |p| p.to_a.map { |v| v.to_f.round(3) } }, c.perspective?, ro['RenderMode'],
 ro['DrawSilhouettes'], ro['BackgroundColor'].to_a, m.shadow_info['DisplayShadows'],
 m.layers.map { |l| [l.name, l.visible?] },
 m.entities.length, m.entities.grep(Sketchup::Group).map(&:hidden?), m.entities.active_section_plane.nil?,
 m.pages.selected_page&.name,
 m.options['PageOptions']['ShowTransition'],
 %w[UseSunForAllShading Light Dark NorthAngle ShadowTime Latitude City].map { |k|
   (v = m.shadow_info[k]).is_a?(Float) ? v.round(6) : v.to_s }]
"""

Case = Callable[["Live"], Awaitable[Any]]
CASES: dict[str, Case] = {}


def case(fn: Case) -> Case:
    CASES[fn.__name__] = fn
    return fn


def check(ok: Any, what: Any) -> None:
    if not ok:
        raise AssertionError(what)


def near(a: Any, b: float, tol: float = 1.0) -> bool:
    return isinstance(a, int | float) and abs(a - b) <= tol


class Live:
    def __init__(self, client: Any) -> None:
        self.client = client

    async def call(self, tool: str, **args: Any) -> dict[str, Any]:
        got = await self.client.call_tool(tool, args)
        said = " ".join(c.text for c in got.content if c.type == "text")
        if got.is_error:
            raise AssertionError(f"{tool}: {said}")
        return json.loads(said)

    async def ruby(self, code: str, **args: Any) -> Any:
        return (await self.call("execute_ruby", code=code, args=args))["result"]

    async def measure(self, **item: Any) -> dict[str, Any]:
        return (await self.call("measure", items=[item]))["measures"][0]


@case
async def look_at_everything_and_leave_no_trace(s: Live) -> Any:
    before = await s.ruby(STATE)
    views = [
        "front",
        "top",
        "z@1200",
        "x@1400:east",
        "aerial_ne+z@1200",
        {"eye": [4000, 3000, 1600], "target": [1500, 0, 1400]},
    ]
    out = await s.call("look", views=[*views, {"name": "alone", "only": "furniture/table", "style": "line"}])
    check(len(out["images"]) == 7 and "Hidden things" in out["hidden_tags"], out)
    for row in out["images"]:
        with Image.open(Path(out["folder"]) / row["file"]) as im:
            check(max(ImageStat.Stat(im.convert("L")).stddev) > 3, f"{row['name']} shows nothing")
    plan = out["images"][2]["shows_mm"]
    check(plan["x"][0] < 0 < 8000 < plan["x"][1], plan)
    after = await s.ruby(STATE)
    check(after == before, f"the model was left different: {before} {after}")
    await s.ruby("Sketchup.active_model.entities.add_group.name = 'last'")
    await s.call("look", views=["front"], hide="roof")
    await s.call("undo", steps=1)
    left = await s.ruby("Sketchup.active_model.entities.grep(Sketchup::Group).count { |g| g.name == 'last' }")
    check(left == 0, "look left a step of its own in the undo list")
    return out["folder"]


def light_of(out: dict[str, Any], n: int, box: tuple[float, float, float, float]) -> float:
    """Mean grey of a part of an image, box in shares of its size."""
    with Image.open(Path(out["folder"]) / out["images"][n]["file"]) as im:
        w, h = im.size
        part = im.convert("L").crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
        return ImageStat.Stat(part).mean[0]


@case
async def look_has_readable_floors_and_shadows_when_asked(s: Live) -> Any:
    await s.ruby("i = Sketchup.active_model.shadow_info\ni['DisplayShadows'] = true\ni['NorthAngle'] = 25\nnil")
    before = await s.ruby(STATE)
    room = {"eye": [400, 400, 1600], "target": [7000, 3000, 900]}
    even = await s.call("look", views=[room, "aerial"], hide=["slab_1", "walls_1", "roof"])
    check("shadows on" in even["shadows_in_model"], even)
    floor = light_of(even, 0, (0.35, 0.85, 0.65, 0.98))
    check(floor > 110, f"the floor is dark: {floor:.0f}")
    lit = await s.call(
        "look",
        views=["aerial", {"from": "aerial", "name": "low", "light": {"from": "east", "height": 20}}],
        light="sun",
        hide=["slab_1", "walls_1", "roof"],
    )
    check("shadows_in_model" not in lit and "east, 20 degrees" in lit["images"][1]["light"], lit)
    inside = (0.4, 0.4, 0.6, 0.6)
    check(abs(light_of(lit, 0, inside) - light_of(even, 1, inside)) > 2, "light=sun changed nothing")
    own = await s.call("look", views=["aerial"], light="model")
    check(own["images"][0]["light"] == "shadows on", own)
    after = await s.ruby(STATE)
    check(after == before, f"the sun was left different: {before} {after}")
    await s.ruby("i = Sketchup.active_model.shadow_info\ni['DisplayShadows'] = false\ni['NorthAngle'] = 0\nnil")
    return lit["folder"]


@case
async def scenes_with_their_tags_and_cut(s: Live) -> Any:
    await s.ruby(
        "m = Sketchup.active_model\nv = m.active_view\n"
        "v.camera = Sketchup::Camera.new([-200, -300, 200], [150, 100, 50], Z_AXIS, true, 35)\nm.pages.add('whole')\n"
        "m.layers['Slabs'].visible = false\n"
        "p = m.entities.add_section_plane([[0, 0, 1200.mm], [0, 0, -1]])\nm.entities.active_section_plane = p\n"
        "m.pages.add('open')\nm.layers['Slabs'].visible = true\nm.entities.active_section_plane = nil\n"
        "m.pages.selected_page = m.pages['whole']\nnil"
    )
    before = await s.ruby(STATE)
    out = await s.call("look", views=["scenes", "scene:open"])
    check([r["name"] for r in out["images"]] == ["scene:whole", "scene:open", "scene:open"], out)
    files = [Path(out["folder"]) / r["file"] for r in out["images"]]
    check(files[0].read_bytes() != files[1].read_bytes(), "both scenes look the same: the cut was lost")
    check(files[1].read_bytes() == files[2].read_bytes(), "one scene, two images")
    after = await s.ruby(STATE)
    check(after == before, f"the model was left different: {before} {after}")
    return files[1]


@case
async def measure_openings_storeys_and_passages(s: Live) -> Any:
    door = await s.measure(at=[1450, 100, 1000], of="walls_0")
    check(near(door["x"]["clear"], 900) and near(door["z"]["to"][0], 2100), door)
    window = await s.measure(at=[4750, 100, 1500], of="walls_0")
    check(near(window["x"]["clear"], 1500) and near(window["z"]["from"][0], 1000), window)
    down = await s.measure(along=[[2000, 3000, 7000], [2000, 3000, -1000]])
    airs = [r["air"] for r in down["crosses"] if "air" in r]
    check(near(airs[1], 2700) and near(airs[2], 2700), down)
    way = await s.measure(passage=[4000, 4200, 1000])
    check(near(way["width"], 1100) and near(way["headroom"], 2700), way)
    gap = await s.measure(between=["furniture/table", "walls_0"])
    check(near(gap["distance"], 1000), gap)
    size = (await s.measure(size="walls_0"))["size"]
    solid = (8 * 6 - 7.6 * 5.6) * 2.7 - 0.9 * 2.1 * 0.2 - 1.5 * 1.1 * 0.2
    check(near(size["thickness"], 200) and near(size["volume_m3"], solid, 0.01), size)


@case
async def measure_one_bad_question_among_good_ones(s: Live) -> Any:
    out = await s.call("measure", items=[{"size": "nothing_like_this"}, {"size": "roof"}])
    check("nothing is called" in out["measures"][0]["error"] and "size" in out["measures"][1], out)


@case
async def inspect_finds_what_was_planted(s: Live) -> Any:
    out = await s.call("inspect")
    found = {p["kind"]: p for p in out["problems"]["found"]}
    check("shelf_in_the_air" in json.dumps(found.get("floating")), found.get("floating"))
    check("furniture/twice" in json.dumps(found.get("duplicates")), found.get("duplicates"))
    check("sunk" in json.dumps(found.get("overlaps")), found.get("overlaps"))
    check("Hidden things" in json.dumps(found.get("hidden")), found)
    check("open_solids" in out["problems"]["clean"], found.get("open_solids"))
    await s.ruby(
        "g = Sketchup.active_model.entities.grep(Sketchup::Group).find { |x| x.name == 'furniture' }\n"
        "h = g.entities.add_group\n"
        "f = h.entities.add_face([[4610, 1500], [4630, 1500], [4630, 1520], [4610, 1520]].map { |x, y| "
        "[x.mm, y.mm, 400.mm] })\nf.reverse! if f.normal.z < 0\nf.pushpull(200.mm)\nnil"
    )
    handle = next(p for p in (await s.call("inspect", checks=["floating"]))["problems"]["found"])
    check(handle["count"] == 1 and "1 more hang" in handle["note"] and "furniture" in handle["note"], handle)
    await s.call("undo", steps=1)
    inside = await s.call("inspect", what="furniture", depth=2, checks=False)
    check(len(inside["items"]) == 7, [i["name"] for i in inside["items"]])  # furniture, and 6 names in it


@case
async def compare_the_same_house(s: Live) -> Any:
    out = await s.call("compare", plan=PLAN)
    check(out["count"] == 0 and out["pieces"] == ["walls_0"], out)
    up = await s.call("compare", plan=PLAN, elevation=2850)
    check(up["count"] == 0 and up["pieces"] == ["walls_1"], up)
    return out["image"]


@case
async def compare_with_another_origin(s: Live) -> Any:
    moved = json.loads(json.dumps(PLAN))
    moved["walls"][0]["axis"] = [[x + 12_000, y - 700] for x, y in moved["walls"][0]["axis"]]
    out = await s.call("compare", plan=moved)
    check(out["count"] == 0 and "[-12000.0, 700.0]" in out["alignment"], out)
    still = await s.call("compare", plan=moved, align="none")
    check(still["count"] > 0 and "poor_match" in still, still)


@case
async def compare_a_window_moved_300(s: Live) -> Any:
    await s.ruby(CLEAN)
    await s.ruby(HOUSE, shift=300)
    out = await s.call("compare", plan=PLAN)
    rows = [d["say"] for d in out["differences"]]
    check(len(rows) == 1 and "V1" in rows[0] and "moved 300 mm (+300 in x)" in rows[0], rows)
    return out["image"]


@case
async def drawings_of_a_model_plomada_did_not_make(s: Live) -> Any:
    folder = tempfile.mkdtemp(prefix="plomada_live_")
    before = await s.ruby(STATE)
    out = await s.call("export_drawings", dir=folder, styles=["line"], px_per_m=60)
    check([v["elevation"] for v in out["levels"]] == [0, 2850], out["levels"])
    mine = await s.call(
        "export_drawings", dir=folder, views=["plans"], styles=["line"], levels=[{"name": "P1", "elevation": 2850}]
    )
    check("planta_P1_linea.png" in mine["images"] and mine["levels_from"] == "given", mine)
    check(await s.ruby(STATE) == before, "the model was left different")
    return folder


@case
async def glb_says_what_was_left_out(s: Live) -> Any:
    path = Path(tempfile.mkdtemp(prefix="plomada_live_")) / "house.glb"
    whole = await s.call("export_model", path=str(path), format="glb")
    check(whole["contents"]["triangles"] > 100 and "Hidden things" in json.dumps(whole["left_out"]), whole)
    part = await s.call("export_model", path=str(path), format="glb", only="roof")
    check(part["contents"]["triangles"] == 12, part)
    return path


async def main(words: list[str]) -> int:
    failed = 0
    async with Client(create_server()) as client:
        s = Live(client)
        if await s.ruby("Sketchup.active_model.entities.length"):
            print("the model is not empty: open a new one")
            return 1
        for name, fn in CASES.items():
            if words and not any(w in name for w in words):
                continue
            t0 = time.monotonic()
            try:
                await s.ruby(HOUSE)
                note = await fn(s)
                print(f"ok    {time.monotonic() - t0:5.1f} s  {name}  {note or ''}")
            except Exception as exc:
                failed += 1
                print(f"FAIL  {time.monotonic() - t0:5.1f} s  {name}: {exc}")
                if not isinstance(exc, AssertionError):
                    traceback.print_exc()
            finally:
                await s.ruby(CLEAN)
    print("all good" if not failed else f"{failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
