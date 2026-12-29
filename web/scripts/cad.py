"""Plano CAD -> casa, para el comparador de /flujo: mismo recuadro en mm en las dos imágenes."""
import asyncio, json, sys, time
from plomada import RAIZ, llamar
S = RAIZ / "modelo/salidas"; D = "C:/mcp/plomada-mcp/tests/fixtures/casa_minimalista.dxf"
ped = [("execute_ruby", {"code": "Sketchup.active_model.entities.clear!"}),
       ("build_from_autocad", {"dxf_path": D, "roof": "none"}),
       ("model_info", {}),
       ("look", {"views": [{"name": "planta", "cut": {"axis": "z", "at": 1500}}, {"name": "aerea", "from": "aerial_se", "light": "sun"}], "dir": (S / "cad").as_posix(), "width": 1600, "height": 1200})]
t = time.time(); out = asyncio.run(llamar(ped)); sys.stdout.reconfigure(encoding="utf-8")
(S / "cad_build.json").write_text(out[1], encoding="utf-8")
for o in out: print("==", o[:1300])
