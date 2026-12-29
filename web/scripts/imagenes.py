"""Prepara los renders para la web: funde los bordes (la sombra no se corta) y encuadra el dibujo del CAD igual que el render."""
import glob, os
import numpy as np
from PIL import Image
R = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "modelo"); W = os.path.join(R, "renders/web"); os.makedirs(W, exist_ok=True)
for f in glob.glob(os.path.join(R, "renders/*.png")):
    n = os.path.basename(f)
    if n.startswith("prueba_"): continue
    im = Image.open(f).convert("RGBA")
    if n == "cad.png":
        fondo = Image.new("RGBA", im.size, "#FFFFFF"); fondo.alpha_composite(im); fondo.convert("RGB").save(os.path.join(W, n)); continue
    a = np.asarray(im).astype(np.float32); h, w = a.shape[:2]; m = int(.09 * min(h, w))
    s = lambda k: np.clip(np.minimum(np.arange(k), np.arange(k)[::-1]) / m, 0, 1)
    r = lambda t: t * t * (3 - 2 * t)
    a[..., 3] *= np.outer(r(s(h)), r(s(w))); Image.fromarray(a.round().astype(np.uint8), "RGBA").save(os.path.join(W, n), compress_level=4)
c = Image.open(os.path.join(R, "salidas/cad_min.png")).convert("RGB"); g = np.asarray(c.convert("L")).astype(int)
# marco del dibujo: primera y última fila/columna con una línea casi continua
col = np.where((g < 235).mean(0) > .8)[0]; fil = np.where((g < 235).mean(1) > .8)[0]
print("marco", col.min(), col.max(), fil.min(), fil.max())
c.crop((col.min(), fil.min(), col.max() + 1, fil.max() + 1)).save(os.path.join(W, "cad_dibujo.png"))
