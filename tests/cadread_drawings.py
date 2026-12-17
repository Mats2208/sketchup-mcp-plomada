"""Synthetic drawings for the cadread tests: a sheet in metres with two plans of one building and a section."""

from __future__ import annotations

from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

GROUND = (100.0, 50.0)  # where each plan's local (0, 0) falls on the sheet, metres
UPPER = (130.0, 50.0)
SECTION = (165.0, 50.0)


def door_block(doc, name: str = "PUERTA 90") -> None:
    """A 0.90 leaf open at 90 degrees, hinged at the origin, closing along +x."""
    b = doc.blocks.new(name)
    b.add_line((0, 0), (0, 0.9), dxfattribs={"layer": "0"})
    b.add_arc((0, 0), 0.9, 0, 90, dxfattribs={"layer": "0"})


def wall(msp, x0: float, y0: float, x1: float, y1: float) -> None:
    """A wall as its closed outline's four lines."""
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    for a, b in zip(pts, pts[1:] + pts[:1], strict=True):
        msp.add_line(a, b, dxfattribs={"layer": "MUROS"})


def plan(doc, at: tuple[float, float], title: str, stair: bool) -> None:
    """10 x 8 m outside, 0.20 walls, a partition at x 6 with a door, two rooms, axes 1-2 and A-B."""
    msp = doc.modelspace()
    ox, oy = at
    wall(msp, ox, oy, ox + 10, oy + 0.2)
    wall(msp, ox, oy + 7.8, ox + 10, oy + 8)
    wall(msp, ox, oy + 0.2, ox + 0.2, oy + 7.8)
    wall(msp, ox + 9.8, oy + 0.2, ox + 10, oy + 7.8)
    # partition 0.10 thick with a 0.90 opening from y 1.0 to 1.9
    wall(msp, ox + 6, oy + 0.2, ox + 6.1, oy + 1.0)
    wall(msp, ox + 6, oy + 1.9, ox + 6.1, oy + 7.8)
    msp.add_blockref("PUERTA 90", (ox + 6.05, oy + 1.0), dxfattribs={"layer": "PUERTAS", "rotation": 90})
    t = {"layer": "TEXTOS", "char_height": 0.2, "attachment_point": 5}
    msp.add_mtext("SALA DE\nREUNIÓN", dxfattribs={**t, "insert": (ox + 3, oy + 4)})
    msp.add_mtext("DEPÓSITO", dxfattribs={**t, "insert": (ox + 8, oy + 4)})
    msp.add_mtext(title, dxfattribs={**t, "char_height": 0.5, "insert": (ox + 5, oy - 2.6)})
    for label, x in (("1", 0.1), ("2", 9.9)):
        bubble(msp, label, ox + x, oy + 10)
    for label, y in (("B", 0.1), ("A", 7.9)):
        bubble(msp, label, ox - 2, oy + y)
    if stair:
        for i in range(9):
            msp.add_line((ox + 1 + 0.28 * i, oy + 6.4), (ox + 1 + 0.28 * i, oy + 7.6), dxfattribs={"layer": "ESCALERA"})


def bubble(msp, label: str, x: float, y: float) -> None:
    msp.add_circle((x, y), 0.4, dxfattribs={"layer": "EJES"})
    msp.add_text(label, height=0.3, dxfattribs={"layer": "EJES"}).set_placement(
        (x, y), align=TextEntityAlignment.MIDDLE_CENTER
    )


def section(doc, at: tuple[float, float]) -> None:
    msp = doc.modelspace()
    ox, oy = at
    for i, level in enumerate(("±0.00", "+3.20", "+6.40")):
        y = oy + 3.2 * i
        msp.add_line((ox, y), (ox + 10, y), dxfattribs={"layer": "CORTES"})
        msp.add_line((ox, y - 0.2), (ox + 10, y - 0.2), dxfattribs={"layer": "CORTES"})
        msp.add_text(level, height=0.2, dxfattribs={"layer": "COTAS", "insert": (ox + 10.5, y)})
    for x in (0, 0.2, 4, 4.2, 9.8, 10):
        msp.add_line((ox + x, oy), (ox + x, oy + 6.4), dxfattribs={"layer": "CORTES"})
    for x in range(1, 4):
        msp.add_line((ox + x, oy), (ox + x, oy + 3), dxfattribs={"layer": "CORTES"})
    msp.add_text("CORTE A-A", height=0.5, dxfattribs={"layer": "TEXTOS", "insert": (ox + 3, oy - 2)})


def sheet(path: Path, insunits: int = 6) -> Path:
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = insunits
    door_block(doc)
    plan(doc, GROUND, "PLANTA BAJA", stair=True)
    plan(doc, UPPER, "PLANTA ALTA", stair=False)
    section(doc, SECTION)
    doc.saveas(path)
    return path


def odd_plan(path: Path) -> Path:
    """One plan in mm with what a wall reader misses: a slanted wall, a curve, a void, a wrong dimension, a block
    stretched and mirrored, a layer turned off."""
    doc = ezdxf.new("R2018", setup=True)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    w = {"layer": "MUROS"}
    for a, b in (
        ((0, 0), (12000, 0)), ((0, 200), (12000, 200)),
        ((0, 9000), (12000, 9000)), ((0, 8800), (12000, 8800)),
        ((0, 0), (0, 9000)), ((200, 200), (200, 8800)),
        ((12000, 0), (15000, 9000)), ((11790, 0), (14790, 9000)),
    ):  # fmt: skip
        msp.add_line(a, b, dxfattribs=w)
    msp.add_arc((6000, 0), 3000, 180, 360, dxfattribs={"layer": "LOSA"})
    void = {"layer": "PROYECCIONES"}
    msp.add_lwpolyline([(4000, 3000), (7000, 3000), (7000, 5000), (4000, 5000)], close=True, dxfattribs=void)
    msp.add_line((4000, 3000), (7000, 5000), dxfattribs=void)
    msp.add_line((4000, 5000), (7000, 3000), dxfattribs=void)
    msp.add_text("DOBLE ALTURA", height=200, dxfattribs={"layer": "TEXTOS", "insert": (4500, 5200)})
    for i, text in enumerate(("<>", "3.50")):
        msp.add_linear_dim(
            base=(0, -1500 - 800 * i), p1=(0, 0), p2=(3000, 0), text=text, dxfattribs={"layer": "COTAS"}
        ).render()
    b = doc.blocks.new("MESA")
    b.add_circle((0, 0), 500)
    b.add_line((0, 0), (500, 0))
    msp.add_blockref("MESA", (9000, 6000), dxfattribs={"layer": "MOBILIARIO", "xscale": 2.0, "yscale": 1.0})
    msp.add_blockref("MESA", (9000, 3000), dxfattribs={"layer": "MOBILIARIO", "xscale": -1.0})
    doc.layers.add("APAGADA").off()
    msp.add_line((1000, 1000), (2000, 1000), dxfattribs={"layer": "APAGADA"})
    doc.saveas(path)
    return path
