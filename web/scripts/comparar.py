"""Corre una ventana 400 mm en la casa del CAD y le pide a compare que encuentre la diferencia."""
import asyncio, json, sys, shutil, re
from plomada import RAIZ, llamar
S = RAIZ / "modelo/salidas"; D = "C:/mcp/plomada-mcp/tests/fixtures/casa_minimalista.dxf"
o = asyncio.run(llamar([("build_from_autocad", {"dxf_path": D, "roof": "none"}), ("get_plan", {})]))
p = json.loads(o[1]); ops = p.get("openings") or p["plan"]["openings"]; sys.stdout.reconfigure(encoding="utf-8")
print([(x["id"], x.get("opening_kind"), x["offset"], x["width"]) for x in ops])
v = [x for x in ops if x.get("opening_kind") == "window"][-1]
o = asyncio.run(llamar([("move_opening", {"id": v["id"], "offset": v["offset"] + 400}), ("compare", {"path": D, "elevation": 0})]))
(S / "compare.json").write_text(o[1], encoding="utf-8"); print(o[0][:300]); print(o[1][:3000])
