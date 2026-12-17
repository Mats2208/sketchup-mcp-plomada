# frozen_string_literal: true

require_relative 'pick'
require_relative '../geometry'
require_relative '../clock'

module Plomada
  module SU
    # measure: distances, clear spaces, passages, what a line goes through and
    # sizes, on whatever geometry is there. Hidden pieces do not count.
    module Measure
      KINDS = %w[between at passage along size].freeze
      KEYS = (KINDS + %w[name of ignore reach heights]).freeze
      MAX = 40
      REACH_MM = 50_000.0
      HEIGHTS = [50.0, 2000.0].freeze # mm over the floor a passage is looked at
      HEIGHT_STEP = 150.0
      TURN = 15 # degrees between the directions tried
      TRIANGLES = 40_000
      LISTED = 12
      FACES = 16 # largest triangles looked under for the thickness

      module_function

      def run(model, params)
        items = params['items']
        raise InvalidParams, "items must be a list of 1 to #{MAX} measurements" unless items.is_a?(Array) && items.size.between?(1, MAX)

        cache = {}
        rows = items.each_with_index.map do |m, i|
          one(model, m, "items[#{i}]", cache)
        rescue InvalidParams => e
          raise if items.size == 1

          { 'name' => m.is_a?(Hash) ? m['name'] : nil, 'error' => e.message }.compact # the others are still worth having
        end
        out = { 'unit' => 'mm', 'measures' => rows }
        out['note'] = 'a section plane is active in the model: what it hides may not be measured' if model.entities.active_section_plane
        out
      end

      def one(model, m, path, cache)
        raise InvalidParams, "#{path} must be an object, got #{m.inspect[0, 60]}" unless m.is_a?(Hash)

        kind = KINDS.select { |k| m.key?(k) }
        raise InvalidParams, "#{path} must have exactly one of #{KINDS.join(', ')}" unless kind.size == 1

        bad = m.keys - KEYS
        raise InvalidParams, "#{path} takes #{KEYS.join(', ')}; not #{bad.join(', ')}" unless bad.empty?

        filter = cache[[m['of'], m['ignore']]] ||= Filter.new(model, m, path, cache)
        got = case kind[0]
              when 'between' then between(model, m['between'], "#{path}.between", cache)
              when 'at' then at(model, Look.point(m['at'], "#{path}.at"), filter, reach(m, path))
              when 'passage' then passage(model, m, path, filter)
              when 'along' then along(model, m['along'], "#{path}.along", filter, cache)
              else size(model, m['size'], "#{path}.size", cache)
              end
        (m['name'] ? { 'name' => m['name'].to_s } : {}).merge(got)
      end

      def reach(m, path) = m['reach'].nil? ? REACH_MM : Plan.positive(m['reach'], "#{path}.reach", 1_000_000.0)
      def r(v) = (v = v.round(1)) == v.to_i ? v.to_i : v
      def pt(p) = p.map { |v| r(v) }

      # Which pieces count: all, only +of+, or all but +ignore+.
      class Filter
        def initialize(model, m, path, cache)
          @model = model
          @cache = cache
          @of = m['of'] && ids(Pick.find(model, m['of'], "#{path}.of"))
          @ignore = m['ignore'] && ids(Pick.find(model, m['ignore'], "#{path}.ignore"))
        end

        def all? = @of.nil? && @ignore.nil?

        def take?(chain)
          keys = chain.map(&:entityID)
          (@of.nil? || match?(@of, keys)) && (@ignore.nil? || !match?(@ignore, keys))
        end

        # [box, piece] of every piece that counts and has faces of its own.
        def leaves
          @leaves ||= [].tap do |out|
            Pick.walk(Pick.top(@model)) do |p|
              next false unless p.shown && (box = Pick.box(p))

              out << [box, p] if take?(p.chain) && p.defn.entities.any?(Sketchup::Face)
              true
            end
          end
        end

        # The first face met. Not raytest: where a frame and a wall share a plane it gives only one of the two.
        def first_hit(origin, dir, reach)
          best = nil
          leaves.each do |box, p|
            near = Geometry.ray_box(origin, dir, box)
            next if near.nil? || near > (best ? best[0] : reach)

            Pick.own_triangles(p, @cache).each do |t|
              d = Geometry.ray_triangle(origin, dir, t)
              best = [d, p] if d && d > 0.001 && d <= reach && (best.nil? || d < best[0])
            end
          end
          best && [best[0], Geometry.along3(origin, dir, best[0]), best[1].path]
        end

        private

        def ids(pieces) = pieces.map { |p| p.chain.map(&:entityID) }.group_by(&:last)

        # The piece itself or anything inside it, in that very copy of its component.
        def match?(table, keys)
          keys.each_index.any? { |i| table[keys[i]]&.any? { |chain| chain == keys[0..i] } }
        end
      end

      # [distance mm, point mm, path of names] of the first thing a ray meets. dir is a unit vector.
      def ray(model, origin, dir, filter, reach)
        return filter.first_hit(origin, dir, reach) unless filter.all?

        from = SU.pt(origin)
        hit, chain = model.raytest([from, Geom::Vector3d.new(*dir)], true)
        return nil if hit.nil? || (d = SU.mm(from.distance(hit))) > reach

        [d, SU.to_mm(hit), chain.select { |e| Pick.piece?(e) }.map { |e| Pick.title(e) }.join('/')]
      end

      # Free space around a point along x, y and z.
      def at(model, p, filter, reach)
        out = { 'at' => pt(p) }
        { 'x' => [1, 0, 0], 'y' => [0, 1, 0], 'z' => [0, 0, 1] }.each do |axis, d|
          i = 'xyz'.index(axis)
          low = ray(model, p, d.map(&:-@), filter, reach)
          high = ray(model, p, d, filter, reach)
          row = { 'clear' => low && high ? r(low[0] + high[0]) : nil }
          row['from'] = low ? [r(low[1][i]), name(low[2])] : "open past #{r(reach)}"
          row['to'] = high ? [r(high[1][i]), name(high[2])] : "open past #{r(reach)}"
          out[axis] = row
        end
        out
      end

      def name(path) = path.empty? ? '(loose geometry)' : path

      # The narrowest way through at a point: level lines at every TURN degrees and several heights.
      def passage(model, m, path, filter)
        p = Look.point(m['passage'], "#{path}.passage")
        lo, hi = heights(m['heights'], "#{path}.heights")
        far = reach(m, path)
        floor = ray(model, p, [0, 0, -1], filter, far)
        z0 = floor ? floor[1][2] : p[2]
        over = ray(model, p, [0, 0, 1], filter, far)
        levels = [*(0..((hi - lo) / HEIGHT_STEP).floor).map { |i| lo + (i * HEIGHT_STEP) }, hi].uniq
        levels.select! { |h| over.nil? || z0 + h < over[1][2] }
        best = nil
        levels.each do |h|
          (0...180).step(TURN) do |deg|
            a = deg * Math::PI / 180.0
            o = [p[0], p[1], z0 + h]
            one = ray(model, o, [Math.cos(a), Math.sin(a), 0], filter, far) or next
            two = ray(model, o, [-Math.cos(a), -Math.sin(a), 0], filter, far) or next
            best = [one[0] + two[0], deg, h, one, two] if best.nil? || one[0] + two[0] < best[0] - 0.05
          end
        end
        out = { 'passage' => pt(p) }
        out['floor'] = floor ? { 'z' => r(z0), 'on' => name(floor[2]) } : 'nothing below: heights are from the point itself'
        out['headroom'] = over ? r(over[1][2] - z0) : nil
        out['under'] = name(over[2]) if over
        return out.merge('width' => nil, 'say' => 'open: no line through the point is closed on both sides') unless best

        out.merge('width' => r(best[0]), 'across_deg' => best[1], 'height' => r(best[2]),
                  'limits' => [best[3], best[4]].map { |h| { 'at' => pt(h[1]), 'piece' => name(h[2]) } })
      end

      def heights(value, path)
        return HEIGHTS if value.nil?

        ok = value.is_a?(Array) && value.size == 2 && value.all?(Numeric) && value[0] >= 0 && value[1] > value[0] && value[1] <= 10_000
        raise InvalidParams, "#{path} must be [low, high] in mm over the floor, got #{value.inspect[0, 60]}" unless ok

        value.map(&:to_f)
      end

      # What a straight line goes through, in order: solids with their thickness and the air between them.
      def along(model, value, path, filter, cache)
        raise InvalidParams, "#{path} must be two points [[x, y, z], [x, y, z]] in mm" unless value.is_a?(Array) && value.size == 2

        a, b = value.each_with_index.map { |p, i| Look.point(p, "#{path}[#{i}]") }
        d = Geometry.sub3(b, a)
        len = Math.sqrt(Geometry.dot3(d, d))
        dir = Geometry.shot_unit(d)
        # a hair aside, so the line does not run along an edge or a diagonal of a face
        side = Geometry.shot_unit(Geometry.cross3(dir, dir[2].abs > 0.9 ? [1.0, 0.31, 0.0] : [0.0, 0.31, 1.0]))
        o = Geometry.along3(a, side, 0.017)
        span = (0..2).map { |i| [a[i], b[i]].min } + (0..2).map { |i| [a[i], b[i]].max }
        inside = []
        open = []
        Pick.walk(Pick.top(model)) do |p|
          box = p.shown ? Pick.box(p) : nil
          next false unless box && Geometry.boxes_touch?(box, span, 1.0)
          next true unless filter.take?(p.chain)

          soup = Pick.own_triangles(p, cache)
          next true if soup.empty?

          spans = Geometry.inside_spans(o, dir, len, soup)
          spans ? inside.concat(spans.map { |f, t| [f, t, p.path] }) : open << p.path
          true
        end
        inside.sort_by!(&:first)
        rows = []
        reached = 0.0
        inside.each do |f, t, name|
          rows << { 'air' => r(f - reached) } if f - reached > 0.05
          rows << { 'piece' => name, 'thick' => r(t - f), 'from' => pt(Geometry.along3(a, dir, f)), 'to' => pt(Geometry.along3(a, dir, t)) }
          rows.last['inside_previous'] = true if f < reached - 0.5
          reached = [reached, t].max
        end
        rows << { 'air' => r(len - reached) } if len - reached > 0.05
        out = { 'along' => [pt(a), pt(b)], 'length' => r(len), 'crosses' => rows }
        out['not_closed'] = open.uniq.first(LISTED) unless open.empty?
        out
      end

      # Two pieces, or a piece and a point, or two points.
      def between(model, value, path, cache)
        raise InvalidParams, "#{path} must hold two things: a piece or a point [x, y, z] each" unless value.is_a?(Array) && value.size == 2

        ends = value.each_with_index.map do |v, i|
          next { point: Look.point(v, "#{path}[#{i}]") } if v.is_a?(Array) && v.all?(Numeric)

          { pieces: Pick.find(model, v, "#{path}[#{i}]") }
        end
        boxes = ends.map { |e| e[:point] ? e[:point] + e[:point] : Pick.union(e[:pieces].map { |p| Pick.box(p) }) }
        raise InvalidParams, "#{path}: one of them is empty" if boxes.any?(&:nil?)

        soups = ends.map { |e| e[:point] ? [[e[:point]] * 3] : soup(e[:pieces], cache) }
        near = soups.all? && Geometry.soup_distance(*soups, till: Clock.now_ms + 4000)
        gaps = Geometry.box_gaps(*boxes)
        out = { 'between' => ends.map { |e| e[:point] ? pt(e[:point]) : label(e[:pieces]) } }
        if near
          out['distance'] = r(near[:distance])
          out['say'] = 'the least found in the time allowed; it may be smaller' unless near[:exact]
          out['points'] = [pt(near[:from]), pt(near[:to])]
        else
          out['distance'] = nil
          out['say'] = 'too many faces for the exact distance: only the boxes were compared; name smaller pieces'
        end
        out['box_gap'] = { 'x' => r(gaps[0]), 'y' => r(gaps[1]), 'z' => r(gaps[2]) } # negative: they overlap on that axis
        out
      end

      def label(pieces) = pieces.size == 1 ? pieces[0].path : "#{pieces.size} pieces (#{pieces.first(3).map(&:path).join(', ')}#{', ...' if pieces.size > 3})"

      def soup(pieces, cache)
        out = []
        pieces.each do |p|
          got = Pick.triangles(p, TRIANGLES - out.size, cache: cache) or return nil
          out.concat(got)
        end
        out
      end

      # Box, faces, area, volume and thickness of each piece.
      def size(model, value, path, cache)
        pieces = Pick.find(model, value, path)
        rows = pieces.first(LISTED).map { |p| size_row(p, cache) }
        out = { 'size' => rows.size == 1 ? rows[0] : rows }
        if pieces.size > 1
          out['count'] = pieces.size
          out['all'] = box_row(Pick.union(pieces.map { |p| Pick.box(p) }))
        end
        out
      end

      def box_row(b) = { 'min' => pt(b[0, 3]), 'max' => pt(b[3, 3]), 'size' => pt((0..2).map { |i| b[i + 3] - b[i] }) }

      def size_row(piece, cache)
        soup = Pick.triangles(piece, TRIANGLES, cache: cache)
        box = soup.nil? || soup.empty? ? Pick.box(piece) : Pick.union(soup.map { |t| Geometry.tri_box(t) })
        out = { 'piece' => piece.path, 'tag' => piece.tag }
        return out.merge('empty' => true) unless box

        out.merge!(box_row(box))
        area, volume, open = amounts(piece, cache)
        out['area_m2'] = (area / 1e6).round(3)
        out['volume_m3'] = (volume / 1e9).round(4) if volume.positive?
        out['not_closed'] = open.first(5) unless open.empty?
        thick = soup && soup.any? ? thickness(soup) : nil
        out['thickness'] = r(thick) if thick
        out
      end

      # [area mm2, volume mm3 of the closed parts, paths of the parts that are not closed].
      def amounts(piece, cache)
        area = 0.0
        volume = 0.0
        open = []
        Pick.walk([piece]) do |p|
          next false if !p.shown && !p.equal?(piece)

          soup = Pick.own_triangles(p, cache)
          next true if soup.empty?

          six = 0.0
          soup.each do |t|
            n = Geometry.cross3(Geometry.sub3(t[1], t[0]), Geometry.sub3(t[2], t[0]))
            area += Math.sqrt(Geometry.dot3(n, n)) / 2
            six += Geometry.dot3(t[0], n)
          end
          p.entity.manifold? ? volume += six.abs / 6 : open << p.path
          true
        end
        [area, volume, open.uniq]
      end

      # The least thickness under the largest faces of the piece.
      def thickness(soup)
        ranked = soup.map { |t| [t, Geometry.cross3(Geometry.sub3(t[1], t[0]), Geometry.sub3(t[2], t[0]))] }.max_by(FACES) { |_, n| Geometry.dot3(n, n) }
        ranked.filter_map do |t, n|
          next if Geometry.dot3(n, n) < 1e-6

          n = Geometry.shot_unit(n)
          o = (0..2).map { |i| (t[0][i] * 0.36) + (t[1][i] * 0.33) + (t[2][i] * 0.31) }
          hits = soup.filter_map { |u| Geometry.ray_triangle(o, n, u) }.reject { |h| h.abs < 0.01 }.sort
          ahead, behind = hits.uniq { |h| h.round(2) }.partition(&:positive?)
          inward = ahead.size.odd? ? ahead : behind.map(&:-@).reverse
          inward.size.odd? ? inward.first : nil
        end.min
      end
    end
  end
end
