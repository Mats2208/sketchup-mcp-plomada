"""0.8: reading a drawing to understand it (cadread): overview, image, query, measure, hypotheses."""

from __future__ import annotations

import asyncio
import io
import json
import math
import os

import ezdxf
import pytest
from PIL import Image

from cadread_drawings import GROUND, odd_plan, sheet
from plomada_bridge import cadread
from plomada_bridge import cadread_index as index_module
from plomada_bridge.cadread import CadReadError


@pytest.fixture(autouse=True)
def own_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PLOMADA_CAD_CACHE", str(tmp_path / "cache"))
    index_module._memory.clear()


@pytest.fixture
def drawing(tmp_path):
    return str(sheet(tmp_path / "hoja.dxf"))


@pytest.fixture
def odd(tmp_path):
    return str(odd_plan(tmp_path / "rara.dxf"))


def items(answer):
    return [i for g in answer["groups"] for i in g["items"]]


# --- overview ---


def test_overview_separates_the_drawings_of_a_sheet(drawing):
    o = cadread.overview(drawing)
    assert [(z["id"], z["title"], z["kind"]) for z in o["zones"]] == [
        ("Z1", "PLANTA BAJA", "plan"),
        ("Z2", "PLANTA ALTA", "plan"),
        ("Z3", "CORTE A-A", "section"),
    ]
    assert o["units"]["unit"] == "m"
    assert o["units"]["sure"] is True
    roles = {la["name"]: la.get("reads_like") for la in o["layers"]}
    assert roles["MUROS"] == "wall"
    assert roles["PUERTAS"] == "door"
    json.dumps(o)


def test_plans_with_common_axes_share_their_coordinates(drawing):
    z1, z2 = (cadread.overview(drawing, z) for z in ("Z1", "Z2"))
    assert z1["axes_mm"] == z2["axes_mm"]
    assert z1["axes_mm"]["x"].keys() == {"1", "2"}
    assert z1["axes_mm"]["y"].keys() == {"A", "B"}
    assert z2["zone"]["aligned"]["by"].startswith("axes")
    place = {n[0]: n[1:] for n in z1["names"]}
    assert place == {n[0]: n[1:] for n in z2["names"]}
    assert place["SALA DE REUNIÓN"][0] < place["DEPÓSITO"][0]


def test_plans_without_axes_align_by_their_walls(tmp_path):
    import ezdxf

    path = sheet(tmp_path / "sin_ejes.dxf")
    doc = ezdxf.readfile(path)
    for e in list(doc.modelspace().query('*[layer=="EJES"]')):
        doc.modelspace().delete_entity(e)
    doc.saveas(path)
    z1, z2 = (cadread.overview(str(path), z) for z in ("Z1", "Z2"))
    assert "walls" in {z1["zone"]["aligned"]["by"], z2["zone"]["aligned"]["by"]}
    for a, b in zip(z1["names"], z2["names"], strict=True):
        assert a[0] == b[0]
        assert a[1:] == pytest.approx(b[1:], abs=2)


def test_levels_and_the_height_of_zero_come_from_the_section(drawing):
    o = cadread.overview(drawing, "Z3")
    assert [lv["level_m"] for lv in o["levels"]] == [0.0, 3.2, 6.4]
    assert o["levels"][1]["above_previous_mm"] == 3200
    assert o["level_zero_at_y"]["marks_agree_within_mm"] == 0


def test_a_header_unit_the_doors_contradict_is_overruled_and_said(tmp_path):
    u = cadread.overview(str(sheet(tmp_path / "mm.dxf", insunits=4)))["units"]
    assert (u["unit"], u["header"], u["sure"]) == ("m", "mm", False)
    assert "door" in u["doubts"][0]


def test_no_unit_and_no_doors_is_a_doubt_and_units_can_be_given(odd, tmp_path):
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 0
    doc.modelspace().add_line((0, 0), (5000, 0))
    doc.saveas(tmp_path / "nada.dxf")
    u = cadread.overview(str(tmp_path / "nada.dxf"))["units"]
    assert u["sure"] is False
    assert u["doubts"]
    assert cadread.overview(str(tmp_path / "nada.dxf"), units="cm")["units"]["mm_per_unit"] == 10
    with pytest.raises(CadReadError, match="units"):
        cadread.overview(odd, units="yd")


