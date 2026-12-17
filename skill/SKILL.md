---
name: plomada
description: >-
  Use when modelling or reviewing architecture in SketchUp through the Plomada MCP (execute_ruby, look, measure,
  inspect, compare, cad_overview, cad_image...): turning a CAD drawing (DXF/DWG), a plan image or a plain request into
  a 3D building; adding to or correcting any .skp; understanding a drawing before modelling it; producing drawings,
  images or a GLB for Blender from a model; or going from a request to an AutoCAD or Revit plan. Explains how to work
  (understand, reason, create freely in Ruby, look and measure, correct), with Ruby that runs, what to ask each tool,
  and the traps.
---

# Plomada: model by reasoning, in Ruby, with feedback

Plomada is an MCP server plus a SketchUp extension. It gives you three things: eyes on a CAD drawing, your own Ruby
running inside SketchUp, and eyes and a ruler on what you made. The building is your work: no tool here designs it.

```
understand  ->  reason  ->  create  ->  look and measure  ->  correct
cad_* tools     you         execute_ruby  look, measure,       the script, where the error starts
                                          inspect, compare
```

## How to work

1. **`status`.** SketchUp is there, with which file, and what is it doing. Work on a copy of somebody's model.
2. **Understand before drawing.** From a CAD file: `cad_overview`, then `cad_image` of the zone, then `cad_query` and
   `cad_measure` for what matters. From a request: write the programme, the levels and the main dimensions first.
   Say what each thing is (this pair of lines is a wall of 200, that arc is a bay window, those lines are the edge of
   the slab above) and what you are assuming.
3. **A drawing is evidence, not an order.** It can be wrong, old, or silent about heights. Where it is unclear, decide
   with a reason and say so. Building a wall only because there are two lines is how bad models are made.
4. **Create in Ruby, in parts.** One script per part (walls of a floor, slabs, joinery, roof, site), in files you keep.
   Data on top (levels, axes, openings), geometry below. Each script erases its own groups by name and redoes them.
5. **Look and measure after each part.** A sheet from `look`, three or four numbers from `measure`. Then correct the
   script, not the symptom.
6. **Go past the massing.** What makes a model read as a building is drawn by hand: depth of the openings, frames,
   sills, the edge of the slab, a cornice or a drip, the way the roof ends, the ground, what surrounds it. Agree with
   the user how far to go.
7. **Deliver.** `save_model`, then `export_drawings` or `export_model`.

The feedback informs and does not decide. `compare` listing a difference may be your design; `inspect` listing an open
piece may be a lawn. Know why each one is there.

## Writing the Ruby

`execute_ruby(code=... | path=..., args={...}, label=..., capture="changes")`. The whole SketchUp API is there.

- The API works in **inches**: `2800.mm`, `3.m`. Values come back with `length.to_mm`. Answers from Plomada are in mm.
- A run is **one undo step**, and answers with `changes`: what was created, replaced, moved or deleted, with boxes in
  mm, and warnings (open solids, loose geometry, duplicates, hidden tags). Read it: it often says the mistake.
- An error gives the file, the line and the excerpt, and the model goes back to how it was.
- Modules and constants stay for later runs; local variables and methods do not. Put your helpers in a module, in a
  file, and `load` it at the top.
- `undo` says what the run left in the undo list: `steps: 1`, or `0` when it changed nothing. A run that only recolours
  a material or writes attributes leaves a step too, though `changes` has no row for it.
- `changes` does not watch shadows, style or camera, and `undo` does not revert them: check them with `look`.

A piece by hand. A group per piece, erased by name first, faces up before `pushpull`:

```ruby
m = Sketchup.active_model
m.entities.grep(Sketchup::Group).select { |g| g.name == 'Bench' }.each(&:erase!)
bench = m.entities.add_group
bench.name = 'Bench'
bench.layer = m.layers['Furniture'] || m.layers.add('Furniture')
wood = m.materials['Cumaru'] || m.materials.add('Cumaru')
wood.color = Sketchup::Color.new(122, 84, 58)

slat = lambda do |x0, y0, z0, x1, y1, z1|
  g = bench.entities.add_group
  f = g.entities.add_face([[x0, y0], [x1, y0], [x1, y1], [x0, y1]].map { |x, y| [x.mm, y.mm, z0.mm] })
  f.reverse! if f.normal.z < 0
  f.pushpull((z1 - z0).mm)
  g.material = wood
end
6.times { |i| slat.call(0, i * 75, 420, 1800, (i * 75) + 60, 450) }
[200, 1540].each { |x| slat.call(x, 0, 0, x + 60, 435, 420) }
{ slats: 6, height_mm: bench.bounds.depth.to_mm.round }
```

