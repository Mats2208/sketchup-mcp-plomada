# frozen_string_literal: true

require_relative 'railings'
require_relative 'stairs'

module Plomada
  # Railings that climb: along a path with a height at each vertex, and the two sides of a stair as such paths. Same
  # parts as the level ones of railings.rb. Every piece is closed; a quad that does not lie in one plane (a mitre
  # between two slopes) is given as two triangles.
  module Geometry
    module_function

    RAIL_INSET_MM = 50.0     # a stair's railing stands this far inside its edge
    RAIL_LIFT_MAX = 1.5      # how much a steep stretch may thicken the handrail in height
    BOTTOM_RAIL_MM = 100.0   # the lower rail of the bars, over the line

    # {'left' => [[x, y, z], ...], 'right' => ...} seen going up: the line of the nosings on each side of the stair,
    # level over a landing. From the first nosing to the edge of the floor above.
    def stair_sides(stair, inset: RAIL_INSET_MM)
      h = stair['width'] / 2.0
      g = stair['going'].to_f
      r = stair['riser_height'].to_f
      n = stair['risers'].to_i
      e = h - inset
      if stair['kind'] == 'straight'
        turn = [[0.0, e, r], [(n - 1) * g, e, n * r]]
        other = turn.map { |x, y, z| [x, -y, z] }
      else
        first = (n + 1) / 2
        second = n - first
        edge = (first - 1) * g
        land = first * r
        w = stair['width'].to_f
        link = [g / 2, 150.0].min # the inner rail turns this far into the landing
        half = (1.0 - (link / g)) * r
        if stair['kind'] == 'l'
          turn = [[0.0, e, r], [edge, e, land], [edge + inset, e, land + ((1.0 - (inset / g)) * r)],
                  [edge + inset, h + ((second - 1) * g), land + (second * r)]]
          other = [[0.0, -e, r], [edge, -e, land], [edge + w - inset, -e, land], [edge + w - inset, h - g, land],
                   [edge + w - inset, h + ((second - 1) * g), land + (second * r)]]
        else
          turn = [[0.0, e, r], [edge, e, land], [edge + link, e, land], [edge + link, h + inset, land + half],
                  [edge - ((second - 1) * g), h + inset, land + (second * r)]]
          other = [[0.0, -e, r], [edge, -e, land], [edge + w - inset, -e, land], [edge + w - inset, (3 * h) - inset, land],
                   [edge + g, (3 * h) - inset, land], [edge - ((second - 1) * g), (3 * h) - inset, land + (second * r)]]
        end
      end
      mine, theirs = stair['turn'] == 'right' ? %w[right left] : %w[left right]
      { mine => turn, theirs => other }.transform_values do |line|
        line = line.each_with_object([]) { |p, out| out << p if out.empty? || dist(out[-1], p) > 1.0 }
        line.map { |x, y, z| stair_to_world(stair, [x, y]) + [z] }
      end
    end

    # The parts of a railing on +line+ ([[x, y, z], ...]): style bars, glass or solid, +height+ over the line. What
    # stands on the steps goes +foot+ mm below it.
    def climbing_railing(line, style, height, rail: true, foot: 0.0, config: CONFIG)
      case style
      when 'glass' then climbing_glass(line, height, rail, config)
      when 'bars' then climbing_bars(line, height, foot, config)
      else
        t = config[:railing_solid_mm] / 2.0
        [{ name: 'parapeto', material: 'MAT_revoque_blanco', faces: climbing_ribbon(line, t, -t, -foot, height) }]
      end
    end

    def climbing_glass(line, height, rail, config)
      t = config[:railing_glass_mm] / 2.0
      high = rail ? config[:railing_rail_mm] : 0.0
      plan = line.map { |p| p[0, 2] }
      left = offset_polyline(plan, t)
      right = offset_polyline(plan, -t)
      parts = []
      line.each_cons(2).with_index do |(a, b), i|
        count = [(dist(a, b) / config[:railing_panel_max_mm] - 1e-9).ceil, 1].max
        count.times do |k|
          ends = [k, k + 1].map do |m|
            f = m.to_f / count
            [lerp2(left[i], left[i + 1], f), lerp2(right[i], right[i + 1], f), a[2] + ((b[2] - a[2]) * f)]
          end
          parts << { name: "vidrio_#{parts.size + 1}", material: 'MAT_vidrio', faces: climbing_solid(ends, 0.0, height - high) }
        end
      end
      if rail
        h = config[:railing_rail_mm] / 2.0
        parts << { name: 'baranda_sup', material: 'MAT_aluminio', faces: climbing_ribbon(line, h, -h, height - high, height) }
      end
      parts
    end

    def climbing_bars(line, height, foot, config)
      sides = config[:railing_round_sides]
      post_r = config[:railing_post_diameter_mm] / 2.0
      rail_r = config[:railing_handrail_diameter_mm] / 2.0
      bal_r = config[:railing_baluster_diameter_mm] / 2.0
      plan = line.map { |p| p[0, 2] }
      top = height - rail_r
      total = polyline_length(plan, false)
      posts = stations_along(plan, config[:railing_post_spacing_mm]).size
      step = total / (posts - 1)
      round = lambda do |name, s, radius, n, z0, z1|
        z = height_along(line, s)
        { name: name, material: 'MAT_aluminio', faces: cylinder_faces(point_at_length(plan, s, false), radius, n, z + z0, z + z1) }
      end
      parts = (0...posts).map { |k| round.call("poste_#{k + 1}", (step * k).clamp(0.0, total), post_r, sides, -foot, top) }
      parts << { name: 'pasamanos', material: 'MAT_aluminio', faces: climbing_tube(line, rail_r, top, sides) }
      parts << { name: 'baranda_inf', material: 'MAT_aluminio', faces: climbing_tube(line, bal_r * 1.5, BOTTOM_RAIL_MM, 8) }
      gap = config[:railing_baluster_gap_mm]
      clear = step - (2 * post_r)
      n = [((clear - gap) / (gap + (2 * bal_r)) - 1e-9).ceil, 0].max
      (posts - 1).times do |k|
        n.times do |m|
          s = (step * k) + post_r + ((clear - (n * 2 * bal_r)) / (n + 1) * (m + 1)) + (bal_r * ((2 * m) + 1))
          parts << round.call("barrote_#{(k * n) + m + 1}", s, bal_r, 8, BOTTOM_RAIL_MM, top)
        end
      end
      parts
    end

    # The height of the line at length +s+ of its plan.
    def height_along(line, s)
      line.each_cons(2) do |a, b|
        len = dist(a, b)
        return a[2] + ((b[2] - a[2]) * (s / len).clamp(0.0, 1.0)) if s <= len + 1e-9

        s -= len
      end
      line[-1][2]
    end

    # The closed solid between the line moved +left+ and +right+ in plan, from lo to hi over it.
    def climbing_ribbon(line, left, right, lo, hi)
      plan = line.map { |p| p[0, 2] }
      l = offset_polyline(plan, left)
      r = offset_polyline(plan, right)
      climbing_solid(line.each_index.map { |i| [l[i], r[i], line[i][2]] }, lo, hi)
    end

    # sections: [[left point, right point, z], ...] along the way.
    def climbing_solid(sections, lo, hi)
      rings = sections.map { |l, r, z| [[*r, z + lo], [*l, z + lo], [*l, z + hi], [*r, z + hi]] }
      skin(rings)
    end

    def climbing_tube(line, radius, lift, sides)
      plan = line.map { |p| p[0, 2] }
      slopes = line.each_cons(2).map { |a, b| (b[2] - a[2]) / dist(a, b) }
      across = offset_polyline(plan, 1.0)
      rings = line.each_with_index.map do |p, i|
        slope = [slopes[[i - 1, 0].max], slopes[[i, slopes.size - 1].min]].map(&:abs).max
        tall = radius * [Math.sqrt(1.0 + (slope * slope)), RAIL_LIFT_MAX].min
        m = sub(across[i], plan[i])
        (0...sides).map do |k|
          a = 2.0 * Math::PI * k / sides
          side = -radius * Math.cos(a)
          [p[0] + (m[0] * side), p[1] + (m[1] * side), p[2] + lift + (tall * Math.sin(a))]
        end
      end
      skin(rings)
    end

    # The closed skin over equal rings, each counter-clockwise seen from the end it goes to... turned when it is not.
    def skin(rings)
      faces = [rings[0].reverse, rings[-1]]
      rings.each_cons(2) do |a, b|
        a.each_index do |k|
          j = (k + 1) % a.size
          faces.concat(flat_pieces([a[k], a[j], b[j], b[k]]))
        end
      end
      loops_volume(faces).negative? ? faces.map(&:reverse) : faces
    end

    def flat_pieces(quad)
      n = unit3(newell(quad))
      d = quad.map { |p| dot3(sub3(p, quad[0]), n) }
      d.map(&:abs).max < 0.01 ? [quad] : [[quad[0], quad[1], quad[2]], [quad[0], quad[2], quad[3]]]
    end
  end
end
