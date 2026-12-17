# frozen_string_literal: true

require_relative 'core'

module Plomada
  # The kit draws walls as drawings have them: an end often stops at the face of the wall it meets, or somewhere in
  # its thickness, and two walls at a corner overlap their squares. The solver (walls.rb) wants ends on axes. This
  # takes such ends to the crossing of the two axes before it, and says which. Pure geometry, mm.
  module Geometry
    module_function

    ENDS_GAP_MM = 5.0    # an end this short of a face was meant to touch it
    ENDS_NEAR_MM = 60.0  # an end this short is named, not moved
    ENDS_TOL_MM = 0.5
    ENDS_MIN_SIN = 0.17  # 10 degrees: flatter than this there is no clear crossing

    # One free end of an open wall: at is :start or :end, dir points into the wall.
    WallEnd = Struct.new(:wall, :at, :point, :dir, :half)

    # [walls, openings, [what was joined, in words]]; the arguments are not touched. Only straight runs move.
    def meet_ends(walls, openings)
      walls = walls.map { |w| w.merge('axis' => w['axis'].map(&:dup)) }
      openings = openings.map(&:dup)
      said = []
      ends = walls.reject { |w| w['closed'] }.flat_map { |w| %i[start end].filter_map { |at| wall_end(w, at) } }
      ends.each do |e|
        e.point = wall_tip(e.wall, e.at)
        next if ends.any? { |o| !o.equal?(e) && dist(wall_tip(o.wall, o.at), e.point) <= ENDS_TOL_MM }

        hit = end_meets(e, walls, ends) or next
        host, meet, gap, corner = hit
        if gap > ENDS_GAP_MM
          said << "wall #{e.wall['id']} stops #{fmt(gap.round(1))} mm short of the face of wall #{host['id']} at #{fmt_pt(e.point)}: not joined"
          next
        end
        next if dist(meet, e.point) <= ENDS_TOL_MM && corner.nil?

        was = e.point
        stretch_wall(e, meet, openings)
        stretch_wall(corner, meet, openings) if corner
        how = corner ? 'made a corner' : 'joined'
        said << "wall #{e.wall['id']} ends at #{fmt_pt(was)}, on the face or in the thickness of wall #{host['id']}: #{how} at #{fmt_pt(meet)}"
      end
      [walls, openings, said]
    end

    def wall_end(wall, at)
      axis = wall['axis']
      a, b = at == :start ? [axis[0], axis[1]] : [axis[-1], axis[-2]]
      bulge = (at == :start ? axis[0] : axis[-2])[2]
      return nil if bulge.to_f.abs > 1e-9 || dist(a, b) <= EPS || wall['justification'] != 'center'

      WallEnd.new(wall, at, a[0, 2], unit(sub(b, a)), wall['thickness'] / 2.0)
    end

    def wall_tip(wall, at) = (at == :start ? wall['axis'][0] : wall['axis'][-1])[0, 2]

    # [wall it meets, crossing of the axes, mm of air to its face, the WallEnd of that wall when both make a corner].
    def end_meets(e, walls, ends)
      hits = []
      walls.each do |w|
        next if w.equal?(e.wall) || w['justification'] != 'center'

        pts = w['axis']
        half = w['thickness'] / 2.0
        (w['closed'] ? pts.size : pts.size - 1).times do |i|
          a = pts[i]
          b = pts[(i + 1) % pts.size]
          next if a[2].to_f.abs > 1e-9

          u = unit(sub(b, a))
          sin = cross(u, e.dir)
          next if sin.abs < ENDS_MIN_SIN

          away = cross(u, sub(e.point, a)) # signed distance from the axis
          gap = [away.abs - half, 0.0].max
          next if gap > ENDS_NEAR_MM || (gap.positive? && (away * sin).negative?) # past the far face it crosses the wall

          at = add(e.point, scale(e.dir, -away / sin))
          s = dot(sub(at, a), u)
          len = dist(a, b)
          reach = e.half / sin.abs
          near = [[:start, i.zero?, s], [:end, i == pts.size - 2, len - s]].find do |_, last, d|
            !w['closed'] && last && d.abs <= reach + ENDS_TOL_MM
          end
          corner = near && free_tip(ends, w, near[0])
          next unless corner || s.between?(0, len)

          hits << [w, at, gap, corner]
        end
      end
      hits.min_by { |_, at, gap, corner| [gap, corner ? 1 : 0, dist(at, e.point)] }
    end

    # That end of wall +w+, unless it already meets the end of another wall there.
    def free_tip(ends, w, at)
      found = ends.find { |o| o.wall.equal?(w) && o.at == at } or return nil
      tip = wall_tip(w, at)
      ends.any? { |o| !o.equal?(found) && dist(wall_tip(o.wall, o.at), tip) <= ENDS_TOL_MM } ? nil : found
    end

    # Moves that end of its wall to +to+; the openings of the wall keep their place in the world.
    def stretch_wall(e, to, openings)
      vertex = e.at == :start ? e.wall['axis'][0] : e.wall['axis'][-1]
      grown = dot(sub(vertex, to), e.dir)
      vertex[0], vertex[1] = to
      return unless e.at == :start

      openings.each { |o| o['offset'] += grown if o['wall'] == e.wall['id'] }
    end
  end
end
