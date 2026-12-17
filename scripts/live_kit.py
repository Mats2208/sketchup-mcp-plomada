"""Live check of the Ruby kit (Plomada::Kit) and of every Ruby example of the skill, in a real SketchUp: each one runs
through the MCP server as an agent would run it, on an empty model, and is photographed.

    uv run python scripts/live_kit.py                the development SketchUp (scripts/sketchup-dev.cmd, port 7884)
    uv run python scripts/live_kit.py walls roof     only the cases whose name contains one of these words

Needs "Allow execute_ruby", and refuses a model that already holds something. It leaves the model empty. The images
and the sheets stay in %TEMP%/plomada_kit. Ends with a table and exit code 1 if anything failed.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from mcp.client import Client
from PIL import Image

import dev  # sets the development port and home before the bridge reads them
from plomada_bridge.contact import jpeg, sheet
from plomada_bridge.server import create_server

CLEAN = "m = Sketchup.active_model\nm.entities.clear!\nm.pages.to_a.each { |p| m.pages.erase(p) }\nnil"
HELP = "Plomada::Kit::DOCS.keys.map { |k| [k, Plomada::Kit.help(k)[2]] }"
NOTHING_DRAWN = {"kit:material", "kit:points", "kit:help"}
OUT = Path(tempfile.gettempdir()) / "plomada_kit"


def skill_examples() -> dict[str, str]:
    """Every ```ruby block of the skill, by file and order."""
    out = {}
    for md in sorted((dev.ROOT / "skill").rglob("*.md")):
        for i, code in enumerate(re.findall(r"^```ruby\n(.*?)^```", md.read_text(encoding="utf-8"), re.M | re.S), 1):
            out[f"{md.stem}:{i}"] = code
    return out


async def main(words: list[str]) -> int:
    OUT.mkdir(exist_ok=True)
    rows: list[tuple[str, str, str]] = []
    shots: list[tuple[str, Path]] = []
    async with Client(create_server()) as client:

        async def ruby(code: str) -> tuple[bool, Any]:
            res = await client.call_tool("execute_ruby", {"code": code})
            text = res.content[0].text
            return (False, text) if res.is_error else (True, json.loads(text))

        ok, n = await ruby("Sketchup.active_model.entities.length")
        if not ok or n["result"]:
            print(f"refusing: {n if not ok else 'the model already holds something; open an empty one'}")
            return 1
        ok, found = await ruby(HELP)
        cases = {f"kit:{name}": code for name, code in found["result"]} | skill_examples()
        for name, code in cases.items():
            if words and not any(w in name for w in words):
                continue
            await ruby(CLEAN)
            ok, got = await ruby(code)
            if not ok:
                rows.append((name, "FAILED", got))
                continue
            changes = got["changes"]
            open_ones = [w for w in changes.get("warnings", []) if "closed solids" in w or "exactly on" in w]
            drawn = "created" in changes
            if open_ones or (not drawn and name not in NOTHING_DRAWN and name.startswith("kit:")):
                rows.append((name, "FAILED", "; ".join(open_ones) or "it drew nothing"))
            else:
                rows.append((name, "ok", changes["summary"] if drawn else str(got["result"])[:90]))
            if drawn:
                view = {"name": name.replace(":", "_"), "from": "aerial"}
                args = {"views": [view], "dir": OUT.as_posix(), "width": 640, "height": 440}
                seen = await client.call_tool("look", args)
                if seen.is_error:
                    rows.append((name, "FAILED", seen.content[0].text))
                else:
                    shots.append((name, OUT / json.loads(seen.content[0].text)["images"][0]["file"]))
        await ruby(CLEAN)
    if shots:
        for n in range(0, len(shots), 9):
            path = OUT / f"sheet_{n // 9 + 1}.jpg"
            path.write_bytes(jpeg(sheet([(name, Image.open(f)) for name, f in shots[n : n + 9]])))
            print(path)
    for name, state, what in rows:
        print(f"{state:7} {name:18} {what}")
    return int(any(state != "ok" for _, state, _ in rows))


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
