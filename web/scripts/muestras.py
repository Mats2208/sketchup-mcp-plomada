"""Corre el ejemplo de cada función del Kit (el mismo que muestra la web) y exporta su GLB."""
import asyncio, json, sys
from plomada import RAIZ, llamar
S = RAIZ / "modelo/salidas/kit"; S.mkdir(parents=True, exist_ok=True)
kit = json.loads((RAIZ / "src/data/kit.json").read_text(encoding="utf-8"))
LIMPIA = "Sketchup.active_model.entities.clear!\n"
solo = sys.argv[1:]
ped = []
for f in kit:
    if solo and f["id"] not in solo: continue
    ped.append(("execute_ruby", {"code": LIMPIA + "K = Plomada::Kit unless defined?(K)\n" + f["codigo"], "label": f["id"]}))
    if f["id"] not in ("material", "points", "info", "help"):
        ped.append(("export_model", {"path": (S / f"{f['id']}.glb").as_posix(), "format": "glb"}))
out = asyncio.run(llamar(ped)); sys.stdout.reconfigure(encoding="utf-8")
for (t, a), o in zip(ped, out): print(t, a.get("label", ""), o[:220].replace("\n", " ") if t == "execute_ruby" else o[-160:].replace("\n"," "))
