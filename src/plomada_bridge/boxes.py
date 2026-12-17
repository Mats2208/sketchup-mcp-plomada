"""Boxes as the tools take them: one shape of argument everywhere, [low corner, high corner] in one flat list, and
the same box written as two corners (how the answers of the model show it) taken as well."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import BeforeValidator, Field

PLAN = "[x0, y0, x1, y1]"
SPACE = "[x0, y0, z0, x1, y1, z1]"


def numbers(value: Any, count: int) -> bool:
    return (
        isinstance(value, list | tuple)
        and len(value) == count
        and all(isinstance(v, int | float) and not isinstance(v, bool) for v in value)
    )


def corners(value: Any, axes: int) -> list[list[float]] | None:
    """[[lows], [highs]] of either way of writing a box, corners in any order; None when it is not a box."""
    if numbers(value, 2 * axes):
        a, b = value[:axes], value[axes:]
    elif isinstance(value, list | tuple) and len(value) == 2 and all(numbers(p, axes) for p in value):
        a, b = value
    else:
        return None
    pairs = [sorted((float(p), float(q))) for p, q in zip(a, b, strict=True)]
    return [[p[0] for p in pairs], [p[1] for p in pairs]]


def _plan(value: Any) -> Any:
    if value is None:
        return None
    if (got := corners(value, 2)) is None:
        raise ValueError(f"a box in plan is {PLAN} in mm (or its two corners [[x, y], [x, y]]), got {str(value)[:80]}")
    return (*got[0], *got[1])


def _space(value: Any) -> Any:
    if value is None:
        return None
    if (got := corners(value, 3)) is None:
        raise ValueError(f"a box is {SPACE} in mm (or its two corners [[x, y, z], [x, y, z]]), got {str(value)[:80]}")
    return got


def _pieces_or_space(value: Any) -> Any:
    return corners(value, 3) or value


PlanBox = Annotated[
    tuple[float, float, float, float] | None,
    BeforeValidator(_plan),
    Field(description=f"{PLAN} in mm of the zone, as the ruler of cad_image shows them"),
]
SpaceBox = Annotated[
    list[list[float]],
    BeforeValidator(_space, json_schema_input_type=Annotated[list[float], Field(min_length=6, max_length=6)]),
]
Frame = Annotated[str | int | list[str | int] | list[list[float]] | None, BeforeValidator(_pieces_or_space)]

__all__ = ["PLAN", "SPACE", "Frame", "PlanBox", "SpaceBox", "corners"]