def test_a_frame_around_several_drawings_does_not_join_them(tmp_path):
    import ezdxf

    path = sheet(tmp_path / "marco.dxf")
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    ox, oy = GROUND
    msp.add_lwpolyline([(ox - 4, oy - 4), (ox + 42, oy - 4), (ox + 42, oy + 12), (ox - 4, oy + 12)], close=True)
    msp.add_line((ox + 13.5, oy - 4), (ox + 13.5, oy + 12))
    doc.saveas(path)
    titles = [z["title"] for z in cadread.overview(str(path))["zones"]]
    assert titles == ["PLANTA BAJA", "PLANTA ALTA", "CORTE A-A"]


def test_a_title_centred_in_a_wide_mtext_column_is_where_it_is_read(tmp_path):
    import ezdxf

    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 6
    doc.modelspace().add_mtext("\\pxqc;PLANTA BAJA", dxfattribs={"insert": (0, 0), "width": 100, "char_height": 1})
    doc.saveas(tmp_path / "t.dxf")
    (item,) = items(cadread.query(str(tmp_path / "t.dxf"), zone="all", text="planta"))
    b = cadread.overview(str(tmp_path / "t.dxf"))["box_mm"]
    assert item["at"][0] == pytest.approx((b[0] + b[2]) / 2, abs=600)


# --- query ---


def test_query_filters_and_gives_local_mm(drawing):
    r = cadread.query(drawing, zone="Z1", layers=["mur*"], types=["LINE"], limit=500)
    (group,) = r["groups"]
    assert (group["layer"], group["type"], group["count"]) == ("MUROS", "LINE", r["total"])
    assert max(i["len"] for i in group["items"]) == 10000
    assert cadread.query(drawing, zone="Z1", text="reunion")["total"] == 1
    assert cadread.query(drawing, zone="Z1", blocks=["PUERTA*"])["total"] == 1


def test_query_pages_without_losing_or_repeating(drawing):
    whole = [i["id"] for i in items(cadread.query(drawing, zone="Z1", limit=500))]
    got, offset = [], 0
    while offset is not None:
        page = cadread.query(drawing, zone="Z1", limit=7, offset=offset)
        got += [i["id"] for i in items(page)]
        offset = page.get("next_offset")
    assert got == whole
    assert len(set(got)) == len(got)


def test_box_keeps_what_enters_it_and_not_what_only_surrounds_it(odd):
    # inside the void's outline, off its diagonals: the outline's box covers it, its lines do not
    assert cadread.query(odd, box=[5300, 3100, 5600, 3300], layers=["PROYECCIONES"])["total"] == 0
    assert cadread.query(odd, box=[3900, 2900, 4300, 3300], layers=["PROYECCIONES"])["total"] == 2


def test_blocks_open_into_pieces_in_place(odd):
    r = cadread.query(odd, blocks=["MESA"])
    stretched, mirrored = sorted(items(r), key=lambda i: -i["at"][1])
    assert stretched["scale"] == [2, 1]
    assert mirrored["mirrored"] is True
    assert all({"rotation_deg", "mirrored"} <= set(i) for i in items(r)) and "counter-clockwise" in r["blocks"]
    x0, y0, x1, y1 = stretched["box"]
    assert (x1 - x0, y1 - y0) == (2000, 1000)
    inner = items(cadread.query(odd, blocks=["MESA"], types=["INSERT"], inside=True))
    lines = [i for i in inner if i.get("len") in (500, 1000) and len(i["pts"]) == 2]
    assert len(lines) == 2
    back = next(i for i in lines if i["len"] == 500)
    assert back["pts"][1][0] < back["pts"][0][0]  # the mirrored one points to -x


def test_hidden_layers_are_named_and_only_read_when_asked(odd):
    assert cadread.query(odd, layers=["APAGADA"])["total"] == 0
    assert cadread.query(odd, layers=["APAGADA"], hidden=True)["total"] == 1
    assert cadread.overview(odd, zone="all")["hidden_layers"] == {"APAGADA": 1}


# --- measure ---


def local(drawing, name):
    names = {n[0]: n[1:] for n in cadread.overview(drawing, "Z1")["names"]}
    return names[name]


def test_the_room_around_a_point(drawing):
    x, y = local(drawing, "DEPÓSITO")
    r = cadread.measure(drawing, "Z1", at=[x, y + 1000])["room"]
    assert r["area_m2"] == pytest.approx(3.7 * 7.6, abs=0.1)
    assert r["names"] == ["DEPÓSITO"]
    assert [d[2] for d in r["doors_x_y_width"]] == [900]
    assert r["openings_x_y_width"] == []


