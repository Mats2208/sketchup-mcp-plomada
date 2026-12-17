"""0.7: fixes the wall junctions an architect's drawing leaves ambiguous, so a plan inferred from a real drawing
builds without hand edits. The extension refuses two walls that overlap without a junction it can resolve
("walls W5 and W15 overlap by 15.1 mm2 near (x, y) ... end one wall on the axis of the other"); repair_overlap
does exactly that: the wall end nearest the overlap is moved onto the other wall's axis (a T junction), or,
when neither wall ends there, the shorter wall is cut back to stop at the other's face. build_plan(repair=true)
retries with each fix and reports every one."""

from __future__ import annotations

import copy
import itertools
import math
import re
from typing import Any

OVERLAP = re.compile(
    r"walls (?P<a>\S+) and (?P<b>\S+) overlap by (?P<area>[\d.]+) mm2 near \((?P<x>-?[\d.]+), (?P<y>-?[\d.]+)\)"
)
SHORT = re.compile(r"wall (?P<a>\S+) is too short for its joints")
BLOCKED = re.compile(r"opening (?P<o>\S+) on wall (?P<w>\S+) is blocked by wall (?P<b>[^\s,]+)")
JOINT = re.compile(
    r"opening (?P<o>\S+) on wall (?P<w>\S+) crosses into a corner joint \((?P<lo>[\d.]+)-(?P<hi>[\d.]+) mm along wall "
    r"\S+ segment (?P<seg>\d+), whose straight run is (?P<runs>[\d.\- and]+)\)"
)
MAX_REPAIRS = 40
NOOP_MM = 1.0  # a fix that moves a wall end less than this changes nothing
MEET_MM = 5.0  # two wall ends this close are the same point


def _pt(v: Any) -> tuple[float, float]:
    return (float(v[0]), float(v[1]))


