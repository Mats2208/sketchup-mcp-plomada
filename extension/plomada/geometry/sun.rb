# frozen_string_literal: true

require_relative '../errors'

module Plomada
  # Directions of the sun in plain numbers: azimuth in degrees clockwise from +y (the model's north), height over the
  # horizon.
  module Geometry
    module_function

    SUN_SIDES = { 'north' => 0.0, 'northeast' => 45.0, 'east' => 90.0, 'southeast' => 135.0, 'south' => 180.0,
                  'southwest' => 225.0, 'west' => 270.0, 'northwest' => 315.0 }.freeze

    def sun_azimuth(v) = (Math.atan2(v[0], v[1]) * 180.0 / Math::PI) % 360.0
    def sun_height(v) = Math.asin((v[2] / Math.sqrt(v.sum { |c| c * c })).clamp(-1.0, 1.0)) * 180.0 / Math::PI
    def sun_name(v) = SUN_SIDES.min_by { |_, a| turn_between(a, sun_azimuth(v)).abs }[0]

    # Degrees from a to b, -180 to 180.
    def turn_between(a, b) = ((b - a + 180.0) % 360.0) - 180.0

    # Over the left shoulder of who looks along +dir+; from the upper left of a view straight down or up.
    def sun_behind(dir, left)
      return 315.0 if Math.hypot(dir[0], dir[1]) < 0.05

      (sun_azimuth([-dir[0], -dir[1], 0.0]) + left) % 360.0
    end

    def sun_side(value, path)
      return value.to_f % 360.0 if value.is_a?(Numeric) && value.to_f.finite?

      SUN_SIDES[value] || raise(InvalidParams, "#{path} is the side the sun comes from: #{SUN_SIDES.keys.join(', ')}, or degrees clockwise from " \
                                               "+y; got #{value.inspect}")
    end

    # [month, day, hour, minute] of "06-21 10:20".
    def sun_time(value, path)
      m = value.to_s.match(/\A(?:\d{4}-)?(\d\d?)-(\d\d?)[ T](\d\d?):(\d\d)\z/)
      out = m && m.captures.map(&:to_i)
      return out if out && out[0].between?(1, 12) && out[1].between?(1, 31) && out[2] < 24 && out[3] < 60

      raise InvalidParams, "#{path} is \"MM-DD HH:MM\", local time, got #{value.inspect}"
    end
  end
end