def test_every_named_room_with_its_door(drawing):
    r = cadread.measure(drawing, "Z1", rooms=True)["rooms"]["rooms"]
    assert [(q["names"], q["area_m2"]) for q in r] == [
        (["SALA DE REUNIÓN"], pytest.approx(5.8 * 7.6, abs=0.1)),
        (["DEPÓSITO"], pytest.approx(3.7 * 7.6, abs=0.1)),
    ]
    assert all(len(q["doors_x_y_width"]) == 1 for q in r)


def test_an_opening_without_a_leaf_is_closed_and_reported(tmp_path):
    import ezdxf

    path = sheet(tmp_path / "sin_hoja.dxf")
    doc = ezdxf.readfile(path)
    for e in list(doc.modelspace().query('*[layer=="PUERTAS"]')):
        doc.modelspace().delete_entity(e)
    doc.saveas(path)
    path = str(path)
    plan_id = cadread.overview(path)["zones"][0]["id"]
    names = {n[0]: n[1:] for n in cadread.overview(path, plan_id)["names"]}
    r = cadread.measure(path, plan_id, at=names["DEPÓSITO"])["room"]
    assert r["area_m2"] == pytest.approx(28.1, abs=0.2)
    assert [o[2] for o in r["openings_x_y_width"]] == [pytest.approx(900, abs=40)]
    whole = cadread.measure(path, plan_id, at=names["DEPÓSITO"], close_gaps=0)["room"]
    assert whole["area_m2"] > 70
    assert (
        cadread.measure(path, plan_id, at=[names["DEPÓSITO"][0], -1000 + names["DEPÓSITO"][1] - 4500])["room"]["closed"]
        is False
    )


def test_a_cut_names_what_it_crosses(drawing):
    x, y = local(drawing, "SALA DE REUNIÓN")
    r = cadread.measure(drawing, "Z1", cut=[[x - 5000, y], [x + 9000, y]], layers=["MUROS"])["cut"]
    assert [row[3] for row in r["crossings"]] == [200, 5800, 100, 3700, 200, None]


def test_wall_thicknesses_and_points(drawing):
    r = cadread.measure(drawing, "Z1", spacing=True, points=[[0, 0], [3000, 0], [3000, 4000]])
    assert [g["gap_mm"] for g in r["spacing"]["MUROS"]] == [200, 100]
    assert r["points"]["total_mm"] == 7000
    assert r["points"]["area_m2_if_closed"] == 6


def test_a_written_dimension_that_lies(odd):
    d = cadread.measure(odd, dimensions=True)["dimensions"]
    assert d["dimensions"] == 2
    (wrong,) = d["disagree"]
    assert (wrong["written"], wrong["measures"], wrong["off_mm"]) == ("3.50", 3000, 500)


def test_two_lines_and_the_gap_between_them(odd):
    lines = items(cadread.query(odd, layers=["MUROS"], types=["LINE"], box=[500, -50, 600, 250]))
    r = cadread.measure(odd, ids=[i["id"] for i in lines])["entities"]
    assert r["parallel_gap_mm"] == 200
    assert r["nearest_mm"] == 200


# --- hypotheses ---


def test_hypotheses_carry_evidence_and_what_infer_does_not_read(drawing):
    h = cadread.hypotheses(drawing, "Z1")
    assert all({"evidence", "sure"} <= w.keys() for w in h["deduced"]["walls"])
    (door,) = [o for o in h["deduced"]["openings"] if o["kind"] == "door"]
    assert door["sure"] == "high"
    assert door["width"] == pytest.approx(900, abs=2)
    (stair,) = h["also_seen"]["stairs"]
    assert (stair["lines"], stair["step_mm"], stair["width_mm"]) == (9, 280, 1200)
    # the door deduced stands where the room measured says
    x, y = door["at"]
    room = cadread.measure(drawing, "Z1", at=local(drawing, "DEPÓSITO"))["room"]
    assert room["doors_x_y_width"][0][:2] == pytest.approx([x, y], abs=60)
    assert cadread.hypotheses(drawing, "Z1") == h  # stored, the same answer


