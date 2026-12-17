# frozen_string_literal: true

require_relative 'core'
require_relative '../clock'

module Plomada
  # Triangle soup arithmetic for the feedback tools: how far two pieces are,
  # how deep they run into each other, what a line crosses, which pieces touch
  # nothing. A triangle is three [x, y, z]; a box [x0, y0, z0, x1, y1, z1].
  # Plain mm, no SketchUp, no plan.
  module Geometry
    module_function

    def tri_box(t)
      x = t.map { |p| p[0] }
      y = t.map { |p| p[1] }
      z = t.map { |p| p[2] }
      [x.min, y.min, z.min, x.max, y.max, z.max]
    end

    def boxes_touch?(a, b, tol = 0.0)
      a[0] <= b[3] + tol && b[0] <= a[3] + tol && a[1] <= b[4] + tol && b[1] <= a[4] + tol && a[2] <= b[5] + tol && b[2] <= a[5] + tol
    end

    # Gap between two boxes per axis; negative: how much they overlap there.
    def box_gaps(a, b) = (0..2).map { |i| [b[i] - a[i + 3], a[i] - b[i + 3]].max }

    def box_distance2(a, b) = box_gaps(a, b).sum { |g| g.positive? ? g * g : 0.0 }

    # --- distance ------------------------------------------------------------------------

    def along3(a, d, t) = [a[0] + (d[0] * t), a[1] + (d[1] * t), a[2] + (d[2] * t)]

    # The nearest point of a triangle to p (Ericson, Real-Time Collision Detection 5.1.5).
    def nearest_on_triangle(p, t)
      a, b, c = t
      ab = sub3(b, a)
      ac = sub3(c, a)
      ap = sub3(p, a)
      d1 = dot3(ab, ap)
      d2 = dot3(ac, ap)
      return a if d1 <= 0 && d2 <= 0

      bp = sub3(p, b)
      d3 = dot3(ab, bp)
      d4 = dot3(ac, bp)
      return b if d3 >= 0 && d4 <= d3

      vc = (d1 * d4) - (d3 * d2)
      return along3(a, ab, d1 / (d1 - d3)) if vc <= 0 && d1 >= 0 && d3 <= 0 && d1 != d3

      cp = sub3(p, c)
      d5 = dot3(ab, cp)
      d6 = dot3(ac, cp)
      return c if d6 >= 0 && d5 <= d6

      vb = (d5 * d2) - (d1 * d6)
      return along3(a, ac, d2 / (d2 - d6)) if vb <= 0 && d2 >= 0 && d6 <= 0 && d2 != d6

      va = (d3 * d6) - (d5 * d4)
      return along3(b, sub3(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6))) if va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0 && (d4 - d3) + (d5 - d6) != 0

      k = va + vb + vc
      return a if k.abs < 1e-12

      along3(along3(a, ab, vb / k), ac, vc / k)
    end

    # Nearest points of two segments.
    def nearest_on_segments(p1, q1, p2, q2)
      d1 = sub3(q1, p1)
      d2 = sub3(q2, p2)
      r = sub3(p1, p2)
      a = dot3(d1, d1)
      e = dot3(d2, d2)
      f = dot3(d2, r)
      c = dot3(d1, r)
      b = dot3(d1, d2)
      den = (a * e) - (b * b)
      return [p1, p2] if a < 1e-12 || e < 1e-12

      s = den.abs > 1e-9 ? (((b * f) - (c * e)) / den).clamp(0.0, 1.0) : 0.0
      t = ((b * s) + f) / e
      if t.negative?
        t = 0.0
        s = (-c / a).clamp(0.0, 1.0)
      elsif t > 1
        t = 1.0
        s = ((b - c) / a).clamp(0.0, 1.0)
      end
      [along3(p1, d1, s), along3(p2, d2, t)]
    end

    PAIRS = 6_000_000 # box comparisons allowed

    # {distance:, from:, to:, exact:} between two triangle lists, or nil when they are too many. Only triangles no
    # farther than a first guess are compared, nearest boxes first. exact false: it ran out of time (+till+, ms on
    # the Clock) and the distance is the least found so far.
    def soup_distance(one, two, till: nil)
      return nil if one.empty? || two.empty?

      one = one.map { |t| [t, tri_box(t)] }
      two = two.map { |t| [t, tri_box(t)] }
      whole = [one, two].map { |s| (0..2).map { |i| s.map { |_, b| b[i] }.min } + (3..5).map { |i| s.map { |_, b| b[i] }.max } }
      one.sort_by! { |_, b| box_distance2(b, whole[1]) }
      two.sort_by! { |_, b| box_distance2(b, whole[0]) }
      floor = box_distance2(*whole) + 1e-6 # nothing can be nearer than the boxes are
      best = nil
      limit = Float::INFINITY
      try = lambda do |t, u|
        p, q = triangle_pair(t, u)
        d = sub3(p, q)
        d2 = dot3(d, d)
        next unless d2 < limit

        limit = d2
        best = [p, q]
      end
      done = ->(exact) { { distance: Math.sqrt(limit), from: best[0], to: best[1], exact: exact } }
      one.first(20).each { |t, _| two.first(20).each { |u, _| try.(t, u) } }
      return done.(true) if limit <= floor

      one = one.select { |_, b| box_distance2(b, whole[1]) < limit }
      two = two.select { |_, b| box_distance2(b, whole[0]) < limit }
      return nil if one.size * two.size > PAIRS

      one.each do |t, b|
        return done.(false) if till && Clock.now_ms > till

        two.each { |u, c| try.(t, u) if box_distance2(b, c) < limit }
        return done.(true) if limit <= floor
      end
      done.(true)
    end

    def triangle_pair(a, b)
      tries = a.map { |p| [p, nearest_on_triangle(p, b)] } + b.map { |q| [nearest_on_triangle(q, a), q] }
      3.times { |i| 3.times { |j| tries << nearest_on_segments(a[i], a[(i + 1) % 3], b[j], b[(j + 1) % 3]) } }
      crossing = cross_point(a, b) || cross_point(b, a)
      tries << [crossing, crossing] if crossing
      tries.min_by { |p, q| dot3(sub3(p, q), sub3(p, q)) }
    end

    # Where an edge of a goes through b.
    def cross_point(a, b)
      3.times do |i|
        d = sub3(a[(i + 1) % 3], a[i])
        t = ray_triangle(a[i], d, b)
        return along3(a[i], d, t) if t&.between?(0.0, 1.0)
      end
      nil
    end

    # --- rays and columns ------------------------------------------------------------------

    # How far along a ray it enters a box (0 when it starts inside), or nil.
    def ray_box(o, d, b)
      near = 0.0
      far = Float::INFINITY
      3.times do |i|
        if d[i].abs < 1e-12
          return nil if o[i] < b[i] - 0.01 || o[i] > b[i + 3] + 0.01
        else
          t0 = (b[i] - 0.01 - o[i]) / d[i]
          t1 = (b[i + 3] + 0.01 - o[i]) / d[i]
          t0, t1 = t1, t0 if t0 > t1
          near = t0 if t0 > near
          far = t1 if t1 < far
        end
      end
      near <= far ? near : nil
    end

    # t of o + t d on the triangle, or nil (Moeller-Trumbore, both sides).
    def ray_triangle(o, d, t)
      e1 = sub3(t[1], t[0])
      e2 = sub3(t[2], t[0])
      p = cross3(d, e2)
      det = dot3(e1, p)
      return nil if det.abs < 1e-12

      s = sub3(o, t[0])
      u = dot3(s, p) / det
      return nil if u < -1e-9 || u > 1 + 1e-9

      q = cross3(s, e1)
      v = dot3(d, q) / det
      return nil if v < -1e-9 || u + v > 1 + 1e-9

      dot3(e2, q) / det
    end

    # Where a line from +o+ along unit +d+ is inside a closed soup: [[in, out], ...] in mm, up to +len+.
    # nil when the crossings do not pair up (an open shell).
    def inside_spans(o, d, len, soup)
      hits = soup.filter_map { |t| ray_triangle(o, d, t) }.sort
      hits = hits.each_with_object([]) { |h, out| out << h if out.empty? || h - out.last > 0.01 }
      return nil if hits.size.odd?

      hits.each_slice(2).map { |a, b| [[a, 0.0].max, [b, len].min] }.select { |a, b| b - a > 0.01 }
    end

    UP = [0.0, 0.0, 1.0].freeze

    # How much two closed soups share, looked at on a grid of vertical lines over the box they share:
    # {volume_mm3:, at:, depth:} or nil. An estimate: a sliver thinner than the grid is not seen.
    def soup_overlap(one, two, box_a, box_b, grid: 4, deep: 5.0)
      lo = (0..2).map { |i| [box_a[i], box_b[i]].max }
      hi = (0..2).map { |i| [box_a[i + 3], box_b[i + 3]].min }
      size = (0..2).map { |i| hi[i] - lo[i] }
      return nil if size.min < deep

      under = lo[0, 2] + [-Float::INFINITY] + hi[0, 2] + [Float::INFINITY]
      one, two = [one, two].map { |soup| soup.select { |t| boxes_touch?(tri_box(t), under) } }
      cell = size[0] * size[1] / (grid * grid)
      volume = 0.0
      best = nil
      grid.times do |i|
        grid.times do |j|
          # off the middle: a line exactly on an edge is counted twice
          o = [lo[0] + (size[0] * (i + 0.487) / grid), lo[1] + (size[1] * (j + 0.513) / grid), lo[2] - 10.0]
          a = column(o, one) or next
          b = column(o, two) or next
          a.each do |a0, a1|
            b.each do |b0, b1|
              from = [a0, b0].max
              to = [a1, b1].min
              next if to - from < 0.5

              volume += (to - from) * cell
              best = [to - from, [o[0], o[1], o[2] + ((from + to) / 2)]] if best.nil? || to - from > best[0]
            end
          end
        end
      end
      best && { volume_mm3: volume, at: best[1], depth: [best[0], size[0], size[1]].min }
    end

    def column(o, soup)
      near = soup.select { |t| over?(o, t) }
      hits = near.filter_map { |t| ray_triangle(o, UP, t) }.sort
      hits = hits.each_with_object([]) { |h, out| out << h if out.empty? || h - out.last > 0.01 }
      hits.size.odd? ? nil : hits.each_slice(2).to_a
    end

    def over?(o, t)
      a, b, c = t
      x = o[0]
      y = o[1]
      !((a[0] < x && b[0] < x && c[0] < x) || (a[0] > x && b[0] > x && c[0] > x) ||
        (a[1] < y && b[1] < y && c[1] < y) || (a[1] > y && b[1] > y && c[1] > y))
    end

    # --- pieces that touch ------------------------------------------------------------------

    # Pairs [i, j] of boxes closer than tol, by a sweep along x. Yields each pair.
    def each_near_pair(boxes, tol)
      order = boxes.each_index.sort_by { |i| boxes[i][0] }
      open = []
      order.each do |i|
        b = boxes[i]
        open.reject! { |j| boxes[j][3] + tol < b[0] }
        open.each { |j| yield(j, i) if boxes_touch?(boxes[j], b, tol) }
        open << i
      end
    end

    # Union-find over 0...n: groups of indexes joined by union.(i, j).
    class Islands
      def initialize(count) = @up = (0...count).to_a

      def root(i)
        i = @up[i] = @up[@up[i]] while @up[i] != i
        i
      end

      def join(i, j) = @up[root(i)] = root(j)
      def same?(i, j) = root(i) == root(j)
      def groups = @up.each_index.group_by { |i| root(i) }.values
    end

    # --- cuts ----------------------------------------------------------------------------------

    # The segments a horizontal plane leaves on a planar face given as loops of [x, y, z]: crossings sorted
    # along the cut line and paired, so holes come out as gaps.
    def slice_loops(loops, z)
      pts = []
      loops.each do |loop|
        loop.each_with_index do |a, i|
          b = loop[(i + 1) % loop.size]
          next if (a[2] < z) == (b[2] < z)

          t = (z - a[2]) / (b[2] - a[2])
          pts << [a[0] + ((b[0] - a[0]) * t), a[1] + ((b[1] - a[1]) * t)]
        end
      end
      return [] if pts.size < 2 || pts.size.odd?

      wide = pts.map { |p| p[0] }.minmax.then { |a, b| b - a }
      deep = pts.map { |p| p[1] }.minmax.then { |a, b| b - a }
      pts.sort_by! { |p| wide >= deep ? p[0] : p[1] }
      pts.each_slice(2).map { |a, b| [a[0], a[1], b[0], b[1]] }.reject { |x0, y0, x1, y1| (x1 - x0).abs + (y1 - y0).abs < 0.01 }
    end
  end
end
