// Filtra las filas [data-fila] por texto y por los grupos de botones [data-filtro].
const plano = (s: string) => s.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
const raiz = document.querySelector<HTMLElement>('[data-catalogo]')!;
const q = raiz.querySelector<HTMLInputElement>('input[type=search]')!;
const filas = [...raiz.querySelectorAll<HTMLElement>('[data-fila]')];
const cuenta = raiz.querySelector<HTMLElement>('[data-cuenta]')!;
const vacio = raiz.querySelector<HTMLElement>('[data-vacio]')!;
const activo: Record<string, string> = {};
const textos = new Map(filas.map((f) => [f, plano(f.dataset.fila!)]));
function aplicar() {
  const t = plano(q.value.trim()); let n = 0;
  for (const f of filas) {
    const si = textos.get(f)!.includes(t) && Object.entries(activo).every(([k, v]) => !v || f.dataset[k]!.split('|').includes(v));
    f.hidden = !si; if (si) n++;
  }
  cuenta.textContent = `${n} de ${filas.length}`; vacio.hidden = n > 0;
}
q.addEventListener('input', aplicar);
raiz.querySelectorAll<HTMLElement>('[data-filtro]').forEach((g) => g.addEventListener('click', (e) => {
  const b = (e.target as Element).closest('button'); if (!b) return;
  g.querySelectorAll('button').forEach((o) => o.setAttribute('aria-pressed', String(o === b)));
  activo[g.dataset.filtro!] = b.value; aplicar();
}));
