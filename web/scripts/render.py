"""blender -b --factory-startup -P scripts/render.py -- etapas|despiece|calle|kit [--prueba]   (Cycles, GPU, fondo transparente)"""
import bpy, json, math, os, sys
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view
RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAL, REN = os.path.join(RAIZ, "modelo/salidas"), os.path.join(RAIZ, "modelo/renders")
args = sys.argv[sys.argv.index("--") + 1:]; PRUEBA = "--prueba" in args
lin = lambda h: tuple((c/12.92 if c <= .04045 else ((c+.055)/1.055)**2.4) for c in (int(h[i:i+2], 16)/255 for i in (1, 3, 5))) + (1,)

def base():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    s = bpy.context.scene; s.render.engine = "CYCLES"; p = bpy.context.preferences.addons["cycles"].preferences
    p.compute_device_type = "OPTIX"; p.get_devices()
    for d in p.devices: d.use = d.type == "OPTIX"
    c = s.cycles; c.device = "GPU"; c.samples = 48 if PRUEBA else 200; c.adaptive_threshold = .015; c.use_denoising = True
    c.denoiser = "OPENIMAGEDENOISE"; c.max_bounces = 8; c.transparent_max_bounces = 24
    s.render.film_transparent = True; s.view_settings.view_transform = "Khronos PBR Neutral"
    s.view_settings.exposure = -.12; s.render.image_settings.file_format = "PNG"; s.render.image_settings.color_mode = "RGBA"
    w = bpy.data.worlds.new("W"); s.world = w; w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = lin("#E9F0F7"); w.node_tree.nodes["Background"].inputs[1].default_value = .62
    sol = bpy.data.lights.new("Sol", "SUN"); sol.energy = 3.9; sol.angle = math.radians(1.6); sol.color = (1, .93, .84)
    o = bpy.data.objects.new("Sol", sol); s.collection.objects.link(o); o.rotation_euler = (math.radians(45), 0, math.radians(-52))
    return s

def mat(nombre, color, rug=.85, tipo=None):
    m = bpy.data.materials.new("R_" + nombre); m.use_nodes = True; n, l = m.node_tree.nodes, m.node_tree.links
    b = n["Principled BSDF"]; b.inputs["Base Color"].default_value = lin(color); b.inputs["Roughness"].default_value = rug
    if tipo == "vidrio":
        b.inputs["Alpha"].default_value = .32; b.inputs["Roughness"].default_value = .04; return m
    bis = n.new("ShaderNodeBevel"); bis.inputs["Radius"].default_value = .012; bis.samples = 6
    geo = n.new("ShaderNodeNewGeometry"); bump = n.new("ShaderNodeBump"); l.new(bis.outputs[0], bump.inputs["Normal"]); l.new(bump.outputs[0], b.inputs["Normal"])
    ruido = n.new("ShaderNodeTexNoise"); mapa = n.new("ShaderNodeMapping"); l.new(geo.outputs["Position"], mapa.inputs[0]); l.new(mapa.outputs[0], ruido.inputs[0])
    esc, dist = {"madera": ((1.2, 14, 14), .004), "teja": ((9, 9, 9), .004)}.get(tipo, ((22, 22, 22), .0025))
    mapa.inputs["Scale"].default_value = esc; ruido.inputs["Detail"].default_value = 8; bump.inputs["Distance"].default_value = dist; bump.inputs["Strength"].default_value = .5
    l.new(ruido.outputs[0], bump.inputs["Height"])
    if tipo in ("madera", "teja", "revoque"):
        mz = n.new("ShaderNodeMix"); mz.data_type = "RGBA"; c = lin(color); k = {"madera": .62, "teja": .72, "revoque": .93}[tipo]
        mz.inputs[6].default_value = tuple(v*k for v in c[:3]) + (1,); mz.inputs[7].default_value = tuple(min(1, v*1.08) for v in c[:3]) + (1,)
        l.new(ruido.outputs[0], mz.inputs[0]); l.new(mz.outputs[2], b.inputs["Base Color"])
    if tipo == "teja":  # hiladas de teja cada 85 mm de altura
        sep = n.new("ShaderNodeSeparateXYZ"); l.new(geo.outputs["Position"], sep.inputs[0])
        f = n.new("ShaderNodeMath"); f.operation = "DIVIDE"; f.inputs[1].default_value = .085; l.new(sep.outputs[2], f.inputs[0])
        g = n.new("ShaderNodeMath"); g.operation = "FRACT"; l.new(f.outputs[0], g.inputs[0])
        b2 = n.new("ShaderNodeBump"); b2.inputs["Distance"].default_value = .035; b2.invert = True; l.new(g.outputs[0], b2.inputs["Height"]); l.new(bump.outputs[0], b2.inputs["Normal"]); l.new(b2.outputs[0], b.inputs["Normal"])
    return m