## The kit, when it saves you time

`Plomada::Kit` is a small set of functions for what is tedious to get right: joined walls with openings, slabs with
holes, mouldings with mitres, hip roofs, stairs, railings, glazing. **In millimetres** (no `.mm`), each returns its
`Sketchup::Group`, which you go on editing. Use one, some or none.

```ruby
Plomada::Kit.help            # the list; help(:walls, :railing) explains those, each with an example
```

- `walls` takes ends as drawings have them: on the axis, on the face or inside the thickness of the other wall. It
  joins them, makes a corner where two ends overlap, and prints what it did; it names an end that stops just short.
- `joinery` leaves doors shut, or `open: 80` (degrees), or `leaf: 'sliding', open: 50` (per cent), for all or in one
  opening of `walls`.
- `railing` follows a stair (`K.railing(stairs, side: 'left')`) or any path with a height per point
  (`z: [0, 0, 500]`): ramps, curved stairs.

Pieces take `name:` (the old one of that name is erased), `tag:`, `material:` (a name, `'#RRGGBB'` or a material) and
`into:` (a group to draw inside). A path is `[[x, y], ...]`; `[x, y, bulge]` starts an arc, `bulge = tan(sweep / 4)`,
positive counter-clockwise. A small house, every part idempotent:

```ruby
K = Plomada::Kit
PLAN = [[0, 0], [9000, 0], [9000, 6500], [0, 6500]]   # axes of the outer walls
OUTER = [[-100, -100], [9100, -100], [9100, 6600], [-100, 6600]]

walls = K.walls(
  [{ id: 'outer', path: PLAN, closed: true, openings: [
     { id: 'D1', at: 1200, width: 1000, height: 2300 },
     { id: 'W1', at: 5600, width: 2400, height: 1500, sill: 800 },
     { id: 'W2', at: 11000, width: 1200, height: 2200, sill: 500, arch: 600 }] },
   { id: 'inner', path: [[4500, 0], [4500, 6500]], thickness: 120, openings: [{ at: 3800, width: 800, height: 2100 }] }],
  height: 2900, name: 'N00 walls', tag: 'Walls', material: K.material('Lime render', '#EDE7DB')
)
K.joinery(walls, name: 'N00 joinery', tag: 'Joinery')
K.slab(OUTER, thickness: 300, name: 'N00 slab', tag: 'Slabs')
K.sweep(OUTER, [[0, 0], [40, 0], [140, 90], [140, 150], [0, 150]], z: 2750, closed: true, name: 'Cornice', tag: 'Facade')
K.roof(OUTER, base: 2900, pitch: 24, overhang: 500, name: 'Roof', tag: 'Roof', material: '#8F4F3B')

# from here by hand: a projecting sill of stone under each window
K.group('Sills', tag: 'Facade', material: '#B9AFA0') do |g|
  K.openings(walls).select { |o| o[:kind] == 'window' }.each do |o|
    K.box([-80, -(o[:thickness] / 2) - 60, -70], [o[:width] + 80, 0, 0], into: g).transform!(o[:tr])
  end
end
```

A form the kit does not know is plain Ruby. Compute the points, then a mesh or faces:

