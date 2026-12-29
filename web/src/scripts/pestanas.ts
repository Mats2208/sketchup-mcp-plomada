// Pestañas accesibles: clic, flechas, Inicio y Fin.
document.querySelectorAll<HTMLElement>('[role=tablist]').forEach((lista) => {
  const tabs = [...lista.querySelectorAll<HTMLButtonElement>('[role=tab]')];
  const elegir = (t: HTMLButtonElement, foco = false) => {
    tabs.forEach((o) => {
      const si = o === t;
      o.setAttribute('aria-selected', String(si)); o.tabIndex = si ? 0 : -1;
      document.getElementById(o.getAttribute('aria-controls')!)!.hidden = !si;
    });
    if (foco) t.focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener('click', () => elegir(t));
    t.addEventListener('keydown', (e) => {
      const a = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
      if (a !== undefined) { e.preventDefault(); elegir(tabs[a], true); }
    });
  });
});