def paleta():
    return {"Revoque": mat("Revoque", "#EFEAE0", .9, "revoque"), "#EFEAE0": mat("Rev2", "#EFEAE0", .9, "revoque"), "Piedra": mat("Piedra", "#C9C4BA", .8, "revoque"),
            "#CFC9BE": mat("Pie2", "#C9C4BA", .8, "revoque"), "Teja": mat("Teja", "#B8502A", .8, "teja"), "#B8502A": mat("Teja2", "#B8502A", .8, "teja"),
            "Roble": mat("Roble", "#BE9666", .55, "madera"), "#B98E5C": mat("Roble2", "#BE9666", .55, "madera"), "MAT_madera": mat("Hoja", "#A87B4C", .5, "madera"),
            "MAT_aluminio": mat("Alu", "#2F3336", .4), "Eje": mat("Eje", "#1F4A6D", .5), "MAT_vidrio": mat("Vidrio", "#9FBCC4", .04, "vidrio"), "#A9AF9A": mat("Hoja2", "#A4AD92", .85, "revoque")}

def importar(ruta, pal):
    antes = set(bpy.data.objects); bpy.ops.import_scene.gltf(filepath=ruta); nuevos = [o for o in bpy.data.objects if o not in antes]
    for o in nuevos:
        if o.type != "MESH": continue
        for s in o.material_slots:
            k = (s.material.name if s.material else "").split(".")[0]
            hit = next((pal[p] for p in sorted(pal, key=len, reverse=True) if k == p or k.strip("#").upper() == p.strip("#").upper()), None)
            if hit: s.material = hit
            else: print("SIN MATERIAL", k, o.name)
        if not o.material_slots: print("sin slot", o.name)
    return nuevos

def piso(z, tam=80):
    bpy.ops.mesh.primitive_plane_add(size=tam, location=(0, 0, z)); o = bpy.context.object; o.is_shadow_catcher = True; return o

def camara(s, ojo, obj, lente=70, orto=None, res=(2000, 1600)):
    c = bpy.data.cameras.new("C"); o = bpy.data.objects.new("C", c); s.collection.objects.link(o); s.camera = o; o.location = ojo
    o.rotation_euler = (Vector(obj) - Vector(ojo)).to_track_quat("-Z", "Y").to_euler(); c.lens = lente; c.clip_end = 500
    if orto: c.type = "ORTHO"; c.ortho_scale = orto
    s.render.resolution_x, s.render.resolution_y = res; s.render.resolution_percentage = 40 if PRUEBA else 100; return o

def tirar(s, nombre):
    s.render.filepath = os.path.join(REN, ("prueba_" if PRUEBA else "") + nombre + ".png"); bpy.ops.render.render(write_still=True); print("LISTO", nombre, flush=True)

ETAPA = {"Ejes": 1, "Zócalo": 1, "Escalón": 1, "Tablero": 1, "N00 Muros": 2, "N01 Losa": 2, "N01 Muros": 3, "Cubierta": 3, "Escalera": 3, "Descanso": 3}
def pieza(o):
    """Nombre del grupo de primer nivel al que pertenece un objeto."""
    n = o
    while n:
        k = n.name.split(".")[0]
        if k in ETAPA or k.startswith(("Árbol", "Cornisa", "Baranda", "Pérgola", "Galería", "N00 Carp", "N01 Carp")): top = k
        n = n.parent
    return locals().get("top")

def casa(s):
    objs = [o for o in importar(os.path.join(SAL, "casa.glb"), paleta()) if o.type == "MESH"]
    por = {}
    for o in objs: por.setdefault(pieza(o), []).append(o)
    for o in por.get("Tablero", []): bpy.data.objects.remove(o)
    por.pop("Tablero", None)
    print("PIEZAS", {k: len(v) for k, v in por.items()}); return por

if "etapas" in args:
    s = base(); por = casa(s); piso(-.3); cam = camara(s, (25.5, -24.5, 15.2), (5.55, 2.75, 2.35), 67, res=(2000, 1600)); bpy.context.view_layer.update()
    P = lambda x, y, z: (lambda v: [round(v.x*100, 2), round((1-v.y)*100, 2)])(world_to_camera_view(s, cam, Vector((x, y, z))))
    pts = {"n0": P(0, 0, 0), "n1": P(0, 0, 3.2), "n2": P(0, 3.2, 5.9), "n3": P(2.4, 5.6, 7.14), "curva_a": P(7, 0, 0), "curva_b": P(10, 3, 0), "centro": P(7, 3, 0), "esq": P(0, 8, 0), "ne": P(10, 8, 0), "arco_a": P(2.9, 0, 0), "arco_b": P(4.2, 0, 0), "arco_t": P(3.55, 0, 2.5)}
    json.dump(pts, open(os.path.join(REN, "puntos.json"), "w"), indent=1)
    for n in (1, 2, 3, 4):
        for k, v in por.items():
            e = ETAPA.get(k, 4)
            for o in v: o.hide_render = e > n or (k == "Ejes" and n > 1) or bool(k and k.startswith("Árbol"))
        tirar(s, f"etapa_{n}")
