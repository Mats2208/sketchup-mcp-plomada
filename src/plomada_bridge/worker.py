"""0.7.1: the slow readers run in a child process, so a cancelled call really stops.

asyncio.to_thread cannot stop a thread: a cancelled plan_from_dxf on a whole architect's sheet went on reading
for minutes and, holding the GIL, slowed every read queued after it. run_infer starts
``python -m plomada_bridge.worker``, sends the job as JSON on stdin and reads the answer as JSON on stdout; a
cancellation kills the child at once. Several reads run side by side, one process each.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import sys
import traceback
from typing import Any

from .infer import InferError, InferOptions, LayerRoles, infer_plan

KILL_WAIT_S = 2.0


def _options_to_wire(opts: InferOptions) -> dict[str, Any]:
    out = dataclasses.asdict(opts)
    out["layers"] = opts.layers.model_dump() if opts.layers is not None else None
    return out


def _options_from_wire(raw: dict[str, Any]) -> InferOptions:
    raw = dict(raw)
    layers = raw.pop("layers", None)
    region = raw.pop("region", None)
    return InferOptions(
        layers=LayerRoles(**layers) if layers is not None else None,
        region=tuple(region) if region is not None else None,
        **raw,
    )


async def ask(module: str, job: dict[str, Any]) -> dict[str, Any]:
    """Runs ``python -m <module>`` with the job as JSON on stdin and returns the JSON it answers on stdout; a
    cancellation kills the child before it propagates."""
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        module,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await proc.communicate(json.dumps(job).encode())
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(proc.wait(), KILL_WAIT_S)
        raise
    try:
        return json.loads(out.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        tail = err.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RuntimeError(
            f"the reader process ended without an answer (exit {proc.returncode}): {' | '.join(tail)}"
        ) from None


async def run_infer(path: str, opts: InferOptions) -> dict[str, Any]:
    """infer_plan(path, opts).wire() in a child process; InferError comes back as InferError, and a
    cancellation kills the child before it propagates."""
    answer = await ask("plomada_bridge.worker", {"path": str(path), "options": _options_to_wire(opts)})
    if "error" in answer:
        if answer.get("kind") == "InferError":
            raise InferError(answer["error"])
        broken = RuntimeError(answer["error"])
        broken.add_note(answer.get("trace", ""))
        raise broken
    return answer["result"]


def main() -> None:
    job = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    try:
        result = infer_plan(job["path"], _options_from_wire(job["options"])).wire()
        answer: dict[str, Any] = {"result": result}
    except InferError as exc:
        answer = {"error": str(exc), "kind": "InferError"}
    except Exception as exc:  # reported to the parent, which raises it there
        answer = {
            "error": f"{type(exc).__name__}: {exc}",
            "kind": type(exc).__name__,
            "trace": traceback.format_exc(),
        }
    sys.stdout.buffer.write(json.dumps(answer, default=str).encode("utf-8"))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