def _project(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> tuple[tuple[float, float], float, float]:
    """Nearest point to p on segment ab, its distance and the parameter t (0..1)."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy
    t = 0.0 if ll == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll))
    q = (a[0] + t * dx, a[1] + t * dy)
    return q, math.dist(p, q), t


def _segments(w: dict[str, Any]) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    pts = [_pt(v) for v in w["axis"]]
    if w.get("closed"):
        pts.append(pts[0])
    return list(itertools.pairwise(pts))


def _length(w: dict[str, Any]) -> float:
    return sum(math.dist(a, b) for a, b in _segments(w))


def _line_project(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> tuple[float, float]:
    """p projected on the infinite line ab."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    ll = dx * dx + dy * dy or 1.0
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / ll
    return (a[0] + t * dx, a[1] + t * dy)


def repair_overlap(plan: dict[str, Any], message: str) -> tuple[dict[str, Any], str] | None:
    """The plan with the junction the refusal names fixed, and a sentence saying how; None when the message is
    not a junction refusal this can fix."""
    m = OVERLAP.search(message)
    if m:
        return _fix_overlap(plan, m.group("a"), m.group("b"), (float(m.group("x")), float(m.group("y"))))
    m = SHORT.search(message)
    if m:
        return _drop(plan, m.group("a"), "too short for its joints")
    m = BLOCKED.search(message)
    if m:
        plan = copy.deepcopy(plan)
        plan["openings"] = [x for x in plan.get("openings", []) if x["id"] != m.group("o")]
        return plan, f"{m.group('o')} dropped: a wall ({m.group('b')}) meets {m.group('w')} inside it"
    m = JOINT.search(message)
    if m:
        return _fit_opening(plan, m)
    return None


def _fit_opening(plan: dict[str, Any], m: re.Match[str]) -> tuple[dict[str, Any], str] | None:
    """An opening that runs into a corner joint slides into the straight run it overlaps most (keeping its
    width); one wider than every run is dropped."""
    plan = copy.deepcopy(plan)
    ops = {o["id"]: o for o in plan.get("openings", [])}
    o = ops.get(m.group("o"))
    if o is None:
        return None
    lo, hi = float(m.group("lo")), float(m.group("hi"))
    runs = [tuple(float(v) for v in r.split("-")) for r in m.group("runs").split(" and ") if "-" in r]
    width = hi - lo
    best = None
    for a, b in runs:
        if b - a < width + 1.0:
            continue
        new_lo = min(max(lo, a + 0.5), b - width - 0.5)
        shift = new_lo - lo
        if best is None or abs(shift) < abs(best):
            best = shift
    if best is None:
        plan["openings"] = [x for x in plan["openings"] if x["id"] != o["id"]]
        return plan, f"{o['id']} dropped: {width:.0f} mm wide, wider than any straight run of {m.group('w')}"
    o["offset"] = round(o["offset"] + best, 1)
    return plan, f"{o['id']} slid {best:+.0f} mm along {m.group('w')} out of a corner joint"


def _fix_overlap(plan: dict[str, Any], ida: str, idb: str, p: tuple[float, float]) -> tuple[dict[str, Any], str] | None:
    plan = copy.deepcopy(plan)
    walls = {w["id"]: w for w in plan["walls"]}
    if ida not in walls or idb not in walls:
        return None
    best = None
    for mover, host in ((walls[ida], walls[idb]), (walls[idb], walls[ida])):
        if mover.get("closed"):
            continue
        for end in (0, -1):
            e = _pt(mover["axis"][end])
            d = math.dist(e, p)
            reach = max(mover["thickness"], host["thickness"]) * 2.0 + 200.0
            if d > reach:
                continue
            q, dist, _ = min((_project(e, a, b) for a, b in _segments(host)), key=lambda r: r[1])
            if best is None or d < best[0]:
                best = (d, mover, end, q, host, dist)
    if best is not None:
        _, mover, end, q, host, dist = best
        if dist < NOOP_MM:
            # the end already sits on the host's axis, so moving it changes nothing (0.7.1: this looped 40 times).
            # The real conflict is a second wall ending at the same point: two walls meeting on a third are one
            # wall running through it.
            e = _pt(mover["axis"][end])
            merged = _merge_at(plan, mover["id"], e)
            if merged is not None:
                return merged
            return None
        # keep the end on its own line: slide it along the wall's last segment onto the host axis
        nxt = _pt(mover["axis"][1 if end == 0 else -2])
        e = _pt(mover["axis"][end])
        hseg = min(_segments(host), key=lambda s: _project(e, *s)[1])
        hit = _intersect(e, nxt, hseg[0], hseg[1])
        reach = max(mover["thickness"], host["thickness"]) * 2.0 + 200.0
        if hit is None or math.dist(hit, e) > reach:  # nearly parallel: the crossing is far away
            hit = q
        old = mover["axis"][end]
        new = [round(hit[0], 1), round(hit[1], 1)] + ([old[2]] if len(old) > 2 else [])
        if math.dist(_pt(new), nxt) < max(mover["thickness"], 200.0):
            return _drop(plan, mover["id"], f"ends inside {host['id']}")
        mover["axis"][end] = new
        _shift_openings(plan, mover, end, e, _pt(new))
        return plan, (
            f"{mover['id']}: its end at ({e[0]:.0f}, {e[1]:.0f}) moved {math.dist(e, _pt(new)):.0f} mm onto "
            f"the axis of {host['id']} (a T junction)"
        )
    a, b = walls[ida], walls[idb]
    shorter = a if _length(a) <= _length(b) else b
    return _drop(plan, shorter["id"], f"crosses {(b if shorter is a else a)['id']} with no end near the crossing")


def _intersect(p1, p2, p3, p4) -> tuple[float, float] | None:
    """Where the line p1p2 crosses the line p3p4 (None when parallel)."""
    d = (p2[0] - p1[0]) * (p4[1] - p3[1]) - (p2[1] - p1[1]) * (p4[0] - p3[0])
    if abs(d) < 1e-9:
        return None
    t = ((p3[0] - p1[0]) * (p4[1] - p3[1]) - (p3[1] - p1[1]) * (p4[0] - p3[0])) / d
    return (p1[0] + t * (p2[0] - p1[0]), p1[1] + t * (p2[1] - p1[1]))


def _shift_openings(
    plan: dict[str, Any], wall: dict[str, Any], end: int, old: tuple[float, float], new: tuple[float, float]
) -> None:
    """Offsets run from the axis's first point: moving that point shifts every opening on the wall."""
    if end != 0:
        return
    nxt = _pt(wall["axis"][1])
    delta = math.dist(old, nxt) - math.dist(new, nxt)
    for o in plan.get("openings", []):
        if o["wall"] == wall["id"]:
            o["offset"] = max(0.0, round(o["offset"] - delta, 1))


# --- walls running through a third wall (0.7.1) ------------------------------------------------------------


def _bulge(v: Any) -> float:
    return float(v[2]) if len(v) > 2 else 0.0


def _seg_length(a: Any, b: Any) -> float:
    """Length of the segment a -> b along its arc when a carries a bulge."""
    c = math.dist(_pt(a), _pt(b))
    bu = _bulge(a)
    if abs(bu) < 1e-9 or c == 0.0:
        return c
    theta = 4.0 * math.atan(abs(bu))
    return c * theta / (2.0 * math.sin(theta / 2.0))


def _axis_length(axis: list[Any]) -> float:
    return sum(_seg_length(a, b) for a, b in itertools.pairwise(axis))


def _vertex(p: tuple[float, float], bulge: float) -> list[float]:
    return [p[0], p[1], bulge] if abs(bulge) > 1e-9 else [p[0], p[1]]


def _reversed_axis(axis: list[Any]) -> list[list[float]]:
    """The same polyline walked backwards: each arc keeps its shape, so its bulge moves to the segment's new
    first vertex and changes sign."""
    n = len(axis)
    return [_vertex(_pt(axis[i]), -_bulge(axis[i - 1]) if i > 0 else 0.0) for i in range(n - 1, -1, -1)]


def _on_axis_inside(p: tuple[float, float], w: dict[str, Any], tol: float = MEET_MM) -> bool:
    """Whether p lies on one of w's straight segments, away from that segment's ends."""
    for a, b in _segments(w):
        q, d, t = _project(p, a, b)
        if d < tol and 0.0 < t < 1.0 and math.dist(q, a) > tol and math.dist(q, b) > tol:
            return True
    return False


def _mergeable(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if a is b or a.get("closed") or b.get("closed"):
        return False
    if abs(float(a["thickness"]) - float(b["thickness"])) > 1.0:
        return False
    return all(a.get(k) == b.get(k) for k in ("height", "material", "justification"))


def _join(plan: dict[str, Any], a: dict[str, Any], b: dict[str, Any], p: tuple[float, float]) -> str:
    """Joins wall b onto wall a at their shared end p (a keeps its id); b's openings move onto a."""
    ax = a["axis"] if math.dist(_pt(a["axis"][-1]), p) <= MEET_MM else _reversed_axis(a["axis"])
    a_rev = ax is not a["axis"]
    bx = b["axis"] if math.dist(_pt(b["axis"][0]), p) <= MEET_MM else _reversed_axis(b["axis"])
    b_rev = bx is not b["axis"]
    la, lb = _axis_length(a["axis"]), _axis_length(b["axis"])
    for o in plan.get("openings", []):
        if o["wall"] == a["id"] and a_rev:
            o["offset"] = round(max(0.0, la - o["offset"] - o["width"]), 1)
        elif o["wall"] == b["id"]:
            off = lb - o["offset"] - o["width"] if b_rev else o["offset"]
            o["wall"] = a["id"]
            o["offset"] = round(max(0.0, la + off), 1)
    joint = _vertex(_pt(ax[-1]), _bulge(bx[0]))
    a["axis"] = [list(v) for v in ax[:-1]] + [joint] + [list(v) for v in bx[1:]]
    plan["walls"] = [w for w in plan["walls"] if w is not b]
    return f"{b['id']} joined to {a['id']} at ({p[0]:.0f}, {p[1]:.0f}): one wall running through the wall it met"


def _partner(plan: dict[str, Any], w: dict[str, Any], p: tuple[float, float]) -> dict[str, Any] | None:
    """Another wall ending at p that can join w, when p lies on a third wall's axis."""
    if not any(_on_axis_inside(p, h) for h in plan["walls"] if h is not w):
        return None
    for o in plan["walls"]:
        if not _mergeable(w, o):
            continue
        if any(math.dist(_pt(o["axis"][end]), p) <= MEET_MM for end in (0, -1)) and any(
            _on_axis_inside(p, h) for h in plan["walls"] if h is not w and h is not o
        ):
            return o
    return None


def _merge_at(plan: dict[str, Any], wid: str, p: tuple[float, float]) -> tuple[dict[str, Any], str] | None:
    plan = copy.deepcopy(plan)
    w = next((x for x in plan["walls"] if x["id"] == wid), None)
    if w is None:
        return None
    o = _partner(plan, w, p)
    if o is None:
        return None
    return plan, _join(plan, w, o, p)


def merge_through(plan: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Every pair of walls that end at the same point on a third wall's axis joined into one wall running
    through it (an architect draws the wall in two pieces either side of the one it crosses; the builder would
    see two ends at one point). Returns the new plan and one sentence per join."""
    plan = copy.deepcopy(plan)
    done: list[str] = []
    changed = True
    while changed:
        changed = False
        for w in plan["walls"]:
            if w.get("closed"):
                continue
            for end in (0, -1):
                p = _pt(w["axis"][end])
                o = _partner(plan, w, p)
                if o is not None:
                    done.append(_join(plan, w, o, p))
                    changed = True
                    break
            if changed:
                break
    return plan, done


def _drop(plan: dict[str, Any], wid: str, why: str) -> tuple[dict[str, Any], str] | None:
    plan = copy.deepcopy(plan)
    if len(plan["walls"]) <= 1:
        return None
    plan["walls"] = [w for w in plan["walls"] if w["id"] != wid]
    gone = [o["id"] for o in plan.get("openings", []) if o["wall"] == wid]
    plan["openings"] = [o for o in plan.get("openings", []) if o["wall"] != wid]
    return plan, f"{wid} dropped: {why}" + (f" (with its openings {', '.join(gone)})" if gone else "")
