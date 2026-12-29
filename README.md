<div align="center">

# Plomada · SketchUp MCP

**An agent reads a drawing or a brief, reasons about the building, models it in SketchUp with its own Ruby, and Plomada tells it what really happened.**

[![Version](https://img.shields.io/badge/version-0.8.0-blue?style=flat-square)](CHANGELOG.md)
[![Website](https://img.shields.io/badge/website-plomada-B8502A?style=flat-square)](https://mats2208.github.io/sketchup-mcp-plomada/)
[![CI](https://img.shields.io/github/actions/workflow/status/Mats2208/sketchup-mcp-plomada/ci.yml?branch=main&style=flat-square&label=ci)](https://github.com/Mats2208/sketchup-mcp-plomada/actions/workflows/ci.yml)
[![SketchUp](https://img.shields.io/badge/SketchUp-2025%20%7C%202026-005F9E?style=flat-square)](https://www.sketchup.com)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-555?style=flat-square)](#install)
[![Python](https://img.shields.io/badge/python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org)
[![Protocol](https://img.shields.io/badge/protocol-MCP-00B4D8?style=flat-square)](https://modelcontextprotocol.io)
[![Skill](https://img.shields.io/badge/agent%20skill-included-8A2BE2?style=flat-square)](skill/SKILL.md)
[![License](https://img.shields.io/github/license/Mats2208/sketchup-mcp-plomada?style=flat-square&color=green)](LICENSE)

<sub>[What it is](#what-it-is) · [How you work](#how-you-work-with-it) · [The 16 tools](#the-16-tools-in-the-list) · [execute_ruby](#execute_ruby) · [Kit](#plomadakit) · [Feedback](#look-measure-inspect-compare) · [CAD](#reading-a-cad-drawing) · [Toolbox](#the-toolbox) · [Install](#install) · [Limits](#known-limits) · [Development](#development)</sub>

<a href="https://mats2208.github.io/sketchup-mcp-plomada/"><img src="web/public/og.jpg" alt="The Plomada website: a two-storey house built in SketchUp by its Ruby scripts" width="100%"></a>

</div>

---

## What it is

Plomada is an MCP server (Python, stdio) and a SketchUp extension (Ruby). It gives an agent three things:

- **Eyes on a CAD drawing.** `cad_overview`, `cad_image`, `cad_query`, `cad_measure` and `cad_hypotheses` read any DXF or
  DWG. SketchUp does not need to be open.
- **Its own Ruby, running inside SketchUp.** `execute_ruby` takes the whole SketchUp API, so the agent writes the
  geometry. Each run is one undo step and answers with what changed in the model. An error answers with the line and puts
  the model back.
- **Eyes and a ruler on what it made.** `look`, `measure`, `inspect` and `compare` work on any model, whoever drew it.
  `export_drawings` and `export_model` (GLB for Blender) take the result out.

The building is the agent's work: no tool here designs it. And the feedback informs, it never blocks: a difference with
the CAD may be a design decision, and an open solid may be a lawn.

```text
understand  ->  reason  ->  create        ->  look and measure      ->  correct
cad_* tools     you         execute_ruby      look, measure, inspect,   the script, where the
                                              compare                   error starts
```

The parametric builders of earlier versions (`build_plan`, `build_from_autocad`, the wall, slab and roof edits...) are
still here, as an option: see [the toolbox](#the-toolbox).

## How you work with it

1. **`status`.** SketchUp is there, with which file, whether it is busy, and whether the user allowed `execute_ruby`.
   Work on a copy of somebody else's model.
2. **Understand before drawing.** From a CAD file: `cad_overview`, then `cad_image` of the zone that matters, then
   `cad_query` and `cad_measure` for exact numbers. From a brief: write the programme, the levels and the main
   dimensions first. A drawing is evidence, not an order: it can be old, wrong, or silent about heights. Say what each
   thing is and what you are assuming.
3. **Create in Ruby, in parts.** One script per part (walls of a floor, slabs, joinery, roof, site), in files you keep.
   Data on top, geometry below; each script erases its own groups by name and redoes them.
4. **Look and measure after each part**, not only at the end: a sheet from `look`, a few numbers from `measure`, `inspect`
   for what looks wrong, `compare` against the CAD or a plan. Then correct the script, not the symptom.
5. **Deliver.** `save_model`, then `export_drawings` for the 2D set and `export_model` for a GLB.

A piece by hand: a group per piece, erased by name first, faces turned up before `pushpull`.

```ruby
m = Sketchup.active_model
m.entities.grep(Sketchup::Group).select { |g| g.name == 'Bench' }.each(&:erase!)
bench = m.entities.add_group
bench.name = 'Bench'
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
{ slats: 6, height_mm: bench.bounds.depth.to_mm.round }
```

The SketchUp API works in **inches** (`2800.mm`); what Plomada answers is in millimetres. The agent skill in
[skill/](skill/SKILL.md) has the rest of the method, longer examples and the traps.

## The 16 tools in the list

An agent reads the schema of every tool it is given before it thinks about the building, so the list is short.

| Tool | What it is for |
|---|---|
| `status` | Is SketchUp there, which file it has open, whether it is busy and with what, versions, `allow_ruby`. With several SketchUps open: the others, and `use=` picks one |
| `execute_ruby` | The way to model: your Ruby inside SketchUp, one undo step, an answer with what changed |
| `look` | Several named cameras in one call (sides, corners, eye level, cuts, scenes, isolated pieces), lit as you ask: a contact sheet and the file of each image |
| `measure` | Distances, clear space at a point (an opening's width, sill and head), the narrowest way through, what a line goes through, size, area, volume |
| `inspect` | What is in the model and what looks wrong in it, with a place for each observation |
| `compare` | The model cut in plan against a DXF, a DWG or a plan JSON: one image of both and the differences, numbered |
| `cad_overview` | Start here with any CAD file: units, the drawings of the sheet (zones), layers, blocks, levels |
| `cad_image` | A zone, or a box of it, as an image with a ruler in mm and a colour per layer |
| `cad_query` | The entities themselves, with exact geometry in mm (blocks with their rotation and mirror), by zone, box, layer, type, block or text |
| `cad_measure` | Distances, what a cut crosses, rooms and their areas, wall thicknesses, written dimensions against the linework |
| `cad_hypotheses` | Guesses, not facts: walls, openings, rooms, stairs, curves and voids the linework suggests, with evidence and doubts |
| `export_drawings` | The 2D drawings of any model as PNG at one scale: plans cut per level, elevations, sections, axonometrics |
| `export_model` | skp, fbx, obj or glb; the file is checked, and what the exporter left out is named |
| `save_model` | Saves with no dialog (purges unused items first); give a path the first time |
| `undo` | Undoes the last steps (1 to 10) |
| `toolbox` | Everything else: [see below](#the-toolbox) |

## `execute_ruby`

`execute_ruby(code | path, args, deadline_s, label, capture)`

- **`code`** is the Ruby to run; **`path`** is an absolute `.rb` file instead (`__FILE__`, `__dir__` and `require_relative`
  work, and errors point at that file).
- **`args`** are JSON values the code reads as `args['name']` or `args[:name]`.
- **`deadline_s`** is how long the code may run before it stops and the model goes back: 60 by default, 1 to 600.
- **`label`** names the undo step; **`capture`** (`changes`, `current` or `fit`) also returns an image taken after the
  run, framed on what the run touched, on the current camera, or on the whole house.

**One undo step per run**, also when the code starts and commits its own operations. A run that only looks leaves no
undo step. Modules and constants stay for later runs; local variables and methods do not, so put helpers in a module, in
a file, and `load` it at the top.

**The answer** carries:

| Field | What it holds |
|---|---|
| `result` | The value of the last expression, or of `return`, as JSON. Lengths and points come in mm. `result_type` says `inspect` when the value could not be JSON |
| `output` | What the code printed (`puts`, `warn`). The answer keeps its head and tail; the whole text is in a file in the temp folder |
| `changes` | What the run did to the model (below) |
| `files_written` | Files the code wrote, as far as Plomada can tell; undo does not delete them |
| `notes` | Things worth knowing: a refused call, an `abort_operation` that reverted the run, an undo step that could not be promised |
| `undo`, `ran_ms` | How many undo steps the run left (`steps`: 1, or 0 when it changed nothing) and how long the code ran |

**`changes`** compares the groups and components before and after: what was created, replaced (deleted and made again
under one name, as a script that rebuilds its groups does), modified (moved, renamed, retagged, repainted, hidden,
reshaped) and deleted, each with its name, tag, box in mm, faces and whether it is a closed solid; loose geometry drawn at the top level;
new scenes, tags and materials; and warnings: open solids, empty groups, new objects on a hidden tag, objects under 1 mm
or beyond 2 km (a unit mistake), copies exactly on top of each other (a script run twice without erasing its own). Read
it: it often says the mistake. It is built from snapshots, so it has limits: see [known limits](#known-limits).

**An error** answers with the class, the message, the file, the line, an excerpt (two lines before it and one after, the
failing one marked), the backtrace, what was printed before it, and whether the model went back to how it was. Files the
run had already written stay.

**What it refuses**, because it would hang or close SketchUp, when the code makes the call (a word in a comment or a string
never matters): dialogs (`UI.messagebox`, `UI.inputbox`, the file panels), `Sketchup.quit`, `Sketchup.open_file`,
`Sketchup.file_new`, `Model#save` and `Model#close` (use `save_model`), `Sketchup.undo` (use `undo`, or `raise` to revert
the run), and `system`, `exec`, `spawn`, `fork`, backticks and `exit!`. It is a guard against mistakes, not a sandbox:
[SECURITY.md](SECURITY.md).

**It is off until the user allows it** in SketchUp: Extensions > Plomada > Settings > Allow execute_ruby. Ask, say what for,
and wait; `status` shows `allow_ruby`.

## `Plomada::Kit`

A small set of Ruby functions for what is tedious to get right by hand. Nothing here is a frame to work in: each function
draws one piece and returns its `Sketchup::Group`, which you go on editing. Use one, some or none.

```ruby
Plomada::Kit.help            # the list
Plomada::Kit.help(:walls)    # one function, with an example that runs
```

| Function | Draws |
|---|---|
| `walls`, `openings`, `joinery` | Walls from their axes as one closed solid (corners mitred, openings cut with their jambs, arched heads; an end that stops at the face of another wall, or inside it, is taken to its axis and what moved is printed); the openings they made, in world mm, to draw your own joinery there; plain windows and doors in them, hinged or sliding, open to an angle |
| `slab`, `sweep`, `roof` | A flat plate of any outline with holes (also a deck, a plinth, a column); a profile run along a path with mitred corners (cornice, skirting, kerb); a hip, gable or flat roof |
| `stairs`, `railing`, `curtain_wall` | Straight, L or U concrete stairs with the footprint for the hole above; bars, glass or solid railings, level, climbing along a list of heights, or following the side of a stair; mullions, rails and glass |
| `box`, `circle`, `points`, `group`, `material`, `info` | Blocks, circles as paths, a path as plain points, an empty named group, a material by name or `'#RRGGBB'`, what the kit remembers of a piece |

The kit works in **millimetres** (no `.mm`). Pieces take `name:` (the old group of that name in the same parent is erased,
so a script can run again), `tag:`, `material:` and `into:` (a group to draw inside). A path is `[[x, y], ...]`; a vertex
`[x, y, bulge]` starts an arc, `bulge = tan(sweep / 4)`, positive counter-clockwise.

```ruby
K = Plomada::Kit
K.walls([{ path: [[0, 0], [8000, 0], [8000, 6000], [0, 6000]], closed: true,
           openings: [{ at: 1000, width: 900, height: 2100 }, { at: 5600, width: 1800, height: 1200, sill: 900 }] },
         { path: [[5000, 0], [5000, 6000]], thickness: 120, openings: [{ at: 2500, width: 800, height: 2100 }] }],
        name: 'Walls', material: '#F2F0EB')
```

## Look, measure, inspect, compare

They change nothing in the model (`look` does not even move its camera or touch its undo list) and they judge nothing:
they show, measure and point.

```text
look(views=["aerial", "front", "z@1500", {"eye": [x, y, 1600], "target": [x, y, z]}])
look(only="Stairs")            look(hide="tag:Roof")
measure(items=[{"along": [[x, y, 9000], [x, y, -500]]}, {"passage": [x, y, 0]}, {"at": [x, y, z]}])
inspect()                      inspect(what="N00 *", depth=2)
compare(path="plan_N00.json", elevation=0)
```

- **`look`** takes strings (`"front"`, `"aerial_se"`, `"z@1500"` for a plan cut at that world height, `"x@6600:west"` for a
  section, `"scene:Name"`, `"scenes"`) or objects with `eye`, `target`, `fov`, `cut`, `fit`, `only`, `hide` and `style`.
  Parallel views and cuts carry rulers in model mm, so a place in the image is a coordinate. What dwarfs the rest (a lawn,
  the neighbours) is left out of the frame and the notes say so; `fit` chooses.
- **`light`** says how the images are lit: `even` (the default) is soft daylight with no shadows, so floors and rooms read;
  `sun` is the same side with cast shadows; `model` is the model's own sun and shadows, as its window shows them; or an
  object of your own, `{from, height, time, shadows, light, dark}`, where `from` is a side (`north` to `northwest`) or
  degrees clockwise from +y, `height` is degrees over the horizon, and `time` (`"MM-DD HH:MM"`, in the place and with the
  north of the model) takes the place of both. The model's sun and shadows are put back afterwards; when the model has its
  shadows on and the images do not draw them, the answer says so.
- **`measure`** takes up to 40 items in one call, each one of `between`, `at`, `passage`, `along` or `size`. Straight down
  through a house, `along` gives every slab and clear height in one line. Hidden pieces do not count.
- **`inspect`** lists totals per tag, then observations with a place (pieces that do not close, empty groups, copies on top
  of each other, pieces running into each other, pieces in the air, tags switched off, things at the origin, loose
  geometry, far or tiny pieces), then the items. A group without a name is told by its container, its `id:` and its size,
  so it can be picked. They are observations, not errors: some are meant.
- **`compare`** cuts the model in plan and sets it against a drawing. With a plan it names the differences (an opening
  moved, its width, sill or head, a wall missing or extra); with an ordinary DXF it gives the places where the lines do
  not match. If the origins differ it moves the drawing onto the model and says by how much.

Pieces are named the same way everywhere: `"N00 walls"`, `"Sills*"`, `"House/door*"` (inside House, at any depth),
`"tag:Roof"`, `"id:1234"`.

## Reading a CAD drawing

The five `cad_` tools read the file and nothing else, so they work with SketchUp closed. A drawing of any origin is read:
a DWG goes through the ODA File Converter or LibreDWG, when either is installed.

- `cad_overview(path)` says what is in the file; a sheet that holds several drawings comes back as **zones** (`Z1`...),
  and `cad_overview(path, zone="Z2")` opens one. Coordinates are mm local to the zone; plans marked `aligned` share one
  origin, so floors stack without moving them.
- `cad_image(path, zone, box=[x0, y0, x1, y1])` shows it, with `marks` to point at your doubts and `highlight` to paint
  entities you found with `cad_query`.
- `cad_measure(path, zone, cut=..., rooms=true, spacing=true, dimensions=true)` answers thicknesses, clear widths, room
  areas, and whether the written dimensions agree with the linework.
- `cad_hypotheses` offers walls, openings, rooms, stairs and voids with their evidence and doubts. Contrast them with the
  image and the measures, and keep what convinces you: nothing has to be built as it says.

## Deliver: drawings and GLB

<table>
<tr>
<td width="40%"><img src="docs/img/dibujo_axonometria.jpg" alt="axonometria_seccionada: a house cut under its roof, furniture and site visible" width="100%"/></td>
<td width="60%"><img src="docs/img/dibujo_corte.jpg" alt="corte_AA through a living room, a deck and a sunk pool" width="100%"/></td>
</tr>
</table>

`export_drawings(dir)` writes the 2D set as PNG, each drawing in a textured `_render` and a black `_linea` style, every plan,
elevation and section at one scale (`px_per_m`, 110 by default, less when the model is too large for it; the answer says
which):

- **Plans** `planta_<level>`, cut at `cut_height` above each floor, and `planta_lote` (the whole plot) or `planta_techos`
  (the roofs).
- **Elevations** `elevacion_sur`, `_norte`, `_este`, `_oeste`.
- **Sections** `corte_AA` and `corte_BB` by default, through the middle, or your own `{name, axis, at, look}`.
- **Axonometrics** `axonometria`, `axonometria_seccionada` and one cut per level.

It works on any model. The levels are the ones you give (`levels`), else the storeys Plomada built, else the large floors
it finds in the model (`levels_from` in the answer says which); `fit` and `hide` choose what fills the frame. The answer
lists `images` as file names inside `dir`; nothing in the model changes.

`export_model(path, format)` writes skp, fbx, obj or glb. It checks that the file was written now and, for a GLB, that it
is whole and what it holds (meshes, nodes, materials, triangles); `left_out` names what the exporter skipped silently
(pieces on tags that are off, hidden ones); `only` and `hide` choose the pieces. GLB keeps groups, names and materials, in
metres, and is what Blender takes best; OBJ is one-sided and triangulated; SketchUp writes FBX as ASCII, which Blender
refuses; skp is a copy of the file and needs a model saved at least once. SketchUp answers nothing while it exports, and a
large model can take minutes: if the call times out, the file may still be complete, so look at it before repeating.

## The toolbox

`toolbox` holds 35 more tools, kept out of the list because an agent does not need their schemas to model freely in Ruby.
They are ready-made, and none is needed: `execute_ruby` can do the same.

```text
toolbox()                               the list, by group, each with what it does and whether it only reads
toolbox(name="build_plan")              what it takes
toolbox(name="build_plan", arguments={...})   runs it, with its own validation
```

| Group | Tools |
|---|---|
| Plans as data, and the builders that read them | `build_plan`, `build_from_autocad`, `plan_from_dxf`, `levels_from_dxf`, `preview_plan`, `write_plan_dxf`, `get_plan`, `stack_storeys`, `revit_batches` |
| Edits of what the builders made | `add_wall`, `add_opening`, `move_opening`, `set_wall_height`, `add_slab`, `set_slab`, `add_roof`, `add_terrain`, `set_material`, `reset_plomada` |
| Scenes and images | `create_scene`, `auto_scenes`, `axonometric_scenes`, `export_scene_images`, `capture_view` |
| The model, the session and files | `model_info`, `list_entities`, `list_tags`, `list_materials`, `job_status`, `job_cancel`, `sketchup_instances`, `use_sketchup`, `add_underlay`, `library_prepare`, `convert_version` |

The tools of the list are not run through it (`toolbox` answers "call it directly"). That is deliberate: a client that
allows `toolbox` does not allow `execute_ruby` with it, but it does allow every tool inside it: [SECURITY.md](SECURITY.md).

**`PLOMADA_TOOLS=all`**, set in the environment of the `plomada-mcp` process, lists all 51 tools (the 16 above and these 35)
instead of the short list.

### The plan route

A plan in JSON (`PlanInput`, millimetres, arcs as bulges) goes to `build_plan`, which builds walls with real openings,
storeys, curves, slabs, balconies, railings, roofs, stairs, furniture and the site as one undo step; `get_plan` reads it
back from the model, and the edits re-solve from that plan. It is a good fit for a plain floor, or when the plan must also
exist as DXF or in Revit. There are five ways to a plan:

| You have | Route |
|---|---|
| A drawing made as data: [AutoCAD MCP Pro](https://github.com/U-C4N/Autocad-MCP) `arch_*` records, or `PLOMADA` records | `build_from_autocad(dxf)` reads the walls, openings, rooms and stairs it stores |
| Any other CAD or AutoCAD MCP | `build_from_autocad(dxf or dwg)` reads lines, arcs, polylines, text and blocks on the [`PLOMADA-*` layer standard](docs/drawing-standard.md) |
| An ordinary drawing: an architect's DXF or DWG | `plan_from_dxf(path)` returns a **draft** plan and a report of everything it was unsure of ([docs/infer.md](docs/infer.md)); read the drawing with the `cad_` tools too, and correct the plan before `build_plan` |
| A brief | The agent writes the plan JSON; `preview_plan` shows it and `write_plan_dxf(open=true)` opens the same plan in AutoCAD as a drawing |
| An image or a PDF of a plan | The agent measures it into the plan JSON, then as a brief |

<p align="center"><img src="docs/img/plano_a_casa.gif" alt="An AutoCAD plan of a house with a garage, a pool and trees fades into the same house built by build_from_autocad: white walls, the entrance door, palms, potted plants, then the back garden with the pool" width="90%"/></p>

The builders make one closed manifold of walls per storey (mitred corners, T junctions, real openings with jambs, sill and
soffit, arched heads, curved walls), window and door components, stacked storeys with stairs and wells, flat, gable and hip
roofs, slabs with holes and edge bands, railings, planters, columns, curtain walls, pools, ramps, 3D room labels, a site
(paving, decks, fences, trees, cars) with `add_terrain` for the lawn, and furniture from a component library of your own
(`PLOMADA_LIBRARY`, a folder with `mapa_componentes.json`: [example](docs/mapa_componentes.example.json)). The library does
not ship with Plomada; a block with no model stays a massing box. What they make is named for the studio pipeline: groups
`N00_muros`, `N01_losa`, `N01_techo`...; tags `Muros`, `Carpinterias`, `Losas`, `Escaleras`, `Ambientes`, `Mobiliario`,
`Entorno`, `Barandas`, `Estructura`; materials `MAT_revoque_blanco`, `MAT_vidrio`, `MAT_madera`, `MAT_aluminio` and the rest.

`write_plan_dxf` goes the other way: a plan becomes a millimetre DXF or DWG, the architectural documentation on `A-*` layers
and the data on `PLOMADA-*` layers, which `build_from_autocad` reads back. The contracts are in
[docs/records-0.5.md](docs/records-0.5.md) and [docs/drawing-standard.md](docs/drawing-standard.md); the skill's
[builders](skill/reference/builders.md), [plan format](skill/reference/plan-input.md), [routes](skill/reference/routes.md)
and [tool catalogue](skill/reference/tools.md) cover them in full.

## Install

Plomada runs on **Windows and macOS**. You need SketchUp Pro and [uv](https://docs.astral.sh/uv/) 0.11.25 or newer, and the
[`claude`](https://docs.claude.com/en/docs/claude-code) CLI if you want the install script to register the server for
Claude Code. 0.8 was developed and run against SketchUp 2025 Pro on Windows (`scripts/live_*.py`). On macOS the install
steps, `build_plan`, `add_terrain`, `capture_view`, `auto_scenes` and `export_scene_images` were checked live in 0.7, on
SketchUp 2026 (26.2) with Apple silicon; nothing of 0.8 has been checked there. SketchUp 2024 is targeted through feature
detection but was not run here.

### Windows

```powershell
git clone https://github.com/Mats2208/sketchup-mcp-plomada
cd sketchup-mcp-plomada
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```

The script copies `plomada.rb` and `plomada\` into the SketchUp Plugins folder and runs `uv sync`. It sets
`mcpServers.sketchup` in the Claude Desktop config, after a timestamped backup and leaving every other entry untouched, and
registers `plomada-mcp` for Claude Code with `claude mcp add -s user sketchup`. It also offers, y/n, to move an old
third-party SketchUp MCP plugin (`sketchup_mcp_server.rb`) out of the Plugins folder. Restart SketchUp, reconnect the MCP,
and call `status`.

To install by hand instead, build the extension with `uv run python scripts/build_rbz.py` (`dist/plomada-<version>.rbz`) or
take the `.rbz` of a [release](https://github.com/Mats2208/sketchup-mcp-plomada/releases), add it through **Extensions >
Extension Manager > Install Extension**, then register `.venv\Scripts\plomada-mcp.exe` as a stdio server.

### macOS

```sh
git clone https://github.com/Mats2208/sketchup-mcp-plomada
cd sketchup-mcp-plomada
P="$HOME/Library/Application Support/SketchUp 2026/SketchUp/Plugins"
cp extension/plomada.rb "$P/" && rm -rf "$P/plomada" && cp -R extension/plomada "$P/"
uv sync
claude mcp add -s user sketchup -- "$PWD/.venv/bin/plomada-mcp"
```

Change `2026` to your SketchUp year, or install the `.rbz` from the Extension Manager instead of copying. Restart SketchUp,
reconnect the MCP, and call `status`. The token lives in `~/.local/share/Plomada`. `fbx_export` reports false on macOS, so
export GLB or OBJ.

### Then, in SketchUp

Tick **Extensions > Plomada > Settings > Allow execute_ruby** to let the agent run Ruby: it is off until you do
([SECURITY.md](SECURITY.md)). The same dialog shows the port and the last lines of the audit log.

### Optional

- **An AutoCAD MCP to draw with.** [AutoCAD MCP Pro](https://github.com/U-C4N/Autocad-MCP) (`pip install autocad-mcp-pro`,
  `AUTOCAD_MCP_BACKEND=ezdxf` with no AutoCAD, `TOOL_PACKS=core,arch`) writes the records route. Any other MCP can draw the
  layer standard.
- **A DWG converter**, to read and write DWG: the free
  [ODA File Converter](https://www.opendesign.com/guestfiles/oda_file_converter) (found under `C:\Program Files\ODA`, or
  through `PLOMADA_ODA`), or LibreDWG's `dwg2dxf` / `dxf2dwg` on PATH.

### Environment variables

| Variable | Effect |
|---|---|
| `PLOMADA_TOOLS=all` | List all 51 tools instead of the 16 and `toolbox` |
| `PLOMADA_PORT` | The port, in SketchUp's process and in the bridge (7883 by default). Without it, a second SketchUp whose port is taken moves on to the next free one (up to 10 tries) |
| `PLOMADA_HOME` | The folder of `bridge.token`, `endpoint.json`, `instances/`, `busy/` and `audit.log` (`%LOCALAPPDATA%\Plomada` by default) |
| `PLOMADA_LIBRARY` | The component library (a folder with `mapa_componentes.json`) |
| `PLOMADA_ODA` | The ODA File Converter, when it is not under `C:\Program Files\ODA` |
| `PLOMADA_CAD_CACHE` | Where the `cad_` tools keep what they read (a folder in the temp directory by default) |

## The agent skill

`skill/` is an [agent skill](skill/SKILL.md) that teaches a model to work the way this page describes: understand, reason,
create freely in Ruby, look and measure, correct. It has the Ruby that runs, what to ask each tool, the traps, and
references for the builders. Copy the folder into your agent's skills directory, for example `~/.claude/skills/plomada` for
Claude Code. The server's own instructions carry the short version.

## Known limits

- **`execute_ruby` is a guard against mistakes, not a sandbox,** and it is off until the user allows it.
- **A deadline cannot interrupt a single native SketchUp call** (a big export, a boolean on a huge solid): it lands when the
  call returns. SketchUp answers nothing while a script or an export runs; `status` then says it is busy, with what and for
  how long, instead of hanging.
- **`changes` is a comparison of snapshots.** An edit that keeps both the box and the number of entities of a group (a vertex
  moved inside its box, a painted face) is not seen; when the run left an undo step and `changes` saw nothing, its summary
  says something else may have changed. Shadows, style and camera are not watched, and `undo` does not revert them: check
  them with `look`. Past 40,000 groups and components only the top level is compared. Each kind lists 12 rows
  and counts the rest by tag; the faces and solids of new pieces are counted for at most 1.5 s or 500,000 entities, and
  `partly_counted` says so.
- **Undo does not delete files.** What a run wrote is listed in `files_written` and stays.
- **The SketchUp window must not be minimized** for `look`, `capture_view` and `export_drawings`: they draw through it.
- **Several SketchUps:** the tools talk to one at a time. When the one in use is gone and exactly one other runs, the call
  moves to it; with several, it fails and names them, because Plomada never guesses which file to edit.
- **`export_model` skp needs a model saved once:** SketchUp refuses to copy an untitled model.
- **The builders of the toolbox have their own limits:**
  - Rebuilding a lower storey does not recut the stair well in the slab above; every storey needs at least one wall.
  - Stairs are massing: solid flights and landing, no railings. Walls curve in plan only. No arched openings on curved
    walls, and an opening may not straddle the vertex between two segments. No structural checks: a balcony cantilevers as
    far as its outline says.
  - Three or more walls ending at one point, junctions sharper than 5°, an inner wall face tighter than 300 mm radius and an
    X crossing that involves a curve are refused. Two straight walls that cross at an angle other than 90° can leave sliver
    faces: square them first.
  - A gable roof needs a rectangular footprint; a hip takes any simple outline but no courtyard.
  - Inference is a guess. `plan_from_dxf` reads walls drawn as two parallel lines (or outlines or hatches) 60 to 600 mm apart,
    doors with a swing or a door block, windows as lines or blocks, room text, and with `extras` columns, glazing, furniture
    blocks and the floor slab. Heights, sills and materials are defaults; walls drawn as a single line, splines approximating
    curves, stairs, roofs and the site are not inferred. [docs/infer.md](docs/infer.md) says where it fails.
  - The component library is yours and does not ship with Plomada; without it, or for a block it does not map, furniture is a
    few massing boxes. Loading a library model blocks SketchUp for up to 3 s the first time it enters a model. A library plant
    over 50,000 faces is shown as a massing sphere. The site is flat.

## Development

```powershell
uv run pytest                           # the bridge: DXF, CAD reading, the feedback and execute_ruby tools, the MCP surface
ruby -Itest test/run_all.rb             # the extension: geometry, plan, pump, execute_ruby (Ruby 3.2, no SketchUp)
uv run python scripts/ruby_tests.py     # the same suite on the Ruby inside SketchUp: no Ruby to install, SketchUp not opened
uv run ruff check . ; uv run ruff format --check .
uv run python scripts/build_rbz.py      # dist/plomada-<version>.rbz
uv run python scripts/check_compat.py some.skp   # is this file newer than the installed SketchUp?
```

The live checks need a SketchUp with the extension, **Allow execute_ruby** ticked and an empty model; they leave the model as
they found it and end with a table: `scripts/live_ruby.py` (`execute_ruby`), `scripts/live_feedback.py` (`look`, `measure`,
`inspect`, `compare`, `export_drawings`, `export_model`), `scripts/live_kit.py` (`Plomada::Kit` and every Ruby example of
the skill), `scripts/e2e_house.py` and `scripts/e2e_curvas.py` (the builders) and `scripts/bench.py --certify` (writes
`bench/results-<date>.json`; the committed results are from October 2026).

**A second, isolated SketchUp for development.** `scripts\sketchup-dev.cmd` starts SketchUp with `PLOMADA_DEV_DIR` (the
extension loads from this checkout instead of the Plugins folder), `PLOMADA_PORT=7884` (this process only; the stored port is
never rewritten) and `PLOMADA_HOME=%LOCALAPPDATA%\Plomada-dev` (its own token). The SketchUp you work in keeps 7883.
`scripts/dev.py` talks only to 7884 (`ruby`, `reload`, `call`); `scripts/dev_restart.ps1` and `scripts/dev_open.ps1` restart it
and open models in it. Without the variables nothing changes.

CI runs ruff, pytest and the Ruby suite on Windows and Ubuntu. Tuning constants live in
[`extension/plomada/config.rb`](extension/plomada/config.rb) and
[`src/plomada_bridge/config.py`](src/plomada_bridge/config.py), one place per side. Release notes are in
[CHANGELOG.md](CHANGELOG.md); the idea and the principles of 0.8 are in [docs/PLAN_0.8.md](docs/PLAN_0.8.md).

## Repo layout

```text
extension/plomada.rb        loader (registers the extension)
extension/plomada/          the extension: pump, protocol, geometry/ (pure Ruby), su/ (SketchUp side), ruby_kit.rb (Plomada::Kit)
src/plomada_bridge/         the stdio MCP server: server.py (tools), toolbox.py, feedback.py (look, measure, inspect, compare),
                            cadtools.py and cadread*.py (CAD reading), the DXF/DWG reader, inference, writer, preview, models
skill/                      the agent skill: SKILL.md and its references
test/                       minitest suite with FakeSocket, FakeModel, FakeEntities, FakeView
tests/                      pytest suite and fixtures
scripts/                    install.ps1, live checks, bench.py, build_rbz.py, check_compat.py, the dev-instance helpers
bench/                      measured results (October 2026)
docs/                       0.8 plan, drawing standard, inference, record contract, images
```

## License

[MIT](LICENSE)