if "despiece" in args:
    s = base(); por = casa(s); piso(-.3)
    for k, v in por.items():
        e = ETAPA.get(k, 4); dz = {1: 0, 2: 3.4, 3: 8.2, 4: 0}[e]
        if k in ("Cornisa", "Baranda terraza", "Baranda descanso", "Pérgola"): dz = 6.2
        if k and k.startswith("N00 Carp") or k == "Galería": dz = 3.4
        if k in ("N01 Muros", "N01 Carpintería"): dz = 9.4
        if k in ("Cubierta",): dz = 12.6
        if k == "Cornisa alta": dz = 11.0
        if k in ("Escalera", "Descanso", "Baranda escalera"): dz = 0
        for o in v:
            o.hide_render = k in ("Ejes",) or bool(k and k.startswith("Árbol")); m = o.matrix_world.copy(); m.translation.z += dz; o.matrix_world = m
    camara(s, (45, -42, 38), (5.4, 3.0, 9.0), orto=27.5, res=(1500, 2000)); tirar(s, "despiece")
if "calle" in args:
    s = base(); por = casa(s); piso(-.3)
    for o in por["Ejes"]: o.hide_render = True
    camara(s, (17.5, -15.5, 2.0), (5.7, 2.2, 2.75), 35, res=(2400, 1350)); tirar(s, "calle")
if "kit" in args:
    ids = [a[3:] for a in args if a.startswith("id:")] or [f[:-4] for f in sorted(os.listdir(os.path.join(SAL, "kit")))]
    for i in ids:
        s = base(); objs = [o for o in importar(os.path.join(SAL, "kit", i + ".glb"), paleta()) if o.type == "MESH"]; bpy.context.view_layer.update()
        pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]; mn = Vector(map(min, zip(*pts))); mx = Vector(map(max, zip(*pts))); ce = (mn+mx)/2
        piso(mn.z); d = Vector((.62, -.74, .5)).normalized()
        if i in ("railing",): d = Vector((.35, -.9, .42)).normalized()
        cam = camara(s, ce + d*60, ce, orto=5, res=(900, 900)); bpy.context.view_layer.update()
        inv = cam.matrix_world.inverted(); q = [inv @ p for p in pts]; r = max(max(p.x for p in q)-min(p.x for p in q), max(p.y for p in q)-min(p.y for p in q))
        cam.data.ortho_scale = r*1.42; tirar(s, "kit_" + i)

if "cad" in args:  # vista cenital ortográfica con el mismo recuadro en mm que el dibujo del CAD
    s = base(); importar(os.path.join(SAL, "cad.glb"), paleta())
    pal = {"MAT_revoque_blanco": mat("A", "#EFEAE0", .9, "revoque"), "MAT_piso_porcelanato": mat("B", "#C9C4BA", .8, "revoque"), "MAT_hormigon": mat("D", "#B9A184", .7, "madera")}
    for m in {sl.material for o in bpy.data.objects if o.type == "MESH" for sl in o.material_slots if sl.material}:
        print("MATCAD", m.name)
        for k, v in pal.items():
            if m.name.startswith(k): m.user_remap(v)
    import bmesh  # corte a 1,50 m con tapa, para que se vean los huecos como en una planta
    bpy.context.view_layer.update(); 
    for m in pal.values():
        n, l = m.node_tree.nodes, m.node_tree.links; sal = next(x for x in n if x.type == "OUTPUT_MATERIAL")
        em = n.new("ShaderNodeEmission"); em.inputs[0].default_value = lin("#33383D"); mx = n.new("ShaderNodeMixShader"); g = n.new("ShaderNodeNewGeometry")
        l.new(g.outputs["Backfacing"], mx.inputs[0]); l.new(n["Principled BSDF"].outputs[0], mx.inputs[1]); l.new(em.outputs[0], mx.inputs[2]); l.new(mx.outputs[0], sal.inputs[0])
    for o in [o for o in bpy.data.objects if o.type == "MESH"]:
        o.data = o.data.copy(); bm = bmesh.new(); bm.from_mesh(o.data); bm.transform(o.matrix_world); bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
        bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, 1.5), plane_no=(0, 0, 1), clear_outer=True)
        # Sin tapa: mirando derecho hacia abajo, dentro del muro se ve el revés de su base, y ese revés es oscuro
        bm.to_mesh(o.data); bm.free(); o.parent = None; o.matrix_world.identity()
    s.world.node_tree.nodes["Background"].inputs[1].default_value = 1.0; bpy.data.lights["Sol"].energy = 2.8
    piso(-.15); x0, y0, x1, y1 = -2.058, -2.058, 14.058, 11.0591
    cam = camara(s, ((x0+x1)/2, (y0+y1)/2, 60), ((x0+x1)/2, (y0+y1)/2, 0), orto=x1-x0, res=(1800, round(1800*(y1-y0)/(x1-x0)))); cam.rotation_euler = (0, 0, 0)
    tirar(s, "cad")
