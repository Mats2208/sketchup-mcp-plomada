// Los scripts reales de modelo/ruby y las respuestas que dio Plomada al correrlos.
import r1 from '../../modelo/ruby/01_ejes.rb?raw';
import r2 from '../../modelo/ruby/02_muros.rb?raw';
import r3 from '../../modelo/ruby/03_planta_alta.rb?raw';
import r4 from '../../modelo/ruby/04_detalle.rb?raw';
import r0 from '../../modelo/ruby/00_datos.rb?raw';
import error from '../../modelo/ruby/error_ejemplo.rb?raw';
import s1 from '../../modelo/salidas/01_ejes.json';
import s2 from '../../modelo/salidas/02_muros.json';
import s3 from '../../modelo/salidas/03_planta_alta.json';
import s4 from '../../modelo/salidas/04_detalle.json';
import s5 from '../../modelo/salidas/05_sitio.json';
import medida from '../../modelo/salidas/medida.json';
import puntos from '../../modelo/renders/puntos.json';

const n = (t: string) => t.replace(/\r/g, '');
export function trozo(t: string, desde: string, hasta?: string) {
  const s = n(t); const a = s.indexOf(desde); const b = hasta ? s.indexOf(hasta, a) : s.length;
  if (a < 0 || b < 0) throw new Error(`No encuentro el trozo: ${desde}`);
  return s.slice(a, b).trimEnd();
}
export const scripts = { r0: n(r0), r1: n(r1), r2: n(r2), r3: n(r3), r4: n(r4), error: n(error) };
export const salidas = [s1, s2, s3, s4, s5];
export const totalMs = Math.round(salidas.reduce((a, s) => a + s.ran_ms, 0));
export const cruces = medida.measures[0].crosses!;
export const arcoLibre = medida.measures[1].x!.clear;
export { puntos };