```ruby
K = Plomada::Kit
SIZE = [8000.0, 5000.0]
CELLS = [24, 14]
height = ->(x, y) { 2600 + (700 * Math.sin(Math::PI * x / SIZE[0])) + (350 * Math.cos(2 * Math::PI * y / SIZE[1])) }

mesh = Geom::PolygonMesh.new
under, over = [0, 90].map do |lift|
  (0..CELLS[0]).map do |i|
    (0..CELLS[1]).map do |j|
      x, y = SIZE[0] * i / CELLS[0], SIZE[1] * j / CELLS[1]
      mesh.add_point(Geom::Point3d.new(x.mm, y.mm, (height.call(x, y) + lift).mm))
    end
  end
end
quad = ->(a, b, c, d) { mesh.add_polygon(a, b, c); mesh.add_polygon(a, c, d) }
CELLS[0].times do |i|
  CELLS[1].times do |j|
    quad.call(over[i][j], over[i + 1][j], over[i + 1][j + 1], over[i][j + 1])
    quad.call(under[i][j], under[i][j + 1], under[i + 1][j + 1], under[i + 1][j])
  end
end
rim = (0..CELLS[0]).map { |i| [i, 0] } + (1..CELLS[1]).map { |j| [CELLS[0], j] } +
      (0...CELLS[0]).map { |i| [i, CELLS[1]] }.reverse + (1...CELLS[1]).map { |j| [0, j] }.reverse
rim.each_with_index do |(i, j), n|
  k, l = rim[(n + 1) % rim.size]
  quad.call(under[i][j], under[k][l], over[k][l], over[i][j])
end

canopy = K.group('Canopy', tag: 'Roof', material: '#E8E2D6')
canopy.entities.add_faces_from_mesh(mesh, 12)          # 12: soft and smooth edges
[[1000, 1300], [7000, 1300], [1000, 3700], [7000, 3700]].each_with_index do |(x, y), i|
  top = height.call(x, y) + 40                          # the post goes into the shell
  K.slab(K.circle([x, y], 160), thickness: top, top: top, name: "Post #{i + 1}", tag: 'Roof')
end
canopy.manifold?
```

Reading a model somebody else made is Ruby too, for what `inspect` does not answer:

```ruby
Sketchup.active_model.entities.grep(Sketchup::Group).map do |g|
  b = g.bounds
  { name: g.name, tag: g.layer.name, from: b.min, to: b.max, solid: g.manifold? }
end
```

## What to ask each tool

| Question | Tool |
|---|---|
| What is in this drawing? Which floors, units, levels, layers? | `cad_overview(path)`, then `cad_overview(path, zone="Z4")` |
| Let me see it, or this corner | `cad_image(path, zone, box=[x0, y0, x1, y1])`; `marks` to point at your doubts |
| Exact coordinates of these walls, this arc, every door | `cad_query(path, zone, layers=[...], box=[...])`; see them with `cad_image(highlight=ids)` |
| Thickness, clear width, room areas, do the dimensions agree | `cad_measure(path, zone, cut=[[..],[..]], rooms=true, spacing=true, dimensions=true)` |
| What might be walls, stairs, voids? What is doubtful? | `cad_hypotheses(path, zone)`: guesses, with evidence |
| How does it look? | `look(views=["aerial", "front", "z@1500", {"eye": [x, y, 1600], "target": [...]}])` |
| With sun and shadows | `look(light="sun")`, `look(light={"from": "southeast", "height": 30})`, `look(light="model")` |
| Only this piece, or without the roof | `look(only="Stairs")`, `look(hide="tag:Roof")` |
| Is it the size I meant? Does one fit through? | `measure(items=[{"along": ...}, {"passage": ...}, {"at": ...}, {"between": [...]}])` |
| What is there, and what looks wrong? | `inspect()`; `inspect(what="N00 *", depth=2)` |
| Does it match the plan? | `compare(path=..., zone="Z5", layers=["*WALL*", "*COL*", "*GLAZ*"], elevation=...)`, or a plan JSON |
| The drawing set; the file for Blender | `export_drawings(dir)`; `export_model(path, "glb")` |
| A ready-made builder, scenes, the library, Revit | `toolbox()` |

Pieces are named the same way everywhere: `"N00 walls"`, `"Sills*"`, `"House/door*"` (inside House, at any depth),
`"tag:Roof"`, `"id:1234"`. Boxes too: `[x0, y0, x1, y1]` in a drawing, `[x0, y0, z0, x1, y1, z1]` in the model, in mm (the
two corners an answer shows are taken as well).

Useful habits:
- Coordinates of the cad_ tools are mm **local to the zone**. Plans marked `aligned` share their origin, so floors
  stack without moving them. Model in those coordinates and `compare` with the same `zone` lands by itself.
- `compare` puts first what changes the building (a wall or a window missing, extra, elsewhere) and then `details`: a
  frame or a leaf drawn another way, small ends, what the drawing has on a layer you did not name. Name the layers of
  walls, columns and windows; if a detail matters to you, it has its place too.
