# frozen_string_literal: true

require_relative 'pick'
require_relative 'snapshot'
require_relative '../geometry'
require_relative '../clock'

module Plomada
  module SU
    # inspect: what is in the model and what looks wrong in it, whoever made
    # it. Everything it says is an observation with a place; some of it will
    # be intended (a pile in the ground, a lamp in the air).
    module Survey
      CHECKS = %w[open_solids empty duplicates overlaps floating hidden origin loose far tiny].freeze
      TOUCH_MM = 5.0         # pieces this close touch
      DEEP_MM = 10.0         # pieces this deep in each other overlap
      NEARLY_MM = 50.0       # a piece this close to what would hold it is held by what nobody draws (a handle's pins, casters)
      GROUND_MM = 300.0      # a piece this near the lowest level stands on the ground
      SMALL_MM = 800.0       # a handle, a switch, a bracket
      OBJECT_MM = 5000.0     # a group larger than this is a storey or a lot, not an object
      FAR_FACTOR = 20.0      # times the size of the rest
      TINY_MM = 1.0
      ORIGIN_MM = 5.0
      OVERLAP_MS = 4_000
      FLOAT_MS = 4_000
      PIECE_TRIANGLES = 6_000
      ROWS_KEPT = 300        # per kind of problem, for the file the bridge writes
      ITEMS_MAX = 2_000

      # One piece with its box, the faces drawn directly in it and whether those close.
      Node = Struct.new(:piece, :box, :faces, :inside, :solid, :level, :groups)

      module_function

      def run(model, params)
        t0 = Clock.now_ms
        depth = params['depth'].nil? ? 1 : params['depth']
        raise InvalidParams, "depth must be an integer from 1 to 10, got #{depth.inspect}" unless depth.is_a?(Integer) && depth.between?(1, 10)

        roots = params['what'].nil? ? Pick.top(model) : Pick.find(model, params['what'], 'what')
        zone = zone(params['inside'])
        nodes = gather(roots, zone)
        out = { 'unit' => 'mm', 'summary' => summary(model, nodes, params) }
        unless params['checks'] == false
          checks = params['checks'].is_a?(Array) ? params['checks'].map { |c| Plan.choice(c, 'checks', CHECKS) } : CHECKS
          out['problems'] = Problems.new(model, nodes, whole: params['what'].nil? && zone.nil?).list(checks)
        end
        out['items'] = items(nodes, depth)
        out['took_ms'] = (Clock.now_ms - t0).round
        out
      end

      def zone(value)
        return nil if value.nil?

        ok = value.is_a?(Array) && value.size == 2 && value.all? { |p| p.is_a?(Array) && p.size == 3 && p.all?(Numeric) }
        raise InvalidParams, "inside must be [[x, y, z], [x, y, z]] in mm, got #{value.inspect[0, 80]}" unless ok

        (0..2).map { |i| value.map { |p| p[i] }.min.to_f } + (0..2).map { |i| value.map { |p| p[i] }.max.to_f }
      end

      # Every piece under the roots (those that reach the zone), with what is drawn in it.
      def gather(roots, zone)
        own = {}
        nodes = []
        base = roots.to_h { |p| [p.chain.map(&:entityID), p.depth] }
        Pick.walk(roots) do |p|
          box = Pick.box(p)
          next false if zone && !(box && Geometry.boxes_touch?(box, zone))

          level = (1..p.depth).filter_map { |n| base[p.chain.first(n).map(&:entityID)] }.first
          faces, groups = own[p.defn.entityID] ||= count(p.defn)
          nodes << Node.new(p, box, faces, 0, faces.positive? ? p.entity.manifold? : nil, p.depth - level, groups)
          true
        end
        nodes
      end

      def count(defn)
        faces = 0
        groups = 0
        defn.entities.each do |e|
          case e
          when Sketchup::Face then faces += 1
          when Sketchup::Group, Sketchup::ComponentInstance then groups += 1
          end
        end
        [faces, groups]
      end

      def r(v) = (v = v.round(1)) == v.to_i ? v.to_i : v
      def box_mm(b) = b && [b[0, 3].map { |v| r(v) }, b[3, 3].map { |v| r(v) }]

      def summary(model, nodes, params)
        top = nodes.select { |n| n.level.zero? }
        tags = nodes.select { |n| n.faces.positive? }.group_by { |n| Pick.worn(n.piece) }
        out = { 'pieces' => top.size, 'pieces_at_all_depths' => nodes.size, 'faces' => nodes.sum(&:faces),
                'box_mm' => box_mm(Pick.union(top.map(&:box))) }
        off = model.layers.to_h { |l| [l.name, !Pick.tag_on?(l)] }
        out['tags'] = model.layers.filter_map do |l|
          mine = tags[l.name]
          tops = top.count { |n| n.piece.tag == l.name }
          next if tops.zero? && mine.nil?

          { 'tag' => l.name, 'pieces' => tops, 'faces' => mine ? mine.sum(&:faces) : 0 }.merge(off[l.name] ? { 'hidden' => true } : {})
        end
        return out unless params['what'].nil? && params['inside'].nil?

        empty = model.layers.map(&:name) - out['tags'].map { |t| t['tag'] }
        out['tags_without_pieces'] = empty unless empty.empty?
        out.merge('materials' => model.materials.size, 'scenes' => model.pages.map(&:name), 'title' => model.title)
      end

      # Rows of the pieces down to +depth+ levels; siblings of one name and tag share a row.
      def items(nodes, depth)
        total = totals(nodes)
        shown = nodes.select { |n| n.level < depth }
        shown.group_by { |n| [n.piece.path, n.piece.tag] }.first(ITEMS_MAX).map do |(path, tag), list|
          row = { 'name' => path, 'tag' => tag }
          row['count'] = list.size if list.size > 1
          row['id'] = list[0].piece.entity.persistent_id if list.size == 1
          row['box_mm'] = box_mm(Pick.union(list.map(&:box)))
          row['size'] = (0..2).map { |i| r(list[0].box[i + 3] - list[0].box[i]) } if list.size > 1 && list[0].box
          row['faces'] = list.sum { |n| total[n][0] }
          inside = list.sum { |n| total[n][1] }
          row['pieces_inside'] = inside if inside.positive?
          solids = list.map(&:solid).compact
          row['solid'] = solids.all? unless solids.empty?
          mats = list.filter_map { |n| n.piece.entity.material&.name }.uniq
          row['material'] = mats.size == 1 ? mats[0] : mats.first(5) unless mats.empty?
          row['hidden'] = true if list.none? { |n| n.piece.shown }
          row
        end
      end

      # node => [faces, pieces] counting what is inside. Nodes come depth first.
      def totals(nodes)
        out = {}.compare_by_identity
        open = []
        nodes.each do |n|
          open.pop while !open.empty? && open.last.level >= n.level
          out[n] = [n.faces, 0]
          open.each { |up| out[up][0] += n.faces; out[up][1] += 1 }
          open << n
        end
        out
      end

      # The checks. Each gives rows {'piece' => ..., 'say' => ..., 'at' => [x, y, z]}.
      class Problems
        SAY = {
          'open_solids' => 'pieces that do not close (fine for surfaces; a problem for booleans, volumes and filled sections)',
          'empty' => 'groups with nothing in them',
          'duplicates' => 'pieces exactly on top of another of the same shape',
          'overlaps' => 'pieces that run into each other (volume shared, seen on a coarse grid)',
          'floating' => 'pieces that touch nothing that rests on something',
          'hidden' => 'tags or pieces switched off that hold something: images, measures and exports leave them out',
          'origin' => 'components standing at the origin: often a template figure or a piece nobody placed',
          'loose' => 'faces and edges outside any group: they merge with whatever touches them',
          'far' => 'pieces very far from the rest: check units or coordinates',
          'tiny' => 'pieces under 1 mm: check units (SketchUp works in inches; use 1000.mm)'
        }.freeze

        def initialize(model, nodes, whole:)
          @model = model
          @nodes = nodes
          @whole = whole
          @leaves = nodes.select { |n| n.faces.positive? && n.box && n.piece.shown }
          @soups = {}
          @objects = {}
          @around = nodes.to_h { |n| [n.piece.chain.map(&:entityID), n.box] }
          @notes = []
        end

        def list(checks)
          out = checks.filter_map do |kind|
            rows = send(kind)
            note = @notes.empty? ? nil : @notes.join('; ')
            @notes.clear
            next if rows.empty? && note.nil?

            row = { 'kind' => kind, 'count' => rows.size, 'what' => SAY[kind], 'where' => rows.first(ROWS_KEPT) }
            row['note'] = note if note
            row
          end
          clean = checks - out.map { |o| o['kind'] }
          { 'found' => out, 'clean' => clean }
        end

        private

        def label(n) = Pick.label(n.piece, n.box)
        def r(v) = Survey.r(v)
        def middle(b) = (0..2).map { |i| r((b[i] + b[i + 3]) / 2) }

        # One row per definition: a hundred copies of one open chair are one problem.
        def open_solids
          bad = @nodes.select { |n| n.solid == false && !flat?(n) }
          bad.group_by { |n| n.piece.defn.entityID }.values.map do |list|
            n = list[0]
            edges = n.piece.defn.entities.grep(Sketchup::Edge)
            kinds = edges.group_by { |e| [e.faces.size, 3].min }
            inner = n.groups.positive? ? ['has groups beside its own faces'] : []
            parts = { 1 => 'open edges', 3 => 'edges shared by 3 or more faces', 0 => 'edges without a face' }
                    .filter_map { |k, text| "#{kinds[k].size} #{text}" if kinds[k] } + inner
            first = (kinds[1] || kinds[3] || kinds[0])&.first
            row = { 'piece' => label(n), 'say' => parts.join(', ') }
            row['copies'] = list.size if list.size > 1
            row['at'] = SU.to_mm(first.start.position.transform(n.piece.tr)).map { |v| r(v) } if first
            row
          end
        end

        # A single sheet (a lawn, a pane) is not a broken solid.
        def flat?(n)
          b = n.piece.defn.bounds
          [b.width, b.height, b.depth].min.to_f < 0.001
        end

        def empty
          @nodes.select { |n| n.faces.zero? && n.groups.zero? && n.piece.defn.entities.length.zero? }
                .map { |n| { 'piece' => label(n), 'say' => "tag #{n.piece.tag}" } }
        end

        def duplicates
          groups = @leaves.group_by { |n| [n.faces, n.box.map { |v| (v * 2).round }] }.values.select { |l| l.size > 1 }
          groups.map do |list|
            @twins = (@twins || {}).merge(list.to_h { |n| [n.piece.chain.map(&:entityID), true] })
            { 'piece' => label(list[0]), 'say' => "#{list.size} in the same place: #{list.drop(1).map { |n| n.piece.path }.uniq.first(3).join(', ')}",
              'at' => middle(list[0].box) }
          end
        end

        # Between objects, not inside one: the parts of a chair may overlap as they like.
        def overlaps
          till = Clock.now_ms + OVERLAP_MS
          pairs = []
          Geometry.each_near_pair(@leaves.map(&:box), -DEEP_MM) do |i, j|
            a = @leaves[i]
            b = @leaves[j]
            next if home(a) == home(b)

            g = Geometry.box_gaps(a.box, b.box)
            pairs << [g[0] * g[1] * g[2], a, b]
          end
          found = {}
          seen = 0
          pairs.sort_by(&:first).each do |_, a, b|
            break if Clock.now_ms > till

            seen += 1
            hit = overlap(a, b) or next
            key = [home(a), home(b)].sort
            row = found[key] ||= { volume: 0.0, depth: 0.0, count: 0 }
            row[:count] += 1
            row[:volume] += hit[:volume_mm3]
            row.merge!(depth: hit[:depth], at: hit[:at], pair: [label(a), label(b)]) if hit[:depth] > row[:depth]
          end
          @notes << "looked at the #{seen} largest of #{pairs.size} pairs of boxes that cross (time limit); use what or inside to look closer" if seen < pairs.size
          found.values.sort_by { |f| -f[:volume] }.map do |f|
            row = { 'piece' => f[:pair][0], 'with' => f[:pair][1], 'say' => "#{r(f[:depth])} mm deep, #{(f[:volume] / 1e6).round(2)} litres", 'at' => f[:at].map { |v| r(v) } }
            row['pairs'] = f[:count] if f[:count] > 1
            row
          end
        end

        def home(n) = object(n) ? n.piece.names[0..-2].join('/') : n.piece.path

        def soup(n)
          n.faces > PIECE_TRIANGLES / 2 ? nil : Pick.own_triangles(n.piece, @soups)
        end

        def overlap(a, b)
          return nil if @twins&.key?(a.piece.chain.map(&:entityID)) && a.faces == b.faces

          one = soup(a)
          two = soup(b)
          return nil unless one && two

          hit = Geometry.soup_overlap(one, two, a.box, b.box, deep: DEEP_MM)
          hit && hit[:depth] >= DEEP_MM ? hit : nil
        end

        # Islands of pieces that touch; the largest is the building. Another one floats when it neither rests on
        # something nor stands as low as the building does. Loose parts of an object that rests (leaves of a tree)
        # are left alone unless the agent looks into that object.
        def floating
          return [] if @leaves.size < 2

          till = Clock.now_ms + FLOAT_MS
          islands = Geometry::Islands.new(@leaves.size)
          done = true
          Geometry.each_near_pair(@leaves.map(&:box), TOUCH_MM) do |i, j|
            next if islands.same?(i, j)

            done &&= Clock.now_ms < till
            islands.join(i, j) if !done || touch?(i, j)
          end
          @notes << 'half done (time limit): some pieces in the air may be missing here; use what or inside to look closer' unless done
          groups = islands.groups
          main = groups.max_by { |g| Pick.union(g.map { |i| @leaves[i].box }).then { |b| (b[3] - b[0]) * (b[4] - b[1]) * ((b[5] - b[2]) + 1) } }
          foot = main.map { |i| @leaves[i].box[2] }.min
          resting = main.filter_map { |i| object(@leaves[i]) }.to_h { |o| [o, true] }
          resting.delete(nil)
          held = ->(g) { g.any? { |i| resting[object(@leaves[i])] } }
          found = (groups - [main]).reject(&held).filter_map do |g|
            row = afloat(g, foot)
            g.each { |i| resting[object(@leaves[i])] = true if object(@leaves[i]) } unless row
            row && row.merge(group: g, object: object(@leaves[g[0]]))
          end
          # an object is in the air as a whole or not at all: its loose parts (a back, a string) follow the part that rests
          whole = found.reject { |f| held.call(f[:group]) }.group_by { |f| f[:object] || f[:group] }.values.map { |l| l.min_by { |f| f[:gap] } }
          air = found.flat_map { |f| f[:group] }.to_h { |i| [i, true] }
          near, far = whole.partition { |f| f[:gap] <= NEARLY_MM || beside?(f[:group], air) }
          unless near.empty?
            names = near.map { |f| Pick.holder(@leaves[f[:group][0]].piece) }.tally.map { |n, c| c > 1 ? "#{n} x#{c}" : n }
            @notes << "#{near.size} more hang within #{NEARLY_MM.round} mm of what would hold them (handles, casters, feet), not listed here: in " \
                      "#{names.first(12).join(', ')}#{" and #{names.size - 12} more" if names.size > 12}"
          end
          far.sort_by { |f| -f[:gap] }.map { |f| f[:row] }
        end

        # A small piece close to the side of one that is not in the air itself.
        def beside?(group, air)
          b = Pick.union(group.map { |i| @leaves[i].box })
          return false if (0..2).any? { |i| b[i + 3] - b[i] > SMALL_MM }

          @leaves.each_with_index.any? do |o, i|
            !air[i] && Geometry.boxes_touch?(o.box, b, NEARLY_MM) && sides(o).any? { |f| Geometry.boxes_touch?(f, b, NEARLY_MM) }
          end
        end

        # The object a piece is a part of: the group around it, when that is no larger than one.
        def object(n)
          chain = n.piece.chain[0..-2].map(&:entityID)
          return nil if chain.empty?

          @objects.fetch(chain) do
            b = @around[chain]
            @objects[chain] = b && (b[3] - b[0]) < OBJECT_MM && (b[4] - b[1]) < OBJECT_MM ? chain : nil
          end
        end

        def touch?(i, j)
          a = @leaves[i]
          b = @leaves[j]
          small, big = a.faces <= b.faces ? [a, b] : [b, a]
          sides(big).any? { |f| Geometry.boxes_touch?(f, small.box, TOUCH_MM) }
        end

        # A box per face: those of a wall are thin, so what stands inside a room does not touch them.
        def sides(n)
          (@sides ||= {})[n.piece.chain.map(&:entityID)] ||=
            begin
              m = n.piece.tr.to_a
              n.piece.defn.entities.grep(Sketchup::Face).map { |f| (b = f.bounds) && Pick.turned_box(b.min.to_a, b.max.to_a, m) }
            end
        end

        def afloat(group, foot)
          low = group.map { |i| @leaves[i] }.min_by { |n| n.box[2] }
          b = low.box
          return nil if b[2] <= foot + GROUND_MM

          mine = group.to_h { |i| [@leaves[i].piece.chain.map(&:entityID), true] }
          c = [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2]
          drop = below(c, b[2], mine)
          return nil if drop && drop[0] <= TOUCH_MM
          return nil if within?(low, group)

          names = group.map { |i| object(@leaves[i]) ? home(@leaves[i]) : label(@leaves[i]) }.uniq
          say = drop ? "#{r(drop[0])} mm over #{drop[1]}" : 'nothing under it'
          { gap: drop ? drop[0] : 1e9, row: { 'piece' => names.first(3).join(', '), 'say' => say, 'at' => [r(c[0]), r(c[1]), r(b[2])] } }
        end

        # [mm, name] of what is under a point, its own group left out.
        def below(c, z, mine)
          from = SU.pt([c[0], c[1], z + 1.0])
          start = from
          100.times do
            hit, chain = @model.raytest([start, Geom::Vector3d.new(0, 0, -1)], true)
            return nil unless hit

            pieces = chain.select { |e| Pick.piece?(e) }
            return [SU.mm(from.distance(hit)) - 1.0, pieces.map { |e| Pick.title(e) }.join('/')] unless mine[pieces.map(&:entityID)]

            start = hit.offset(Geom::Vector3d.new(0, 0, -1), 0.0005)
          end
          nil
        end

        # Sunk in another piece (a bar in concrete, a basin in its counter).
        def within?(n, group)
          own = group.to_h { |i| [i, true] }
          c = (0..2).map { |i| (n.box[i] + n.box[i + 3]) / 2 }
          @leaves.each_with_index.any? do |o, i|
            next false if own[i] || !Geometry.boxes_touch?(o.box, c + c)

            s = soup(o) and (Geometry.column([c[0] + 0.13, c[1] + 0.17, o.box[2] - 10], s) || []).any? { |a, b| c[2].between?(o.box[2] - 10 + a, o.box[2] - 10 + b) }
          end
        end

        def hidden
          rows = @nodes.reject { |n| n.piece.shown }.select { |n| n.level.zero? || Pick.visible?(n.piece.chain[-2]) }
          rows.group_by { |n| n.piece.entity.hidden? ? [:self, n.piece.path] : [:tag, n.piece.tag] }.map do |(why, what), list|
            why == :tag ? { 'piece' => "tag #{what}", 'say' => "switched off, holds #{list.size} pieces (#{list.map { |n| n.piece.name }.uniq.first(3).join(', ')})" }
                        : { 'piece' => what, 'say' => "hidden#{" x#{list.size}" if list.size > 1}" }
          end
        end

        def origin
          figures = SU.stray_figures(@model).to_h { |e| [e.entityID, true] }
          @nodes.select { |n| n.level.zero? && n.piece.depth == 1 && n.piece.entity.is_a?(Sketchup::ComponentInstance) && n.box }.filter_map do |n|
            at = SU.to_mm(n.piece.entity.transformation.origin)
            next unless figures[n.piece.entity.entityID] || (at.all? { |v| v.abs < ORIGIN_MM } && n.box[0, 3].all? { |v| v.abs < 1000 })

            { 'piece' => n.piece.path, 'say' => figures[n.piece.entity.entityID] ? 'person-sized, most likely the scale figure of a template' : 'placed at 0, 0, 0',
              'at' => middle(n.box) }
          end
        end

        def loose
          return [] unless @whole

          edges = @model.entities.grep(Sketchup::Edge).size
          faces = @model.entities.grep(Sketchup::Face).size
          return [] if edges.zero? && faces.zero?

          [{ 'piece' => '(top level)', 'say' => "#{faces} faces, #{edges} edges", 'at' => middle(Pick.loose_box(@model) || ([0] * 6)) }]
        end

        def far
          tops = @nodes.select { |n| n.level.zero? && n.box }
          return [] if tops.size < 3

          mid = (0..2).map { |i| tops.map { |n| (n.box[i] + n.box[i + 3]) / 2 }.sort[tops.size / 2] }
          away = ->(n) { Math.sqrt((0..2).sum { |i| (((n.box[i] + n.box[i + 3]) / 2) - mid[i])**2 }) }
          usual = [tops.map { |n| away.(n) }.sort[tops.size * 3 / 4], 5000.0].max
          tops.select { |n| away.(n) > FAR_FACTOR * usual }.map { |n| { 'piece' => n.piece.path, 'say' => "#{r(away.(n) / 1000)} m from the middle of the rest", 'at' => middle(n.box) } }
        end

        def tiny
          @leaves.select { |n| (0..2).all? { |i| n.box[i + 3] - n.box[i] < TINY_MM } }.map { |n| { 'piece' => label(n), 'say' => 'smaller than 1 mm', 'at' => middle(n.box) } }
        end
      end
    end
  end
end
