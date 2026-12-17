"""The answer of execute_ruby as the agent reads it: short, with whatever is long left in a file."""

from __future__ import annotations

import asyncio
import contextlib
import json
import tempfile
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Context

OUTPUT_CHARS = 12_000  # printed text answered; a longer one goes to a file
RESULT_CHARS = 12_000  # returned value answered, as JSON
FILES_KEPT = 20  # such files kept in the temp folder
PROGRESS_S = 5.0  # s between signs of life during a run


def spill(text: str, kind: str) -> str:
    """Writes +text+ to the temp folder and returns its path; the oldest ones go."""
    folder = Path(tempfile.gettempdir())
    old = sorted(folder.glob("plomada_ruby_*.txt"))
    for f in old[: max(0, len(old) - FILES_KEPT + 1)]:
        with contextlib.suppress(OSError):
            f.unlink()
    path = folder / f"plomada_ruby_{time.time_ns()}_{kind}.txt"
    path.write_text(text, encoding="utf-8", newline="\n")
    return str(path)


def shorten(text: str, limit: int, kind: str) -> str:
    if len(text) <= limit:
        return text
    head, tail = text[: limit // 3], text[-(limit - limit // 3) :]
    return f"{head}\n[... {len(text) - limit} characters more, all of it in {spill(text, kind)} ...]\n{tail}"


def shape(answer: dict[str, Any]) -> dict[str, Any]:
    """Only what says something: no empty fields, no job counters."""
    out: dict[str, Any] = {"result": answer.get("result")}
    value = out["result"] if isinstance(out["result"], str) else json.dumps(out["result"], ensure_ascii=False)
    if len(value) > RESULT_CHARS:
        out["result"] = shorten(value, RESULT_CHARS, "result")
    if answer.get("result_type") == "inspect":
        out["result_type"] = "inspect"
    if text := answer.get("output"):
        out["output"] = shorten(text, OUTPUT_CHARS, "output")
        if answer.get("output_truncated"):
            out["output_truncated"] = True
    for key in ("changes", "files_written", "notes", "undo", "ran_ms"):
        if answer.get(key):
            out[key] = answer[key]
    return out


def compact(out: dict[str, Any]) -> str:
    """JSON with one line per field, per row of changes and per value of a long list: cheap to read, still JSON."""

    def dump(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = []
    for key, value in out.items():
        if key == "result" and isinstance(value, list) and len(value) > 1 and len(dump(value)) > 250:
            lines.append(f" {dump(key)}: [\n" + ",\n".join(f"  {dump(v)}" for v in value) + "]")
        elif key == "changes" and isinstance(value, dict):
            rows = []
            for k, v in value.items():
                if isinstance(v, list) and v and isinstance(v[0], dict | str):
                    rows.append(f"  {dump(k)}: [\n" + ",\n".join(f"   {dump(r)}" for r in v) + "]")
                else:
                    rows.append(f"  {dump(k)}: {dump(v)}")
            lines.append(f" {dump(key)}: {{\n" + ",\n".join(rows) + "}")
        else:
            lines.append(f" {dump(key)}: {dump(value)}")
    return "{\n" + ",\n".join(lines) + "\n}"


@contextlib.asynccontextmanager
async def keep_alive(ctx: Context | None, limit_s: float, what: str) -> AsyncIterator[None]:
    """SketchUp cannot report while it runs the code, so the bridge tells the client the call is alive."""

    async def tell() -> None:
        t0 = time.monotonic()
        while True:
            await asyncio.sleep(PROGRESS_S)
            spent = time.monotonic() - t0
            with contextlib.suppress(Exception):
                await ctx.report_progress(min(spent, limit_s), limit_s, f"{what}: running, {spent:.0f} s")  # type: ignore[union-attr]

    task = asyncio.create_task(tell()) if ctx is not None else None
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