def test_hypotheses_point_at_the_odd_things(odd):
    h = cadread.hypotheses(odd, picture=True)
    seen = h["also_seen"]
    assert seen["slanted"][0]["deg"] == pytest.approx(71.6, abs=0.1)
    assert seen["curves"][0]["r"] == 3000
    assert seen["crossed_rectangles"][0]["size_mm"] == [3000, 2000]
    assert any("DOBLE ALTURA" in o.get("note", "") for o in seen["other_storeys"])
    assert os.path.isfile(h["picture"]["path"])


def test_no_walls_is_a_doubt_and_not_a_failure(tmp_path):
    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    doc.modelspace().add_circle((0, 0), 4000)
    doc.saveas(tmp_path / "c.dxf")
    h = cadread.hypotheses(str(tmp_path / "c.dxf"))
    assert h["doubts"][0]["what"] == "no walls deduced"
    assert h["also_seen"]["curves"][0]["what"] == "circle"


def test_a_curved_stair_is_seen(tmp_path):
    import math

    import ezdxf

    doc = ezdxf.new()
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    for r in (500, 1700):
        msp.add_arc((0, 0), r, 0, 180, dxfattribs={"layer": "ESCALERA"})
    for i in range(13):
        a = math.radians(15 * i)
        c, s = math.cos(a), math.sin(a)
        msp.add_line((500 * c, 500 * s), (1700 * c, 1700 * s), dxfattribs={"layer": "ESCALERA"})
    doc.saveas(tmp_path / "caracol.dxf")
    (stair,) = cadread.hypotheses(str(tmp_path / "caracol.dxf"))["also_seen"]["stairs"]
    assert (stair["what"], stair["lines"], stair["step_deg"]) == ("curved steps", 13, 15)
    assert (stair["r_inner"], stair["r_outer"]) == (500, 1700)


# --- image ---


def pixels(answer):
    return Image.open(io.BytesIO(open(answer["path"], "rb").read())).convert("RGB")


def test_the_picture_shows_things_where_its_ruler_says(odd, tmp_path):
    r = cadread.image(odd, box=[0, -1000, 12000, 9000], layers=["MUROS"], out=str(tmp_path / "i.png"))
    img = pixels(r)
    assert list(img.size) == r["px"]
    x0, _, _, y1 = r["shows_mm"]
    origin = cadread.overview(odd)["frame"]["origin_mm"]
    margin = 46
    # the middle of the lower face of the bottom wall, from its drawing coordinates
    at = (margin + (6000 - origin[0] - x0) / r["mm_per_px"], margin + (y1 - (0 - origin[1])) / r["mm_per_px"])
    near = [img.getpixel((round(at[0]), round(at[1]) + d)) for d in range(-2, 3)]
    assert min(sum(p) for p in near) < 150
    assert r["layers"] == {"MUROS": r["layers"]["MUROS"]}


def test_the_map_of_a_sheet_and_marks(drawing):
    r = cadread.image(drawing)
    assert r["map_of_zones"] is True
    plain = cadread.image(drawing, "Z1")
    marked = cadread.image(drawing, "Z1", marks=[{"at": [3000, 3000], "label": "acá"}], show_ids=True)
    assert plain["path"] != marked["path"]
    assert pixels(plain).tobytes() != pixels(marked).tobytes()
    with pytest.raises(CadReadError, match="mark"):
        cadread.image(drawing, "Z1", marks=[{"label": "nada"}])
    with pytest.raises(CadReadError, match="nothing to draw"):
        cadread.image(drawing, "Z1", layers=["NO EXISTE"])


# --- refusals, cache, child process ---


def test_refusals_say_what_to_do(drawing, tmp_path):
    with pytest.raises(CadReadError, match="Z1, Z2, Z3"):
        cadread.overview(drawing, "Z9")
    with pytest.raises(CadReadError, match="pass zone"):
        cadread.measure(drawing, rooms=True)
    with pytest.raises(CadReadError, match="nothing to measure"):
        cadread.measure(drawing, "Z1")
    with pytest.raises(CadReadError, match="not a file"):
        cadread.overview(str(tmp_path / "no.dxf"))
    (tmp_path / "x.txt").write_text("x")
    with pytest.raises(CadReadError, match=r"\.dxf or \.dwg"):
        cadread.overview(str(tmp_path / "x.txt"))
    (tmp_path / "rota.dxf").write_text("esto no es un dxf")
    with pytest.raises(CadReadError, match="cannot read"):
        cadread.overview(str(tmp_path / "rota.dxf"))


