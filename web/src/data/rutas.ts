// El sitio vive en una subcarpeta de GitHub Pages: toda ruta interna pasa por r().
export const r = (ruta: string) => import.meta.env.BASE_URL.replace(/\/$/, '') + ruta;
export const REPO = 'https://github.com/Mats2208/sketchup-mcp-plomada';
export const NAV = [
  { href: r('/ruby/'), texto: 'Ruby' },
  { href: r('/ruby/kit/'), texto: 'Kit' },
  { href: r('/mcp/'), texto: 'MCP' },
  { href: r('/mcp/herramientas/'), texto: 'Herramientas' },
  { href: r('/flujo/'), texto: 'Del CAD al 3D' },
  { href: r('/docs/instalacion/'), texto: 'Instalación' },
];
