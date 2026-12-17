"""0.7.1: several SketchUps at once.

Each SketchUp's extension listens on its own port (7883, or the next free one when another SketchUp holds it)
and writes %LOCALAPPDATA%\\Plomada\\instances\\<pid>.json. list_instances reads them, asks each SketchUp which
file it has open (status) and drops the entries of SketchUps that are gone.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import replace
from typing import Any

from .config import BridgeConfig
from .connection import SketchUpClient, busy_run
from .errors import BridgeError

PROBE_TIMEOUT_S = 3.0


async def _probe(cfg: BridgeConfig, port: int) -> dict[str, Any] | None:
    client = SketchUpClient(replace(cfg, port=port, connect_timeout_s=PROBE_TIMEOUT_S))
    try:
        return await asyncio.wait_for(client.call("status", {}, read_only=True), PROBE_TIMEOUT_S + 1.0)
    except (BridgeError, OSError, TimeoutError):
        return None
    finally:
        with contextlib.suppress(Exception):
            await client.close()


def others_announced(cfg: BridgeConfig) -> bool:
    """Whether another SketchUp left its entry: without one there is nothing to look for (knocking on ten ports takes
    seconds)."""
    for f in (cfg.data_dir / "instances").glob("*.json"):
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
            if int(json.loads(f.read_text(encoding="utf-8"))["port"]) != cfg.port:
                return True
    return False


async def list_instances(cfg: BridgeConfig, current_port: int | None = None) -> list[dict[str, Any]]:
    """Every running SketchUp with Plomada: port, pid, the file it has open, and whether the bridge uses it."""
    folder = cfg.data_dir / "instances"
    entries: dict[int, dict[str, Any]] = {}
    for f in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
            entries[int(info["port"])] = {"file": f, **info}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    # an extension older than 0.7.1 writes only endpoint.json, always on its configured port
    for port in {cfg.port, *(range(cfg.port, cfg.port + 10))} - set(entries):
        entries.setdefault(port, {"file": None, "port": port})
    probes = await asyncio.gather(*(_probe(cfg, p) for p in entries))
    out = []
    for (port, info), st in zip(entries.items(), probes, strict=True):
        busy = busy_run(replace(cfg, port=port)) if st is None and info.get("file") is not None else None
        if busy is not None:  # alive, but its pump waits for the Ruby it runs
            st = {"model_title": info.get("model_title"), "busy": busy, "server_version": info.get("server_version")}
        if st is None:
            if info.get("file") is not None:
                with contextlib.suppress(OSError):
                    info["file"].unlink()  # that SketchUp is gone
            continue
        out.append(
            {
                "port": port,
                "pid": st.get("pid", info.get("pid")),
                "model_title": st.get("model_title"),
                "model_path": st.get("model_path"),
                "sketchup_version": st.get("sketchup_version"),
                "server_version": st.get("server_version"),
                "in_use": port == current_port,
                **({"busy": busy} if busy else {}),
            }
        )
    return sorted(out, key=lambda d: d["port"])


def pick(instances: list[dict[str, Any]], which: str) -> dict[str, Any] | None:
    """The instance a port, a pid, or part of the open file's title or path names (case ignored)."""
    w = which.strip().lower()
    for i in instances:
        if w.isdigit() and int(w) in (i["port"], i.get("pid")):
            return i

    def names(i: dict[str, Any]) -> str:
        return f"{i.get('model_title') or ''}|{i.get('model_path') or ''}".lower()

    hits = [i for i in instances if w and w in names(i)]
    return hits[0] if len(hits) == 1 else None
