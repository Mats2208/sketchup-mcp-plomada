# frozen_string_literal: true

require 'json'
require_relative 'geometry'
require_relative 'su/kit'
require_relative 'su/builders'

module Plomada
  # Optional helpers for the Ruby an agent writes in execute_ruby: the few pieces that are tedious to get right by
  # hand (walls with joints and openings, slabs with holes, mouldings, roofs, stairs), as plain functions. Nothing
  # here is a frame to work in: each one draws a piece and hands back its Sketchup::Group, to be edited like any
  # other group.
  #
  # Millimetres, z up. A point is [x, y]; in a path it may be [x, y, bulge], bulge = tan(sweep / 4) of the arc that
  # starts there, positive counter-clockwise. Every function that draws takes name:, tag:, material: and into:. With
  # a name, what the same parent already holds under that name is erased first, so a script can run again.
  #
  # Plomada::Kit.help lists it; Plomada::Kit.help(:walls) explains one, with an example that runs.
  module Kit
    DATA = 'plomada_kit' # attribute dictionary; not CONFIG[:dictionary], which marks what the plan builders own
    COMMON = 'name: nil, tag: nil, material: nil, into: nil'
    ROOFS = %w[flat gable hip].freeze
    STAIRS = %w[straight l u].freeze
    RAILINGS = %w[bars glass solid].freeze
    LEAVES = %w[hinged sliding].freeze
    RISER_MM = 175.0 # the riser stairs aims at when it is not given their number

    # name => [signature, what it does, example]. scripts/live_kit.py runs every example.
    DOCS = {
      group: ["group(name, tag: nil, material: nil, into: nil) { |g| ... }",
              'An empty group with that name, the old one of the same name in the same parent erased. Draw in g.entities.',
              "K.group('Pergola', tag: 'Exterior') { |g| 4.times { |i| K.box([0, i * 900, 2400], [3000, (i * 900) + 80, 2550], into: g) } }"],
      material: ["material(name, '#RRGGBB' = nil, alpha: nil)",
                 'Finds or makes a material. Wherever material: is asked, a name, a colour, or a Sketchup::Material will do.',
                 "K.material('Lime render', '#EFEAE0')"],
      box: ["box([x0, y0, z0], [x1, y1, z1], #{COMMON})",
            'A block between two corners.',
            "K.box([0, 0, 0], [1200, 600, 750], name: 'Counter', material: '#8A6E52')"],
      points: ['points(path, closed: false)',
               'The path as plain [x, y] points, its arcs divided (5 mm off the true curve at most).',
               'K.points([[0, 0, 0.4142], [3000, 3000]]).size'],
      circle: ['circle([x, y], diameter)',
               'A circle as a closed path: a column is slab(circle(...)), a round hole goes in holes.',
               "K.slab(K.circle([0, 0], 400), thickness: 2800, top: 2800, name: 'Column')"],
      walls: ["walls([{ path:, thickness:, height:, openings:, closed:, side:, id: }, ...], z: 0, height: 2800, thickness: 200, #{COMMON})",
              'Walls drawn by their axis, as ONE closed solid: corners mitred; a path that ends on the axis, on the face or inside the ' \
              'thickness of another wall joins it, and two that overlap at their ends make a corner (what it moved is printed; ' \
              'openings stay where they were). openings ' \
              'cut through with their jambs. side: center, left or right of the axis. An opening is { at:, width:, height:, sill:, ' \
              'arch:, kind:, id:, swing:, hand:, leaf:, open: }: at runs along the path from its start to the near jamb; arch is the rise of an arched head; ' \
              'kind is door, or window when it has a sill; the last four are for joinery. It refuses, with numbers, what it cannot join (three ends in one ' \
              'point, an opening over a corner).',
              "K.walls([{ path: [[0, 0], [8000, 0], [8000, 6000], [0, 6000]], closed: true,\n" \
              "           openings: [{ at: 1000, width: 900, height: 2100 }, { at: 5600, width: 1800, height: 1200, sill: 900 }] },\n" \
              "         { path: [[5000, 0], [5000, 6000]], thickness: 120, openings: [{ at: 2500, width: 800, height: 2100 }] }],\n" \
              "        name: 'Walls', material: '#F2F0EB')"],
      openings: ['openings(walls_group)',
                 'The openings of what walls drew, in world mm: id, kind, width, height, sill, thickness and tr, a transformation ' \
                 'that puts the near jamb at the origin, x along the wall, y across it (0 in its middle), z up from the sill. Draw ' \
                 'your own joinery there. An opening on an arc comes as several flat panels with one id.',
                 "w = K.walls([{ path: [[0, 0], [4000, 0]], openings: [{ at: 1000, width: 1500, height: 1200, sill: 900 }] }], name: 'W')\n" \
                 "K.group('Shutters') do |g|\n" \
                 "  K.openings(w).each { |o| K.box([0, 110, 0], [o[:width], 140, o[:height]], into: g).transform!(o[:tr]) }\n" \
                 'end'],
      joinery: ["joinery(walls_group, leaf: 'hinged', open: 0, name: nil, tag: nil, into: nil)",
                'Plain windows and doors (frame, glass, leaf) in every opening of what walls drew, as components. A start, or a stand-in. ' \
                'open: degrees of a hinged leaf (0 to 120), per cent of a sliding one. leaf: sliding gives two glazed leaves in a frame, or one ' \
                'leaf hung on the face of the wall for a door under 1400. An opening may carry its own leaf: and open:, and swing: in or out ' \
                '(the side), hand: left or right (the hinge, or the way it slides).',
                "K.joinery(K.walls([{ path: [[0, 0], [4000, 0]],\n" \
                "  openings: [{ at: 400, width: 900, height: 2100, open: 80 }, { at: 1900, width: 1800, height: 2100, leaf: 'sliding', open: 50 }] }], name: 'W'), name: 'Doors')"],
      slab: ["slab(outline, thickness:, top: 0, holes: [], #{COMMON})",
             'A flat plate of any outline, arcs included, with holes. Also a deck, a plinth, a column, a pool floor.',
             "K.slab([[0, 0], [6000, 0, 0.3], [6000, 4000], [0, 4000]], thickness: 200, holes: [K.circle([2000, 2000], 900)], name: 'Floor')"],
      sweep: ["sweep(path, profile, z: 0, closed: false, #{COMMON})",
              'A profile run along a path with mitred corners: cornice, skirting, kerb, gutter, rail. The profile is [[out, up], ...]: ' \
              'out is outward on a closed path and to the right of the way on an open one.',
              "K.sweep([[0, 0], [6000, 0], [6000, 4000], [0, 4000]], [[0, 0], [60, 0], [180, 120], [180, 200], [0, 200]], z: 2800, closed: true, name: 'Cornice')"],
      roof: ["roof(outline, kind: 'hip', base: 2800, pitch: 25, overhang: 400, thickness: 200, gable_walls: 0, #{COMMON})",
             'A roof on an outline. hip: one slope per side on any outline (L, T, U). gable: a rectangle, ridge along the long side; gable_walls is the ' \
             'thickness of its end walls. flat. base is the height where the roof meets the outer face of the walls.',
             "K.roof([[0, 0], [9000, 0], [9000, 4000], [5000, 4000], [5000, 8000], [0, 8000]], base: 2800, pitch: 28, name: 'Roof', material: '#9A5B43')"],
      stairs: ["stairs(at, rise:, width: 1000, going: 280, risers: nil, direction: 0, kind: 'straight', turn: 'left', z: 0, #{COMMON})",
               "Concrete steps climbing rise mm from z. at is the middle of the first riser, direction in degrees (0 = +x). kind: straight, " \
               "l or u (with a landing). The last riser lands on the floor above. info(group) gives the footprint, for the hole in that floor.",
               "s = K.stairs([0, 0], rise: 2950, width: 1100, kind: 'u', name: 'Stairs')\n" \
               "K.slab([[-1500, -2000], [6000, -2000], [6000, 4000], [-1500, 4000]], thickness: 150, top: 2950, holes: [K.info(s)['footprint']], name: 'Upper floor')"],
      railing: ["railing(path, z: 0, height: 1100, style: 'bars', rail: true, closed: false, side: 'left', name: nil, tag: nil, into: nil)",
                'A railing on a path: bars, glass or solid. Posts, bars and panes are groups inside. z is the height of its foot, or a list ' \
                'with one for each point of the path: it then climbs (a ramp, a curved stair). In place of the path, what stairs drew: it ' \
                'follows its nosings and landings on that side, left or right going up. info(stairs)["sides"] has those lines, [x, y, z].',
                "s = K.stairs([0, 0], rise: 2800, kind: 'l', name: 'Stairs')\n" \
                "K.railing(s, side: 'left', name: 'Stair railing')\n" \
                "K.railing([[0, 3000], [4000, 3000, 0.2], [4000, 6000]], z: [0, 0, 500], style: 'glass', name: 'Ramp railing')"],
      curtain_wall: ["curtain_wall(path, height:, z: 0, spacing: 1200, transoms: [], profile: [50, 100], closed: false, name: nil, tag: nil, into: nil)",
                     'Mullions, rails and glass along a path. transoms are heights over z; profile is [face, depth] of a mullion.',
                     "K.curtain_wall([[0, 0], [6000, 0], [6000, 3000]], height: 3200, transoms: [900], name: 'Glazing')"],
      info: ['info(group)',
             'What the kit remembers of a piece: the openings of walls; footprint, risers, riser and going of stairs; top of a roof.',
             "K.info(K.stairs([0, 0], rise: 2800, name: 'Stairs'))['riser']"],
      help: ['help(*names)', 'The list, or those functions in full, each with an example.', 'K.help(:walls)']
    }.freeze

    class << self
      # The list is short on purpose: it has to fit in an answer together with whatever else the run prints.
      def help(*names)
        if names.empty?
          return ['K = Plomada::Kit. Millimetres, z up; a path vertex is [x, y] or [x, y, bulge]. What draws also takes name:, tag:, ' \
                  'material:, into: and returns its group. K.help(:walls, :roof) explains those, with an example of each.'] +
                 DOCS.map { |_, (call, text, _)| "#{brief(call)}: #{text[/\A.*?\.(?= |\z)/].chop}" }
        end
        names.flat_map do |name|
          call, text, example = DOCS[name.to_sym] || raise(InvalidParams, "no #{name.inspect} in the kit; it has #{DOCS.keys.join(', ')}")
          ["K.#{call}", text, "K = Plomada::Kit\n#{example}"]
        end
      end

      def group(name = nil, tag: nil, material: nil, into: nil)
        ents = entities(into)
        ents.grep(Sketchup::Group).each { |g| g.erase! if g.valid? && g.name == name.to_s } if name
        g = ents.add_group
        g.name = name.to_s if name
        g.layer = SU.tag(model, tag.to_s) if tag
        g.material = paint(material) if material
        yield g if block_given?
        g
      end

      def material(name, color = nil, alpha: nil)
        known = model.materials[name]
        raise InvalidParams, "a colour is '#RRGGBB', got #{color.inspect}" unless color.nil? || color.to_s.match?(/\A#\h{6}\z/)
        raise InvalidParams, "alpha goes from 0 to 1, got #{alpha.inspect}" unless alpha.nil? || (alpha.is_a?(Numeric) && alpha.between?(0, 1))
        return paint(name) if known.nil? && color.nil?

        mat = known || model.materials.add(name)
        mat.color = Sketchup::Color.new(*color.scan(/\h\h/).map(&:hex)) if color
        mat.alpha = alpha.to_f if alpha
        mat
      end

      def box(a, b, **common)
        min, max = [a, b].map { |p| point(p, 3, 'a corner') }.transpose.map(&:minmax).transpose
        raise InvalidParams, "a box needs a size in x, y and z, got #{a.inspect} to #{b.inspect}" if min.zip(max).any? { |p, q| q - p < 1e-6 }

        solid(SU.faces_from_loops(Geometry.box_faces(min, max)), **common)
      end

      def points(path, closed: false)
        pts = vertices(path)
        pairs = pts.each_cons(2).to_a
        pairs << [pts[-1], pts[0]] if closed
        out = pairs.flat_map { |a, b| Geometry::Arc.tessellate(a[0, 2], b[0, 2], a[2], fine(a, b))[0..-2] }
        closed ? out : out << pts[-1][0, 2]
      end

      def circle(center, diameter)
        x, y = point(center, 2, 'center')
        r = positive(diameter, 'diameter') / 2.0
        [[x - r, y, 1.0], [x + r, y, 1.0]]
      end

      def walls(list, z: 0, height: 2800, thickness: 200, **common)
        list = [list] if list.is_a?(Hash)
        z = number(z, 'z')
        walls = []
        cuts = []
        list.each_with_index do |w, i|
          w = keys(w, "walls[#{i}]", %i[path thickness height openings closed side id])
          id = (w[:id] || "wall_#{i + 1}").to_s
          walls << { 'id' => id, 'axis' => vertices(w[:path], "#{id} path"), 'thickness' => positive(w[:thickness] || thickness, "#{id} thickness"),
                     'height' => positive(w[:height] || height, "#{id} height"), 'closed' => w[:closed] ? true : false,
                     'justification' => choice(w[:side] || 'center', %w[center left right], "#{id} side") }
          (w[:openings] || []).each { |o| cuts << opening(o, id, cuts.size + 1) }
        end
        walls, cuts, said = Geometry.meet_ends(walls, cuts)
        said.each { |line| puts "K.walls: #{line}" }
        layout = Geometry.solve_walls(walls, cuts, storey_height: positive(height, 'height'))
        faces = layout[:faces].map { |f| { outer: lift(f[:outer], z), holes: f[:holes].map { |h| lift(h, z) }, normal: f[:normal] } }
        g = solid(faces, **common)
        remember(g, 'openings' => layout[:openings].map do |f|
          { 'id' => f[:id], 'kind' => f[:kind], 'width' => f[:width], 'height' => f[:height], 'sill' => f[:sill], 'thickness' => f[:thickness],
            'arch' => f[:record]['arch_rise'], 'swing' => f[:swing], 'hand' => f[:hand], 'leaf' => f[:record]['leaf'], 'open' => f[:record]['open'],
            'origin' => [f[:origin][0], f[:origin][1], f[:origin][2] + z], 'x' => f[:xaxis], 'y' => f[:yaxis] }
        end)
      end

      def openings(walls)
        (info(walls)['openings'] || raise(InvalidParams, "#{walls.name.inspect} was not drawn by K.walls")).map do |o|
          tr = walls.transformation * Geom::Transformation.axes(SU.pt(o['origin']), SU.vec(o['x']), SU.vec(o['y']), Z_AXIS)
          o.except('origin', 'x', 'y').transform_keys(&:to_sym).merge(tr: tr)
        end
      end

      def joinery(walls, leaf: 'hinged', open: 0, name: nil, tag: nil, into: nil)
        found = openings(walls).map { |o| o.merge(leaf: choice(o[:leaf] || leaf, LEAVES, 'leaf'), open: o[:open] || open) }
        found.each { |o| opened(o[:open], o[:leaf], o[:id]) }
        group(name, tag: tag, into: into) do |g|
          found.each do |o|
            moved = o[:kind] == 'door' && o[:open].to_f.positive?
            if o[:leaf] == 'sliding' || moved
              g.entities.add_instance(leaved(o), o[:tr]).name = o[:id].to_s
              next
            end
            frame = { kind: o[:kind], width: o[:width], height: o[:height], thickness: o[:thickness], swing: o[:swing], hand: o[:hand],
                      record: { 'head' => o[:arch] ? 'arch' : 'flat', 'arch_rise' => o[:arch] } }
            g.entities.add_instance(SU::Openings.definition(model, frame), o[:tr]).name = o[:id].to_s
          end
        end
      end

      def slab(outline, thickness:, top: 0, holes: [], **common)
        thickness = positive(thickness, 'thickness')
        top = number(top, 'top')
        region = Geometry::Boolean.region([{ outer: ring(outline, 'outline'), holes: [] }], holes.each_with_index.map { |h, i| ring(h, "holes[#{i}]") })
        raise InvalidParams, 'nothing is left of the slab: its outline crosses itself, or the holes cover it' if region.empty?

        solid(region.flat_map { |r| Geometry.region_prism(r[:outer], r[:holes], top - thickness, top) }, **common)
      end

      def sweep(path, profile, z: 0, closed: false, **common)
        z = number(z, 'z')
        line = points(path, closed: closed)
        prof = profile.each_with_index.map { |p, i| point(p, 2, "profile[#{i}]") }
        raise InvalidParams, "a profile is a closed shape of 3 points or more, got #{prof.size}" if prof.size < 3

        side = closed && Geometry.signed_area(line).negative? ? 1.0 : -1.0
        rings = prof.map { |out, up| lift(Geometry.offset_polyline(line, side * out, closed: closed), z + up) }
        spans = closed ? line.size : line.size - 1
        loops = (0...prof.size).flat_map do |i|
          a = rings[i]
          b = rings[(i + 1) % prof.size]
          (0...spans).map { |k| [a[k], a[(k + 1) % line.size], b[(k + 1) % line.size], b[k]] }
        end
        loops += [rings.map(&:first).reverse, rings.map(&:last)] unless closed
        loops = loops.map(&:reverse) if Geometry.loops_volume(loops).negative?
        solid(SU.faces_from_loops(loops), **common)
      end

      def roof(outline, kind: 'hip', base: 2800, pitch: 25, overhang: 400, thickness: 200, gable_walls: 0, **common)
        around = ring(outline, 'outline')
        kind = choice(kind, ROOFS, 'kind')
        thickness = positive(thickness, 'thickness')
        base = number(base, 'base')
        overhang = number(overhang, 'overhang')
        gable_walls = number(gable_walls, 'gable_walls')
        if kind == 'flat'
          faces = SU.faces_from_loops(Geometry.prism_faces(Geometry.flat_roof_outline(around, overhang), base, base + thickness))
          return remember(solid(faces, **common), 'top' => base + thickness)
        end
        shape = if kind == 'hip' then Geometry.hip_roof(around, base, overhang, pitch.to_f, thickness)
                else Geometry.gable_roof(around, base, overhang, pitch.to_f, thickness, gable_walls)
                end
        return remember(solid(SU.faces_from_loops(shape[:roof]), **common), 'top' => shape[:ridge_z]) if kind == 'hip' || !gable_walls.positive?

        g = pieces([{ name: 'sheet', faces: shape[:roof] }] + shape[:gables].each_with_index.map { |f, i| { name: "gable_#{i + 1}", faces: f } }, **common)
        remember(g, 'top' => shape[:ridge_z])
      end

      def stairs(at, rise:, width: 1000, going: 280, risers: nil, direction: 0, kind: 'straight', turn: 'left', z: 0, **common)
        rise = positive(rise, 'rise')
        z = number(z, 'z')
        risers = (risers || (rise / RISER_MM).round).to_i
        raise InvalidParams, "stairs need 2 risers or more (4 with a landing), got #{risers}" if risers < (kind.to_s == 'straight' ? 2 : 4)

        rec = { 'start' => point(at, 2, 'at'), 'width' => positive(width, 'width'), 'going' => positive(going, 'going'), 'risers' => risers,
                'riser_height' => rise / risers, 'direction_deg' => direction.to_f, 'kind' => choice(kind, STAIRS, 'kind'),
                'turn' => choice(turn, %w[left right], 'turn') }
        layout = Geometry.stair_layout(rec)
        g = pieces(layout[:pieces].map { |p| { name: p[:name], faces: p[:faces].map { |f| f.map { |q| [q[0], q[1], q[2] + z] } } } }, **common)
        remember(g, 'footprint' => layout[:footprint].map { |p| p.map { |v| v.round(3) } }, 'risers' => risers,
                    'riser' => (rise / risers).round(1), 'going' => rec['going'], 'top' => z + rise,
                    'sides' => Geometry.stair_sides(rec).transform_values { |l| l.map { |x, y, h| [x.round(3), y.round(3), (h + z).round(3)] } })
      end

      def railing(path, z: 0, height: 1100, style: 'bars', rail: true, closed: false, side: 'left', name: nil, tag: nil, into: nil)
        line, foot = climb(path, z, closed, side)
        if line
          parts = Geometry.climbing_railing(line, choice(style, RAILINGS, 'style'), positive(height, 'height'), rail: rail, foot: foot)
          return pieces(parts, name: name, tag: tag, into: into)
        end
        rec = { 'path' => vertices(path), 'closed' => closed ? true : false, 'inset' => 0.0, 'height' => positive(height, 'height'),
                'rail' => rail, 'style' => choice(style, RAILINGS, 'style') }
        pieces(Geometry.railing_parts(rec, [], number(z, 'z'))[:parts], name: name, tag: tag, into: into)
      end

      def curtain_wall(path, height:, z: 0, spacing: 1200, transoms: [], profile: [50, 100], closed: false, name: nil, tag: nil, into: nil)
        z = number(z, 'z')
        rec = { 'path' => vertices(path), 'closed' => closed ? true : false, 'profile' => point(profile, 2, 'profile'), 'sill' => z,
                'mullion_spacing' => positive(spacing, 'spacing'), 'transoms' => transoms.map { |t| z + number(t, 'a transom') }, 'glass' => CONFIG[:curtain_glass_mm] }
        pieces(Geometry.curtain_wall_parts(rec, z + positive(height, 'height'))[:parts], name: name, tag: tag, into: into)
      end

      def info(group)
        raw = group.get_attribute(DATA, 'info')
        raw ? JSON.parse(raw) : {}
      end

      private

      def brief(call) = call.sub(/(?:, )?(?:name|tag): nil.*\)/, ')')

      def model = Sketchup.active_model

      def entities(into)
        return model.entities if into.nil?
        return into if into.is_a?(Sketchup::Entities)
        return into.entities if into.respond_to?(:entities)

        raise InvalidParams, "into is a group, a definition or its entities, got #{into.class}"
      end

      # What material: takes, as a Sketchup::Material: one of them, a colour, a Plomada name or a name of the model.
      def paint(value)
        return value if value.is_a?(Sketchup::Material)
        return material(value, value) if value.to_s.match?(/\A#\h{6}\z/)
        return model.materials[value.to_s] if model.materials[value.to_s]
        return SU.material(model, value.to_s) if CONFIG[:materials].key?(value.to_s)

        raise InvalidParams, "no material #{value.to_s.inspect} in the model: make it with K.material(#{value.to_s.inspect}, '#RRGGBB'), or pass the colour"
      end

      # One group holding these faces, curves softened.
      def solid(faces, name: nil, tag: nil, material: nil, into: nil)
        group(name, tag: tag, material: material, into: into) do |g|
          SU.add_faces(g.entities, faces, always_build: true)
          SU.soften(g.entities)
        end
      end

      # One group with a closed group per part ({name:, faces: loops, material:}).
      def pieces(parts, **common)
        group(common[:name], tag: common[:tag], material: common[:material], into: common[:into]) do |g|
          parts.each { |p| solid(SU.faces_from_loops(p[:faces]), name: p[:name], material: p[:material], into: g) }
        end
      end

      def remember(group, data)
        group.set_attribute(DATA, 'info', JSON.generate(data))
        group
      end

      def opening(raw, wall, number)
        o = keys(raw, "an opening of #{wall}", %i[at width height sill arch kind id swing hand leaf open])
        id = (o[:id] || "#{wall}_#{number}").to_s
        kind = choice(o[:kind] || ((o[:sill] || 0).positive? ? 'window' : 'door'), %w[door window], "#{id} kind")
        { 'id' => id, 'wall' => wall, 'opening_kind' => kind, 'offset' => number(o[:at], "#{id} at"), 'width' => positive(o[:width], "#{id} width"),
          'sill' => number(o[:sill] || 0, "#{id} sill"), 'height' => positive(o[:height], "#{id} height"), 'swing' => choice(o[:swing] || 'in', %w[in out], "#{id} swing"),
          'hand' => choice(o[:hand] || 'left', %w[left right], "#{id} hand"), 'leaf' => o[:leaf] && choice(o[:leaf], LEAVES, "#{id} leaf"),
          'open' => o[:open] && opened(o[:open], (o[:leaf] || 'hinged').to_s, id), 'head' => o[:arch] ? 'arch' : 'flat',
          'arch_rise' => o[:arch] && arch(o, id) }
      end

      # A railing that climbs: [[[x, y, z], ...], mm its posts go under that line]; nil for a level one.
      def climb(path, z, closed, side)
        if path.respond_to?(:get_attribute)
          sides = info(path)['sides'] or raise InvalidParams, "#{path.name.inspect} was not drawn by K.stairs: pass a path with a list of z"
          tr = path.transformation
          line = sides.fetch(choice(side, %w[left right], 'side')).map { |p| SU.to_mm(SU.pt(p).transform(tr)) }
          return [line, info(path)['riser'].to_f]
        end
        return nil unless z.is_a?(Array)

        pts = vertices(path)
        raise InvalidParams, "z needs a height for each point of the path: #{pts.size} points, #{z.size} heights" unless z.size == pts.size
        raise InvalidParams, 'a railing with a list of heights is open: leave closed out' if closed

        heights = z.each_with_index.map { |v, i| number(v, "z[#{i}]") }
        line = pts.each_cons(2).with_index.flat_map do |(a, b), i|
          run = Geometry::Arc.tessellate(a[0, 2], b[0, 2], a[2], fine(a, b))
          run[0..-2].each_with_index.map { |p, k| [*p, heights[i] + ((heights[i + 1] - heights[i]) * k / (run.size - 1))] }
        end
        [line << [*pts[-1][0, 2], heights[-1]], 0.0]
      end

      # The component of an opening whose leaf slides or stands open.
      def leaved(o)
        size = [o[:width], o[:height], o[:thickness]].map { |v| Geometry.fmt(v.round(1)) }.join('x')
        name = "kit_#{o[:kind]}_#{o[:leaf]}_#{size}_#{Geometry.fmt(o[:open].to_f)}_#{o[:swing]}_#{o[:hand]}#{"_#{Geometry.fmt(o[:arch])}" if o[:arch]}"
        defn = model.definitions[name]
        return defn if defn && defn.entities.size.positive?

        defn ||= model.definitions.add(name)
        leaf_parts(o).each do |part|
          SU::Openings.add_part(model, defn.entities, part)
          next unless part[:hinge] && o[:open].to_f.positive?

          piece = defn.entities.grep(Sketchup::Group).last
          turn = Geometry.leaf_turn(part, o[:swing], o[:open].to_f)
          piece.transform!(Geom::Transformation.rotation(SU.pt(part[:pivot]), Z_AXIS, turn * Math::PI / 180.0))
        end
        defn
      end

      def leaf_parts(o)
        if o[:leaf] == 'sliding'
          raise InvalidParams, "#{o[:id]}: an arched opening has no sliding leaf here; draw it, or use leaf: 'hinged'" if o[:arch]

          return Geometry.sliding_parts(o[:kind], o[:width], o[:height], o[:thickness], open: o[:open].to_f,
                                        side: o[:swing] == 'out' ? -1.0 : 1.0, way: o[:hand] == 'right' ? -1.0 : 1.0)
        end
        return Geometry.door_parts(o[:width], o[:height], o[:thickness], o[:swing], o[:hand]) unless o[:arch]

        Geometry.arch_door_parts(o[:width], o[:height], o[:arch], o[:thickness], o[:swing], o[:hand])
      end

      def opened(value, leaf, id)
        most = leaf == 'sliding' ? 100 : 120
        return value.to_f if value.is_a?(Numeric) && value.between?(0, most)

        raise InvalidParams, "#{id} open goes from 0 to #{most} (#{leaf == 'sliding' ? 'per cent' : 'degrees'}), got #{value.inspect}"
      end

      def arch(opening, id)
        rise = positive(opening[:arch], "#{id} arch")
        return rise if rise <= [mm(opening[:width]) / 2.0, mm(opening[:height])].min + 1e-6

        raise InvalidParams, "#{id}: an arch rises half its width at most (#{mm(opening[:width]) / 2.0} mm) and no more than its height, got #{rise}"
      end

      # A small circle gets more sides than the usual 5 mm would give it, so it shades round; an arc of a wall's size
      # is divided as walls divides it, and both share their points.
      def fine(from, to)
        return nil if Geometry::Arc.straight?(from[2])

        [CONFIG[:arc_chord_tol_mm], 0.0152 * Geometry::Arc.center_radius(from[0, 2], to[0, 2], from[2])[1]].min
      end

      # A closed path as a counter-clockwise ring of plain points.
      def ring(path, what)
        pts = Geometry.ccw_ring(points(vertices(path, what), closed: true))
        raise InvalidParams, "#{what} needs 3 points or more (or two with arcs), got #{path.inspect[0, 80]}" if pts.size < 3

        pts
      end

      def vertices(path, what = 'path')
        raise InvalidParams, "#{what} is a list of 2 points or more, got #{path.inspect[0, 80]}" unless path.is_a?(Array) && path.size >= 2

        path.each_with_index.map do |v, i|
          p = v.is_a?(Array) && v.size == 3 ? point(v, 3, "#{what}[#{i}]") : point(v, 2, "#{what}[#{i}]")
          Geometry::Arc.check_bulge!(p[2], i, what)
          p
        end
      end

      def point(value, size, what)
        ok = value.is_a?(Array) && value.size == size && value.all? { |v| v.is_a?(Numeric) && v.to_f.finite? }
        raise InvalidParams, "#{what} must be #{size} numbers in mm, got #{value.inspect[0, 80]}" unless ok

        value.map { |v| mm(v) }
      end

      def number(value, what)
        raise InvalidParams, "#{what} must be a number in mm, got #{value.inspect}" unless value.is_a?(Numeric)

        mm(value)
      end

      def positive(value, what)
        raise InvalidParams, "#{what} must be more than 0 mm, got #{value.inspect}" unless value.is_a?(Numeric) && value.positive?

        mm(value)
      end

      def choice(value, allowed, what)
        return value.to_s if allowed.include?(value.to_s)

        raise InvalidParams, "#{what} is one of #{allowed.join(', ')}, got #{value.inspect}"
      end

      # Hashes may come from args, with text keys.
      def keys(raw, what, known)
        raise InvalidParams, "#{what} must be a hash, got #{raw.inspect[0, 80]}" unless raw.is_a?(Hash)

        out = raw.to_h { |k, v| [k.to_sym, v] }
        extra = out.keys - known
        raise InvalidParams, "#{what} takes #{known.join(', ')}; not #{extra.join(', ')}" unless extra.empty?

        out
      end

      # A SketchUp Length (2.8.m, 900.mm) is inches inside: it says what it means all the same.
      def mm(value) = value.is_a?(Length) ? SU.mm(value) : value.to_f

      def lift(pts, z) = pts.map { |p| [p[0], p[1], (p[2] || 0.0) + z] }
    end
  end
end
