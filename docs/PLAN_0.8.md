# Plomada 0.8: Ruby libre y feedback

**Idea.** Entender -> razonar -> crear libre en Ruby -> ver y medir -> corregir. El agente decide y escribe la
geometría. Plomada le facilita entender el dibujo, correr su código sin trabas y saber qué pasó de verdad.

## Principios
1. `execute_ruby` es la herramienta principal. Las constructoras (muros, techos...) son ayuda opcional.
2. El feedback informa, nunca bloquea: una diferencia con el CAD puede ser una decisión de diseño.
3. Nada exige un plan ni geometría hecha por Plomada: todo funciona sobre cualquier modelo.
4. El CAD se lee como evidencia con dudas, no como una orden. Lo inferido es una hipótesis.
5. Solo se impide lo que cuelga o cierra SketchUp, o lo que daña un archivo. El permiso de Ruby lo da el usuario.
6. Milímetros hacia afuera, respuestas cortas y con unidades; el detalle largo va a un archivo.
7. Nunca informar un éxito que no se comprobó.

## Etapas
- **1. Ruby.** `execute_ruby(code | path, args, deadline_s, label, capture)`. Errores con clase, mensaje, archivo,
  línea, extracto y backtrace; salida parcial conservada; valor de retorno como JSON cuando se puede. Filtro reducido
  a lo peligroso, sin falsos positivos por palabras en textos o comentarios. Un paso de deshacer por corrida, también
  si el código abre sus propias operaciones. Devuelve `changes`: creado, modificado y borrado (nombre, tag, caja en
  mm, caras), sólidos rotos, geometría suelta, grupos vacíos. Sin vigilar cada línea si eso frena el código.
- **2. Ver, medir, comparar, sacar.** Varias cámaras con nombre en una llamada, cortes, piezas aisladas, hoja de
  contacto; distancias, alturas, rayos y pasos libres; inventario; comparación con el CAD o un plan (números e imagen
  superpuesta). `export_drawings` y export GLB para cualquier modelo.
- **3. Entender el CAD.** Resumen del archivo, imagen por zona, consultas por capa, texto, bloque o zona, medidas,
  niveles, e hipótesis de muros y vanos con evidencia y dudas. Sin SketchUp.
- **4. Superficie.** Pocas herramientas a la vista (12 a 15); las constructoras, en un perfil opcional y como kit
  llamable desde Ruby. Instrucciones, skill, README y CHANGELOG.
- **5. Prueba real.** Modelo hecho a mano desde cero, CAD difícil y un pedido con formas libres.

## Reparto de archivos
- Agente Ruby: `extension/**`, `src/plomada_bridge/server.py`, `errors.py`, `connection.py` y sus pruebas.
- Agente CAD: archivos nuevos `src/plomada_bridge/cadread*.py` y `tests/test_cadread*.py`. No toca `server.py`.
- Solo el supervisor hace commits.
