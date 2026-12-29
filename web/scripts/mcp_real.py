"""Pide al MCP lo que muestra la web (error con rollback, look, measure, compare) sobre la casa ya construida."""
import asyncio, json, sys
from plomada import RAIZ, llamar
R, S = RAIZ / "modelo/ruby", RAIZ / "modelo/salidas"
L = lambda views, d, **k: ("look", {"views": views, "dir": (S / d).as_posix(), "width": 2000, "height": 1400, **k})
ped = [("execute_ruby", {"path": (R / "error_ejemplo.rb").as_posix(), "label": "error"}),
       L([{"name": "planta", "cut": {"axis": "z", "at": 1500}, "hide": ["Árbol*", "Tablero", "Ejes"]},
          {"name": "corte", "cut": {"axis": "x", "at": 5250, "look": "west"}, "hide": ["Árbol*", "Tablero", "Ejes"]},
          {"name": "frente", "from": "front", "light": "sun", "hide": ["Árbol*", "Tablero", "Ejes"]},
          {"name": "terraza", "eye": [8600, 900, 4900], "target": [3000, 4600, 4600], "fov": 60, "light": "sun"},
          {"name": "abierta", "from": "aerial_se", "cut": {"axis": "z", "at": 2400}, "hide": ["Árbol*", "Tablero", "Ejes"]}], "mcp"),
       ("inspect", {}),
       ("measure", {"items": [{"name": "alturas", "along": [[3000, 5600, 9000], [3000, 5600, -500]]},
                              {"name": "arco", "at": [3550, 125, 1200], "of": "N00 Muros"},
                              {"name": "paso_galeria", "passage": [3500, 1200, 0]},
                              {"name": "muros", "size": "N00 Muros"}]}),
       ("export_model", {"path": (S / "casa.glb").as_posix(), "format": "glb"}),
       ("save_model", {"path": (S / "casa.skp").as_posix()})]
out = asyncio.run(llamar(ped)); sys.stdout.reconfigure(encoding="utf-8")
json.dump([{"tool": t, "args": a, "out": o} for (t, a), o in zip(ped, out)], open(S / "mcp_real.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for (t, _), o in zip(ped, out): print("==", t, "\n", o[:900])
