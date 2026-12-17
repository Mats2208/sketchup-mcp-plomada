# frozen_string_literal: true

require_relative 'core'
require_relative 'drawings'

module Plomada
  # The cameras of look, in plain mm: a side, a corner, a cut, or an eye and a
  # target, fitted to a box [x0, y0, z0, x1, y1, z1]. Nothing here knows about
  # storeys or Plomada's own walls.
  module Geometry
    module_function

    # name => the way the camera looks. "front" is the side you see from the south.
    SIDES = { 'front' => 'north', 'south' => 'north', 'back' => 'south', 'north' => 'south', 'right' => 'west',
              'east' => 'west', 'left' => 'east', 'west' => 'east' }.freeze
    CORNERS = { 'aerial' => [-0.62, -0.95], 'aerial_sw' => [-0.62, -0.95], 'aerial_se' => [0.62, -0.95],
                'aerial_ne' => [0.62, 0.95], 'aerial_nw' => [-0.62, 0.95] }.freeze
    FROM = (SIDES.keys + CORNERS.keys + %w[top bottom current]).freeze
    CUT_LOOKS = { 'x' => %w[east west], 'y' => %w[north south], 'z' => %w[down up] }.freeze
    SHOT_AIR = 1.08
    AERIAL_RISE = 0.75
    AERIAL_FOV = 35.0
    EYE_FOV = 60.0 # degrees, vertical

    # "front", "scene:Sun", "x@6600", "x@6600:west", "aerial_se+z@1650" as a view hash.
    def shot_words(text)
      raise InvalidParams, 'a view cannot be an empty string' if text.strip.empty?
      return { 'name' => text.strip, 'scene' => text.strip[6..].strip } if text.strip.start_with?('scene:')

      text.split('+').each_with_object({ 'name' => text.strip }) do |word, out|
        word = word.strip
        case word
        when /\A([xyz])@(-?\d+(?:\.\d+)?)(?::(\w+))?\z/i
          out['cut'] = { 'axis' => Regexp.last_match(1).downcase, 'at' => Regexp.last_match(2).to_f, 'look' => Regexp.last_match(3) }.compact
        when *FROM then out['from'] = word
        else
          raise InvalidParams, "view #{text.inspect}: #{word.inspect} is none of #{FROM.join(', ')}, scene:<name>, " \
                               'or a cut like z@1650 or x@6600:west (mm)'
        end
      end
    end

    # {point:, normal:, look:} of a cut; the normal points to what stays.
    def shot_cut(cut)
      axis = cut['axis']
      raise InvalidParams, "cut.axis must be x, y or z, got #{axis.inspect}" unless CUT_LOOKS.key?(axis)
      raise InvalidParams, "cut.at must be a number in mm, got #{cut['at'].inspect}" unless cut['at'].is_a?(Numeric)

      look = cut['look'] || { 'x' => 'west', 'y' => 'north', 'z' => 'down' }[axis]
      raise InvalidParams, "cut.look must be #{CUT_LOOKS[axis].join(' or ')} for axis #{axis}, got #{look.inspect}" unless CUT_LOOKS[axis].include?(look)

      i = 'xyz'.index(axis)
      normal = [0.0, 0.0, 0.0]
      normal[i] = %w[east north up].include?(look) ? 1.0 : -1.0
      point = [0.0, 0.0, 0.0]
      point[i] = cut['at'].to_f
      { point: point, normal: normal, look: look }
    end

    # A parallel view takes the shape of its subject, with about the pixels asked for.
    def shot_shape(look, box, width, height)
      side = { 'east' => 1, 'west' => 1 }.fetch(look, 0)
      up = %w[down up].include?(look) ? 1 : 2
      shape = ([box[side + 3] - box[side], 100.0].max / [box[up + 3] - box[up], 100.0].max).clamp(0.5, 2.5)
      area = width * height
      [Math.sqrt(area * shape).round, Math.sqrt(area / shape).round]
    end

    # A parallel view along +look+ (north, east, ... down, up) that fits +box+ in aspect (width / height).
    # frame says which world mm the image edges are: {'u' => [axis, left, right], 'v' => [axis, bottom, top]}.
    def shot_parallel(look, box, aspect)
      c = (0..2).map { |i| (box[i] + box[i + 3]) / 2.0 }
      dir, up, u, v = { 'down' => [[0, 0, -1], [0, 1, 0], [0, 1], [1, 1]], 'up' => [[0, 0, 1], [0, 1, 0], [0, -1], [1, 1]],
                        'north' => [[0, 1, 0], [0, 0, 1], [0, 1], [2, 1]], 'south' => [[0, -1, 0], [0, 0, 1], [0, -1], [2, 1]],
                        'east' => [[1, 0, 0], [0, 0, 1], [1, -1], [2, 1]], 'west' => [[-1, 0, 0], [0, 0, 1], [1, 1], [2, 1]] }.fetch(look)
      wide = [box[u[0] + 3] - box[u[0]], 100.0].max * SHOT_AIR
      high = [box[v[0] + 3] - box[v[0]], 100.0].max * SHOT_AIR
      high = [high, wide / aspect].max
      wide = high * aspect
      away = (0..2).map { |i| box[i + 3] - box[i] }.max + 50_000.0
      frame = { 'u' => ['xyz'[u[0]], c[u[0]] - (u[1] * wide / 2), c[u[0]] + (u[1] * wide / 2)],
                'v' => ['xyz'[v[0]], c[v[0]] - (high / 2), c[v[0]] + (high / 2)] }
      frame.each_value { |f| f[1, 2] = f[1, 2].map { |n| n.round(1) } }
      { eye: (0..2).map { |i| c[i] - (dir[i] * away) }, target: c, up: up, height_mm: high, frame: frame }
    end

    # A perspective view of +box+ from direction +from+ ([x, y, z], target to eye): the nearest eye that holds all of
    # it, so the box fills the image in its tighter direction and is centred in the other.
    def shot_perspective(from, box, fov, aspect)
      back = shot_unit(from)
      right = shot_unit([-back[1], back[0], 0.0])
      up = cross3(back, right)
      pts = [0, 3].product([1, 4], [2, 5]).map { |ix| ix.map { |i| box[i] } }
      tan_v = Math.tan(fov * Math::PI / 360.0) / SHOT_AIR
      deep = pts.map { |p| dot3(p, back) }
      sides = [[right, tan_v * aspect], [up, tan_v]].map do |axis, tan|
        across = pts.map { |p| dot3(p, axis) }
        high = across.zip(deep).map { |x, d| x + (d * tan) }.max
        low = across.zip(deep).map { |x, d| x - (d * tan) }.min
        [(high + low) / 2, (high - low) / (2 * tan)]
      end
      far = [sides[0][1], sides[1][1], deep.max + 100.0].max
      eye = add3(add3(scale3(right, sides[0][0]), scale3(up, sides[1][0])), scale3(back, far))
      { eye: eye, target: sub3(eye, scale3(back, far - (deep.sum / 8))), up: [0, 0, 1], fov: fov }
    end

    # What is left of a box on the kept side of a cut square to an axis.
    def shot_kept(box, cut)
      i = cut[:normal].index { |n| n.abs > 0.999 } or return box
      at = cut[:point][i]
      return box unless at > box[i] && at < box[i + 3]

      box.dup.tap { |b| b[cut[:normal][i].positive? ? i : i + 3] = at }
    end

    # A parallel view of +box+ from direction +back+ (target to eye): the drawing sets' axonometrics.
    def shot_axonometric(back, box, aspect)
      right = shot_unit([-back[1], back[0], 0.0])
      up = cross3(back, right)
      pts = [0, 3].product([1, 4], [2, 5]).map { |ix| ix.map { |i| box[i] } }
      u = pts.map { |p| dot3(p, right) }.minmax
      v = pts.map { |p| dot3(p, up) }.minmax
      mid = add3(scale3(right, (u[0] + u[1]) / 2), scale3(up, (v[0] + v[1]) / 2))
      far = (box[3] - box[0]) + (box[4] - box[1]) + DRAWING_EYE_MM
      { eye: add3(mid, scale3(back, far + pts.map { |p| dot3(p, back) }.max)), target: mid,
        height_mm: [v[1] - v[0], (u[1] - u[0]) / aspect].max * SHOT_AIR }
    end

    # Heights of the floors in {z => mm2 of level surface}: those with at least +share+ of the largest, the top
    # of each pile (slab, screed, finish) being the floor, and none so near the top that it must be a roof.
    def floor_levels(area, top, share:, apart:)
      most = area.values.max
      return [0.0] if most.nil?

      big = area.select { |_, a| a >= share * most }.keys.sort
      piles = big.slice_when { |a, b| b - a > apart / 2 }.map(&:last)
      piles = piles.first(1) + piles.drop(1).select { |z| z < top - apart }
      piles.each_with_object([]) { |z, out| out << z if out.empty? || z - out.last >= apart }
    end

    def shot_unit(v)
      n = Math.sqrt(v.sum { |x| x * x })
      raise InvalidParams, 'the eye and the target are the same point' if n < 1e-9

      v.map { |x| x / n }
    end

    # Which pieces are the subject: one whose footprint dwarfs all the others together (a lawn, a block of
    # neighbours) is left out of the frame. boxes {key => box}; returns the keys to frame.
    DWARFS = 6.0

    def shot_subject(boxes)
      keys = boxes.keys.sort_by { |k| -shot_footprint(boxes[k]) }
      while keys.size > 2
        rest = keys.drop(1).map { |k| boxes[k] }
        whole = (0..2).map { |i| rest.map { |b| b[i] }.min } + (3..5).map { |i| rest.map { |b| b[i] }.max }
        break unless shot_footprint(boxes[keys[0]]) > DWARFS * shot_footprint(whole)

        keys.shift
      end
      keys
    end

    def shot_footprint(b) = (b[3] - b[0]) * (b[4] - b[1])
  end
end