- `cad_query` gives blocks with `rotation_deg` and `mirrored`: mirror across its x axis first, then turn, then move.
  Hatches come as box and area; `detail=true` gives their outline.
- `inspect` counts apart, in a note, what hangs within 50 mm of its support (handles, casters). A piece without a name
  goes by its container, with an `id:` that `look(only=...)` takes.
- Heights are rarely in a plan. Take them from a section (`levels` of its zone) or state them.
- After each floor: `look` from above at `z@<floor + 1200>` beside `cad_image` of the same zone.
- Straight down through the house, `measure` `along` gives every slab and clear height in one line.
- Eye-level views (eye at 1600 over the floor) show what aerial ones hide: proportions, dark corridors, blocked doors.

## Light for presentation images

`look` lights every view by itself, so a floor seen at eye level is readable without touching the model. For images
to show:

- Outside: `look(light="sun", width=1600, height=1000)`. The sun comes over the left shoulder of each camera, 42
  degrees high. To choose, `{"from": "southwest", "height": 35}`; lower is longer shadows.
- A room with its ceiling on: shadows put all of it in the shade, flat. Keep `light="even"`, or let the sun in through
  its windows: `from` on their side, `height` 20 to 30 and `dark` 60 to 70.
- A room or a floor opened from above: hide the roof (`hide="tag:Roof"`) and use `light="sun"`.

Scenes, `export_scene_images` and the user's own window use the sun of the model. Set it once, in Ruby:

```ruby
s = Sketchup.active_model.shadow_info
s['Latitude'], s['Longitude'], s['TZOffset'] = 40.4, -3.7, 1      # the place, when it matters
s['ShadowTime'] = Time.utc(2026, 6, 21, 10, 0)                    # local time there, written as utc
s['UseSunForAllShading'] = true                                   # without it floors go nearly black at eye level
s['Light'], s['Dark'] = 70, 50                                    # the sun, and the shade: 60 or more for rooms
s['DisplayShadows'] = true
{ sun: s['SunDirection'].to_a.map { |v| v.to_f.round(2) } }       # the third must be over 0: it is day
```

`undo` does not take this back: keep the old values if the model is somebody else's.

## Traps

- **Ruby off.** `execute_ruby` runs only if the user ticks it in Extensions > Plomada > Settings. Ask for it, say what
  for, and wait. Do not look for another way in.
- **Loose geometry merges.** Pieces that touch in the same context fuse, and SketchUp may hang on big ones. A group
  per piece, always.
- **Dialogs freeze SketchUp** and nobody may be there to close them. `messagebox`, `inputbox`, file panels,
  `Model#save`, opening files and quitting are refused. Save with `save_model` (a path the first time).
- **Faces look down.** `add_face` on the ground gives a face whose normal points down: `reverse!` it before
  `pushpull`, or the box grows the wrong way.
- **A group's material** colours only faces without one of their own.
- **Units.** A box of 71120 mm means a `2800` without `.mm`. The kit is the opposite: plain millimetres.
- **Long runs.** The default limit is 60 s (`deadline_s`, up to 600). While a script or an export runs, SketchUp
  answers nothing; `status` says it is busy and for how long. Split what takes minutes.
- **Outcome unknown.** A call that timed out may have run: `status`, then `look`, before repeating it.
- **Trees, cars and furniture** weigh more than the building. Place components (`add_instance`), not copies.

## With the plan as data

For a plain floor, or when the plan must also exist as DXF or in Revit, there are parametric builders: a plan in JSON
goes to `build_plan`, and comes back with `get_plan`. They run through `toolbox` and are one option among others.

| Read | When |
|---|---|
| [reference/builders.md](reference/builders.md) | working with plans as data: routes, several storeys, a sheet with every floor, editing |
| [reference/plan-input.md](reference/plan-input.md) | writing plan JSON: every record, field, default and limit |
| [reference/routes.md](reference/routes.md) | drawings made as data (AutoCAD MCP Pro records, the `PLOMADA-*` layers) and back to CAD |
| [reference/tools.md](reference/tools.md) | the catalogue of the tools in the toolbox, with their arguments |
| [reference/revit.md](reference/revit.md) | taking a plan to Revit |
| [reference/troubleshooting.md](reference/troubleshooting.md) | a refusal, a timeout, the component library |
