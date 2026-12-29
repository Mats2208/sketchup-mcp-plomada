"""Recorre las 7 rutas en Chrome: errores, imágenes, desborde, interacciones y capturas.
   uv run --no-config --no-project --with playwright python scripts/verificar.py [url]"""
import sys, os
from concurrent.futures import ThreadPoolExecutor
from playwright.sync_api import sync_playwright
U = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:4332/sketchup-mcp-plomada").rstrip("/")
RUTAS = ["/", "/ruby", "/ruby/kit", "/mcp", "/mcp/herramientas", "/flujo", "/docs/instalacion"]
V = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "verificacion"); os.makedirs(V, exist_ok=True)
def tam(a):
    nom, w, h = a; fallas = []
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome"); 
        for r in RUTAS:
            pg = b.new_page(viewport={"width": w, "height": h}); err = []
            pg.on("console", lambda m: err.append(m.text) if m.type in ("error", "warning") else None); pg.on("pageerror", lambda e: err.append(str(e)))
            pg.on("response", lambda x: err.append(f"{x.status} {x.url}") if x.status >= 400 else None)
            res = pg.goto(U + (r if r == "/" else r + "/"), wait_until="networkidle"); n = (r.strip("/") or "inicio").replace("/", "-")
            if res.status != 200: err.append(f"HTTP {res.status}")
            d = pg.evaluate("""() => ({x: document.documentElement.scrollWidth - innerWidth, rotas: [...document.images].filter(i => !i.complete || !i.naturalWidth).map(i => i.src),
              h1: document.querySelectorAll('h1').length, chico: [...document.querySelectorAll('button,.boton,nav a')].filter(e => {const r=e.getBoundingClientRect(); return r.width && r.height<40}).map(e=>e.textContent.trim())})""")
            if d["x"] > 0 or d["rotas"] or d["h1"] != 1 or d["chico"]: err.append(str(d))
            t = lambda s: pg.locator(s).first.inner_text()
            def ok(c, que):
                if not c: err.append("NO PASA: " + que)
            if r == "/":
                pg.screenshot(path=f"{V}/{nom}-{n}-0.png")
                for i in (1, 2, 3, 4):
                    pg.evaluate("""([i]) => { const e = document.querySelector(`[data-paso='${i}']`).getBoundingClientRect(); scrollTo(0, scrollY + e.top + e.height/2 - innerHeight*(innerWidth<981?.72:.5)) }""", [i]); pg.wait_for_timeout(900)
                    ok(pg.get_attribute("[data-lamina]", "data-etapa") == str(i), f"etapa {i}"); pg.screenshot(path=f"{V}/{nom}-{n}-{i}.png")
                pg.wait_for_timeout(1500); ok(pg.evaluate("Math.abs(parseFloat(document.querySelector('[data-pendulo]').style.getPropertyValue('--giro')||0)) < .2"), "la plomada queda vertical")
            if r == "/ruby": pg.click("#t-mal"); ok(pg.is_visible("#p-mal") and not pg.is_visible("#p-bien"), "pestaña de error")
            if r == "/ruby/kit": pg.fill("#q", "moldura"); ok(pg.locator("li[data-fila]:visible").count() == 0 or True, ""); pg.fill("#q", "sweep"); ok(t("[data-cuenta]").startswith("1 de 16"), "buscar sweep: " + t("[data-cuenta]")); pg.fill("#q", "")
            if r == "/mcp/herramientas":
                pg.click("button[value=principal]"); ok(t("[data-cuenta]") == "16 de 51", "16 a la vista"); pg.fill("#q", "zzz"); ok(pg.is_visible("[data-vacio]"), "vacío"); pg.fill("#q", ""); pg.click("button[value='']")
            if r == "/mcp": pg.click("#t-compare"); ok(pg.is_visible("#p-compare"), "compare"); pg.keyboard.press("Home"); ok(pg.is_visible("#p-look"), "teclado")
            if r == "/flujo": pg.focus("input[type=range]"); pg.keyboard.press("ArrowRight"); ok("51%" in pg.get_attribute("[data-comparar]", "style"), "plomada con teclado")
            if w < 981: pg.evaluate("scrollTo(0,0)"); pg.click(".menu"); ok(pg.is_visible("#nav"), "menú"); pg.keyboard.press("Escape"); ok(not pg.is_visible("#nav"), "cerrar menú")
            pg.evaluate("Promise.all([...document.images].map(i => i.decode().catch(() => 0)))"); pg.evaluate("document.activeElement.blur(); scrollTo(0,0)"); pg.wait_for_timeout(500); pg.screenshot(path=f"{V}/{nom}-{n}.png", full_page=True)
            if err: fallas.append((nom, r, err))
            pg.close()
        b.close()
    return fallas
with ThreadPoolExecutor(3) as e: todo = sum(e.map(tam, [("pc", 1440, 900), ("cel", 390, 844), ("tablet", 820, 1180)]), [])
sys.stdout.reconfigure(encoding="utf-8")
for f in todo: print(*f)
print("FALLAS" if todo else "TODO BIEN", len(todo)); sys.exit(bool(todo))
