"""0.7.1: the levels an architect writes on sections and elevations (+6.01, -1.74, ±0.00, NPT +1.26).

A sheet gives every storey's height on its sections, not on its plans. read_levels collects every level mark
(text, mtext, block attributes and texts inside blocks), clusters equal values and returns them sorted with
how often and where each appears, and the rise between consecutive levels, so storey elevations come from
the drawing instead of being guessed.
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .dxf import load_drawing
from .extras import Region, in_region

LEVEL = re.compile(
    r"^\s*(?:N\.?\s?P\.?\s?T\.?|NPT|N\.?\s?T\.?\s?N\.?|NIV(?:EL)?\.?|NV\.?|LEVEL|LVL|EL\.?|N\.?)?\s*:?\s*"
    r"(?P<sign>[+\-±]|\+/-)\s?(?P<num>\d{1,5}(?:[.,]\d{1,3})?)\s*(?P<unit>m|mm|cm)?\s*$",
    re.IGNORECASE,
)
UNIT_TO_M = {"m": 1.0, "cm": 0.01, "mm": 0.001}


def _texts(e: Any, depth: int = 0) -> list[tuple[str, tuple[float, float]]]:
    kind = e.dxftype()
    out: list[tuple[str, tuple[float, float]]] = []
    if kind in ("TEXT", "ATTRIB"):
        p = e.dxf.insert
        out.append((e.dxf.text, (float(p.x), float(p.y))))
    elif kind == "MTEXT":
        p = e.dxf.insert
        out.append((e.plain_text(), (float(p.x), float(p.y))))
    elif kind == "INSERT" and depth < 4:
        for a in getattr(e, "attribs", []):
            out.extend(_texts(a, depth + 1))
        try:
            for ch in e.virtual_entities():
                out.extend(_texts(ch, depth + 1))
        except Exception:
            pass
    return out


def parse_level(text: str) -> float | None:
    """The level a mark says, in metres; None when the text is not a level mark."""
    m = LEVEL.match(text.replace("±", "±").strip())
    if not m:
        return None
    num = float(m.group("num").replace(",", "."))
    if "." not in m.group("num") and "," not in m.group("num") and not m.group("unit"):
        return None  # "+3" alone is a count or a note, not a level
    unit = (m.group("unit") or "m").lower()
    value = num * UNIT_TO_M[unit]
    return -value if m.group("sign") == "-" else value


def read_levels(path: str | Path, region: Region | None = None) -> dict[str, Any]:
    """Every level mark of the drawing (or of a region in drawing units), clustered to the centimetre."""
    doc = load_drawing(Path(path))
    found: dict[float, list[tuple[float, float]]] = defaultdict(list)
    for e in doc.modelspace():
        if e.dxftype() not in ("TEXT", "MTEXT", "INSERT"):
            continue
        if region is not None and not in_region(e, region):
            continue
        for text, at in _texts(e):
            v = parse_level(text)
            if v is not None and abs(v) < 500.0:
                found[round(v, 2)].append(at)
    levels = [
        {
            "level_m": v,
            "level_mm": round(v * 1000.0),
            "marks": len(at),
            "at": [[round(x, 2), round(y, 2)] for x, y in at[:6]],
        }
        for v, at in sorted(found.items())
    ]
    rises = [
        {"from_m": a["level_m"], "to_m": b["level_m"], "rise_mm": round((b["level_m"] - a["level_m"]) * 1000.0)}
        for a, b in itertools.pairwise(levels)
    ]
    return {
        "levels": levels,
        "rises": rises,
        "note": (
            "levels read from text marks (sections and elevations); a level written on many sections is a storey "
            "floor, one written once may be a sill, a parapet or a landing. Storey elevation = its floor level; "
            "storey height = the rise to the next floor minus the slab."
        ),
    }
