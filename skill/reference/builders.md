# The plan builders

An optional way of working: describe a storey as data (PlanInput) and let Plomada build it, read it back and draw it
in CAD. It is quick and exact for ordinary floors (walls, doors, windows, slabs, a roof), it keeps the plan in the
model, and it goes to DXF and to Revit. It only knows the shapes it knows: for anything else, or to go further than a
plain model, write Ruby.

These tools are not in the list by default. Run them through `toolbox`:

```
toolbox()                                          the names, one line each
toolbox(name="build_plan")                         what it takes
toolbox(name="build_plan", arguments={"plan": ...})   runs it, with its own checks
```

Below, `build_plan(...)` means that. With the variable `PLOMADA_TOOLS=all` in the server's environment every tool is
listed and called by its name. What a builder made can be edited in Ruby like any group, but `get_plan` and the edit
tools go on reading the stored plan: after changing a wall by hand, do not rebuild that storey.

## Pick the input route

Every route here ends in the same builder. Choose by what you have:

| You have | Route | Calls |
|---|---|---|
| **AutoCAD MCP Pro** (its `arch_*` tools) | A: records | draw with `arch_*` → export DXF → `build_from_autocad(dxf_path)` |
| **Any other AutoCAD/CAD MCP**, or a person drawing | B: layer standard | draw on the `PLOMADA-*` layers → save DXF/DWG → `build_from_autocad(dxf_path)` |
| **An existing drawing** (architect's DXF/DWG: plain lines, arcs, text) | C: inference | `plan_from_dxf(path)` → read the report → fix the plan → `build_plan(plan)` |
| **Only a prompt / a brief** | D: plan JSON | write the PlanInput → `preview_plan` → `build_plan`; `write_plan_dxf(open=true)` for the AutoCAD drawing |
| **An image or PDF of a plan** | E: read it yourself | measure it into a PlanInput (state every assumption) → `preview_plan` → confirm with the user → `build_plan` |

- **A and B are exact.** The drawing *is* the data, so what gets built is what was drawn.
- **C is a guess.** Take from it what convinces you; if you build it, tell the user what was assumed.
- **D and E are as good as your plan JSON.** Use `preview_plan` to check it before building, and keep
  the JSON: it is the source of truth for later edits.

Details, examples and the full layer standard: [routes.md](routes.md).

## A real architect's sheet (0.7)

Students and studios hand over **one DWG with every floor side by side**, walls as plain lines,
glazed façades, column blocks, furniture blocks and built-in furniture drawn as linework. The 0.7 route
takes that sheet as it is, floor by floor, **without stacking the floors** (the way the architect wants
to look at each plan on its own):

1. Find each floor's box in drawing units (the axes, the floor titles, `drawing_info` of an AutoCAD MCP).
2. `plan_from_dxf(path, region=[xmin, ymin, xmax, ymax], layers={walls, doors, windows, rooms, columns,
   furniture, ignore}, extras=true)`: walls and openings as before, plus `columns` (exact outlines),
   `curtain_walls` (glazing outside the walls), `objects` (every furniture block where it is drawn, with
   its name, insert, rotation and footprint box, and built-in furniture linework as benches, counters and
   tables) and the floor `slabs`. Walls that are stubs or a column's own faces are dropped and reported.
3. `build_plan(plan, storey=<floor>, elevation=0, roof="none", repair=true, furniture="library")`: every
   floor at elevation 0 lands where it is drawn, next to the others. `repair=true` fixes the junctions a real
   drawing leaves ambiguous (an end 135 mm past an axis, a door running into a corner) and lists each fix in
   `repairs`.
4. `add_underlay(path, name=<floor>, region=..., skip_layers=[axes, section lines, people])`: the drawing
   itself flat under the floor (tag `Referencia_CAD`), so the 3D can be checked line by line against the 2D.
5. What the drawing only implies (tiered seating drawn as hatch bands, a sunken stage, a mezzanine): measure
   it and add `slabs` with `top_offset` (one per step) to the plan before building; tell the user.
6. `save_model()`.

**What extras reads from context (0.7), so check these in the report and the captures:**
- *Vegetation by size and place, never by block name*: a canopy of 3 m or more is a tree (`VEG_ARBOL_GRANDE`
  from 5.5 m, else `VEG_ARBOL_MEDIANO`), 1-3 m outside the slab a shrub (`VEG_ARBUSTO`), else a potted plant
  (`VEG_MACETA_GRANDE` / `_CHICA`); a trunk block inside a canopy merges into it. Map one model per `VEG_*` key.
  An unnamed block counts as vegetation by its drawing (hundreds of short segments) only when tree-sized or on a
  vegetation layer.
- *Linework furniture by its neighbours*: two or more seats around a piece make it a table (750); a lone
  rectangle 1.85-2.25 m long is a bed (500); a small round piece a stool (450); 50 cm or deeper against a wall
  a counter (900), and a free counter with no sink or hob a table; a piece holding other pieces over 30 % of
  it is a rug (15 mm); linework drawn around a block that fills it is that block's outline (dropped). Built-in
  pieces close against wall faces (a counter drawn with three lines).
- *Basins and hobs* sit in the counter under them; a wall basin with none hangs at 400 mm.
- *Door blocks outside any wall opening* (shaft fronts, cubicles) become closed leaves, hinged at the swing
  arc's centre, closed toward the arc end the drawn leaf does not reach.
- *Short thick wall pieces against a column* are built as solid columns, never walls with a window.

**From the sheet to one building.** Keep the side-by-side model; `save_model(path=<new file>)` and, in the
copy, `stack_storeys(storeys=[{name, elevation, copies}], reference=<ground floor>, site_storey=<ground>)`.
Floors align by their columns (check `offsets.matched_columns`: every floor should match most of its
columns; confirm against a core element such as the stair block). Elevations are cumulative storey heights
plus slab; a typical floor drawn once (N09-13) is given as `copies`.

**Mezzanines and stairs the drawing only projects** (lines on a projection layer): a slab record with
`top_offset` (up to 6 m) and a hole over its stair, a railing `on` it, and the stair as step slabs or a
`stairs` record measured from the stair block.

**Review like an architect, floor by floor.** After each floor: a top view beside the CAD crop and two or
three close views (`capture_view`); name what is wrong, fix the rule or add the missing piece to the plan,
rebuild that floor, look again. Never rebuild every floor blind.

**Furniture that looks right.** Objects take the library model mapped to their **block name** in
`mapa_componentes.json` → `designcenter`. Look at the block in its own axes to find its front (where a
person faces it); models face −y; set `rot` (front −y: 0, +x: 90, +y: 180, −x: 270) so chairs around a round
table all face its centre. `fit`: `real` (own size, centred in the block), `footprint` (scaled into the
block), `stretch` (fills the block in plan, keeps its height). Check a crowded room in `capture_view` before
building every floor. Without a model an object is its outline extruded to the height its category gives.

## The build loop (one storey)

1. `status`.
2. Build the storey with one of:
   - `build_from_autocad(dxf_path, storey="N00", ...)`;
   - `build_plan(plan, storey="N00", ...)`.

   Common options:
   - `storey_height`: walls, floor to underside of the next slab, mm;
   - `slab`: the automatic 150 mm floor slab;
   - `roof`: `flat` | `gable` (rectangular footprint only) | `hip` (any simple outline) | `none`;
   - `overhang`;
   - `elevation`: explicit floor level; the default stacks on the storey below;
   - `furniture`: `library` | `massing`;
   - `replace`: erase what Plomada built on that storey first;
   - `ground_level_mm`: the terrain level, from the first call.
3. `capture_view(view="fit", style="shaded")`. Look at it, then read the result's `warnings`.
4. Edit with the edit tools (below) instead of rebuilding, when the change is local.

**Several storeys.** Build them one call per storey in order: SS, N00, N01, N02... Each one stacks on
the one below, gets the stair well cut in its slab, and replaces the roof below. **Always pass
`storey`** to edit tools when the model has more than one storey; they refuse without it, because wall
ids repeat between storeys.

**Then, as needed:**
- `add_terrain(margin=2000)`;
- `auto_scenes()`: one camera per room, four exteriors and an aerial, no coordinates needed;
- `export_scene_images(dir, width, height, style)`;
- `export_drawings(dir)`: plans, elevations, sections and axonometrics as PNG, all at one scale;
- `export_model(path, "glb")` for Blender. Not FBX: SketchUp writes ASCII FBX, which Blender refuses.

## Editing an existing build

- `get_plan(storey)` returns the plan stored in the model. Edit from it, not from memory.
- The edit tools all re-solve from the stored plan, as one undo step each:
  - `add_wall`, `set_wall_height`;
  - `add_opening`, `move_opening`;
  - `add_slab`, `set_slab`;
  - `add_roof`;
  - `set_material`.
- `undo(steps)` undoes Plomada calls. `reset_plomada` erases only what Plomada made.

## The plan, in one screen

Full contract with every field and default: [plan-input.md](plan-input.md).

```json
{
  "walls": [
    {"id": "EXT", "axis": [[0,0],[10000,0],[10000,8000],[0,8000]], "thickness": 200, "closed": true},
    {"id": "INT", "axis": [[6000,0],[6000,8000]], "thickness": 120}
  ],
  "openings": [
    {"id": "D1", "wall": "EXT", "opening_kind": "door", "offset": 2000, "width": 900},
    {"id": "W1", "wall": "EXT", "opening_kind": "window", "offset": 10000, "width": 1500, "sill": 900, "height": 1200}
  ],
  "rooms": [
    {"id": "R1", "name": "Living", "at": [3000, 4000]},
    {"id": "R2", "name": "Bedroom", "at": [8000, 4000]}
  ]
}
```

**Walls**
- A wall is an **axis** polyline plus a `thickness`, with `justification` `center` (default), `left`
  or `right`, seen from the first point.
- **Junctions.** L corners, T junctions (an axis ending *on* another wall's axis) and perpendicular X
  crossings are solved automatically. Draw interior walls to the exterior wall's **axis**, not to its
  face.
- **Refused:** three or more walls ending at one point; junctions sharper than 5°; oblique X crossings.

**Curves**
- A vertex is `[x, y]` or `[x, y, bulge]`. `bulge = tan(sweep/4)` on the segment that **starts** at that
  vertex: positive is counter-clockwise. A quarter circle is 0.4142, a semicircle is 1.
- **Never more than 1:** split bigger arcs.
- The inner face radius must be 300 mm or more.

**Openings**
- `offset` is the distance **along the host axis** (arc length on curves, accumulated over the
  segments, from the axis's first point) to the near jamb.
- Defaults: doors sill 0 and height 2100; windows sill 900 and height 1200.

**Everything else** is a list next to these: `stairs`, `slabs`, `railings`, `planters`, `columns`,
`curtain_walls`, `pools`, `ramps`, `furniture` and `site`.
