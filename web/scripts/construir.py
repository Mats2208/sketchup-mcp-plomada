"""Corre los scripts de la casa, guarda la respuesta real de cada corrida y exporta un GLB por etapa."""
import asyncio, json, sys
from plomada import RAIZ, llamar
R, S = RAIZ / "modelo/ruby", RAIZ / "modelo/salidas"
orden = ["01_ejes", "02_muros", "03_planta_alta", "04_detalle", "05_sitio"]
ped = [("execute_ruby", {"code": "Sketchup.active_model.entities.clear!", "label": "00_vaciar"})]
ped += [("execute_ruby", {"path": (R / f"{n}.rb").as_posix(), "label": n}) for n in orden]
ped += [("export_model", {"path": (S / "casa.glb").as_posix(), "format": "glb"}),
        ("inspect", {"limit": 40})]
out = asyncio.run(llamar(ped))
sys.stdout.reconfigure(encoding="utf-8")
for (t, a), o in zip(ped, out):
    n = a.get("label", t); (S / f"{n}.json").write_text(o, encoding="utf-8"); print("==", n, "\n", o[:160])