def test_the_index_is_stored_and_a_changed_file_is_read_again(odd, monkeypatch):
    cadread.query(odd)
    index_module._memory.clear()
    with monkeypatch.context() as m:
        m.setattr(index_module, "build_index", lambda p: pytest.fail("read again"))
        before = cadread.query(odd, layers=["MUROS"])["total"]
    import ezdxf

    doc = ezdxf.readfile(odd)
    doc.modelspace().add_line((300, 300), (900, 300), dxfattribs={"layer": "MUROS"})
    doc.saveas(odd)
    assert cadread.query(odd, layers=["MUROS"])["total"] == before + 1


def test_a_tampered_cache_runs_nothing_and_is_rebuilt(odd):
    import pickle

    class Evil:
        def __reduce__(self):
            return (os.putenv, ("CADREAD_EVIL", "1"))

    key = index_module._key(index_module.Path(odd))
    folder = index_module.cache_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.idx").write_bytes(pickle.dumps(Evil()))
    with pytest.raises(pickle.UnpicklingError):
        index_module._PlainUnpickler(io.BytesIO((folder / f"{key}.idx").read_bytes())).load()
    assert cadread.query(odd)["total"] > 0


def test_reading_leaves_the_drawing_as_it_was(odd):
    with open(odd, "rb") as f:
        before = f.read()
    cadread.hypotheses(odd, picture=True)
    with open(odd, "rb") as f:
        assert f.read() == before


def test_the_child_process_answers_the_same_and_refuses_the_same(drawing):
    assert asyncio.run(cadread.run("overview", path=drawing)) == cadread.overview(drawing)
    with pytest.raises(CadReadError, match="Z1, Z2, Z3"):
        asyncio.run(cadread.run("overview", path=drawing, zone="Z7"))
    with pytest.raises(CadReadError, match="not one of"):
        asyncio.run(cadread.run("os.system"))


def test_cancelling_kills_the_child(drawing, monkeypatch):
    import plomada_bridge.worker as worker

    started = []
    spawn = asyncio.create_subprocess_exec

    async def watch(*args, **kwargs):
        proc = await spawn(*args, **kwargs)
        started.append(proc)
        return proc

    monkeypatch.setattr(worker.asyncio, "create_subprocess_exec", watch)

    async def go() -> None:
        task = asyncio.create_task(cadread.run("hypotheses", path=drawing, zone="Z1"))
        while not started:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert started[0].returncode is not None


def test_fills_are_short_until_their_outline_is_asked(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = ezdxf.units.MM
    msp = doc.modelspace()
    msp.add_line((0, 0), (6000, 0))
    ring = [(3000 + 900 * math.cos(i / 50), 3000 + 900 * math.sin(i / 50)) for i in range(300)]
    for pts in (ring, [(0, 0), (500, 0), (500, 400), (0, 400)]):
        msp.add_hatch(dxfattribs={"layer": "FILL"}).paths.add_polyline_path(pts, is_closed=True)
    path = tmp_path / "fills.dxf"
    doc.saveas(path)
    r = cadread.query(str(path), types=["HATCH"])
    big, small = items(r)
    assert (
        big["outline_points"] >= 300 and "pts" not in big and big["box"] == pytest.approx([2100, 2100, 3900, 3900], 5)
    )
    assert len(small["pts"]) <= 5 and "detail=true" in r["fills"]
    whole = items(cadread.query(str(path), types=["HATCH"], detail=True))[0]
    assert len(whole["outlines"][0]["pts"]) >= 300


def test_a_turned_and_mirrored_block_says_how(tmp_path):
    doc = ezdxf.new("R2013")
    doc.units = ezdxf.units.MM
    doc.blocks.new("SEAT").add_lwpolyline([(0, 0), (400, 0), (400, 100)])
    for i, (turn, flip) in enumerate(((0, 1), (90, 1), (330, 1), (30, -1))):
        doc.modelspace().add_blockref("SEAT", (i * 1000, 0), dxfattribs={"rotation": turn, "yscale": flip})
    path = tmp_path / "seats.dxf"
    doc.saveas(path)
    rows = sorted(items(cadread.query(str(path), types=["INSERT"])), key=lambda i: i["at"][0])
    assert [(i["rotation_deg"], i["mirrored"]) for i in rows] == [(0, False), (90, False), (330, False), (30, True)]
