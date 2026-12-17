# frozen_string_literal: true

require_relative 'parts'

module Plomada
  # Doors and windows that slide, for the kit: parts in the frame of an opening (parts.rb): x along the wall from the
  # near jamb, y across it with 0 in its middle, z up.
  module Geometry
    module_function

    SLIDE_TWO_MM = 1400.0   # a sliding opening this wide has two glazed leaves in a frame; a narrower door, one hung outside
    SASH_MM = 45.0          # face of the frame of a sliding leaf
    SASH_DEEP_MM = 30.0
    SLIDE_LAP_MM = 60.0     # how much a hung leaf covers on each side of its opening

    # open: 0 closed, 100 all the way. side: the face of the wall a hung leaf runs on, +1 or -1; way: where it goes,
    # +1 along the wall, -1 back.
    def sliding_parts(kind, width, height, thickness, open: 0.0, side: 1.0, way: 1.0, config: CONFIG)
      return hung_leaf(width, height, thickness, open, side, way, config) if kind == 'door' && width < SLIDE_TWO_MM

      f = config[:window_frame_mm]
      d = (2 * SASH_DEEP_MM) + 10.0
      half = width / 2.0
      frame = [
        { name: 'marco_izq', material: :frame, min: [0.0, -d / 2, 0.0], max: [f, d / 2, height] },
        { name: 'marco_der', material: :frame, min: [width - f, -d / 2, 0.0], max: [width, d / 2, height] },
        { name: 'marco_inf', material: :frame, min: [f, -d / 2, 0.0], max: [width - f, d / 2, kind == 'door' ? 20.0 : f] },
        { name: 'marco_sup', material: :frame, min: [f, -d / 2, height - f], max: [width - f, d / 2, height] }
      ]
      low = frame[2][:max][2]
      leaf = half - f + (SASH_MM / 2) # the two overlap in the middle by one sash
      travel = (width - (2 * f) - leaf) * open / 100.0
      still, moving = way.positive? ? [width - f - leaf, f + travel] : [f, width - f - leaf - travel]
      frame + sash('hoja_fija', still, leaf, low, height - f, 2.5, config) + sash('hoja', moving, leaf, low, height - f, -2.5 - SASH_DEEP_MM, config)
    end

    # A leaf of glass in its own frame, from x, its near face at y.
    def sash(name, x, width, z0, z1, y, config)
      s = SASH_MM
      deep = y + SASH_DEEP_MM
      mid = y + (SASH_DEEP_MM / 2)
      g = config[:glass_thickness_mm] / 2.0
      box = ->(part, x0, x1, a, b) { { name: "#{name}_#{part}", material: :frame, min: [x + x0, y, a], max: [x + x1, deep, b] } }
      [box.('izq', 0.0, s, z0, z1), box.('der', width - s, width, z0, z1), box.('inf', s, width - s, z0, z0 + s), box.('sup', s, width - s, z1 - s, z1),
       { name: "#{name}_vidrio", material: :glass, min: [x + s, mid - g, z0 + s], max: [x + width - s, mid + g, z1 - s] }]
    end

    # A leaf on a rail over the face of the wall, and the lining of the opening.
    def hung_leaf(width, height, thickness, open, side, way, config)
      t = config[:door_leaf_mm]
      half = thickness / 2.0
      lining = 20.0
      shift = way * (width + SLIDE_LAP_MM) * open / 100.0
      out = ->(a, b) { [side * (half + a), side * (half + b)].minmax }
      y = out.(10.0, 10.0 + t)
      rail = out.(0.0, 10.0 + t)
      run = [-SLIDE_LAP_MM, width + SLIDE_LAP_MM]
      way.positive? ? run[1] += width + SLIDE_LAP_MM : run[0] -= width + SLIDE_LAP_MM
      [
        { name: 'marco_izq', material: :wood, min: [0.0, -half, 0.0], max: [lining, half, height] },
        { name: 'marco_der', material: :wood, min: [width - lining, -half, 0.0], max: [width, half, height] },
        { name: 'marco_sup', material: :wood, min: [lining, -half, height - lining], max: [width - lining, half, height] },
        { name: 'riel', material: :frame, min: [run[0], rail[0], height + SLIDE_LAP_MM], max: [run[1], rail[1], height + SLIDE_LAP_MM + 40.0] },
        { name: 'hoja', material: :wood, min: [shift - SLIDE_LAP_MM, y[0], config[:door_undercut_mm]],
          max: [shift + width + SLIDE_LAP_MM, y[1], height + SLIDE_LAP_MM] }
      ]
    end

    # Degrees, counter-clockwise from above, that open a hinged leaf of door_parts by +open+.
    def leaf_turn(part, swing, open)
      side = swing == 'in' ? 1.0 : -1.0
      part[:hinge] == 'near_jamb' ? side * open : -side * open
    end
  end
end
