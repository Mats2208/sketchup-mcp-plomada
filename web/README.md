# plomada-web

Sitio de Plomada 0.8 (Astro 7, sin frameworks de interfaz). Siete rutas estáticas. Hecho desde cero el 2026-12-29.

La casa del sitio es real: la construyen los scripts de `modelo/ruby` con `Plomada::Kit` en SketchUp, y los renders salen de ese GLB en Blender. El código, los tiempos, las medidas y los errores que se ven en la web se leen de esos mismos archivos.

```
pnpm.cmd dev        # 127.0.0.1:4331/sketchup-mcp-plomada
pnpm.cmd build      # dist/
uv run --no-config --no-project --with playwright python scripts/verificar.py http://127.0.0.1:4331/sketchup-mcp-plomada   # con el preview prendido
```

| Dónde | Qué |
|---|---|
| `src/data/kit.json` | Las 16 funciones del Kit. El ejemplo se muestra en la web y también genera su render |
| `src/data/herramientas.ts` | Las 51 herramientas del MCP |
| `src/data/casa.ts` | Une los scripts y las respuestas de Plomada con la portada y `/ruby` |
| `src/styles/tokens.css` | Colores, tipografías y medidas |
| `modelo/ruby`, `modelo/salidas` | Scripts de la casa y respuestas reales del MCP |
| `modelo/renders/web` | Renders listos para la web |

## Rehacer la casa y las imágenes

`PY` es el Python de `C:/mcp/plomada-mcp/.venv`.

1. `scripts/abrir_sketchup.cmd`: SketchUp propio en el puerto 7886, aparte del que esté abierto.
2. `PY scripts/construir.py`, `PY scripts/mcp_real.py`, `PY scripts/muestras.py`: casa, capturas y ejemplos del Kit. Vacían el modelo de esa instancia.
3. `PY scripts/cad.py` y `PY scripts/comparar.py`: la casa desde el DXF y la ventana corrida 400 mm. Copiar a mano la imagen de compare a `modelo/salidas/compare.png`, y exportar `modelo/salidas/cad.glb` con `export_model`, ocultando `tag:Ambientes`.
4. `bash scripts/render_todo.sh` (GPU local, unos 10 min) y `python scripts/imagenes.py`.

## Publicar

Cada push a `main` que toque `web/` publica el sitio en GitHub Pages (https://mats2208.github.io/sketchup-mcp-plomada/) con `.github/workflows/web.yml`. Las rutas internas pasan por `r()` (`src/data/rutas.ts`), porque el sitio vive en una subcarpeta.

Los GLB, el `.skp` y los renders sin recortar no están en el repo: se rehacen con los pasos de arriba. `abrir_sketchup.cmd` tampoco funciona en otra PC sin cambiarle las rutas.
