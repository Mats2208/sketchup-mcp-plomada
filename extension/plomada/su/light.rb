# frozen_string_literal: true

require_relative 'kit'
require_relative '../geometry'

module Plomada
  module SU
    # The light of an image of look. SketchUp has one sun, placed by date, time, latitude and north. This puts it where
    # the image needs it, whatever the model's place, by choosing a time of that day for the height and turning north
    # for the side. Stage saves and puts back all it touches.
    module Light
      KEYS = %w[DisplayShadows UseSunForAllShading Light Dark NorthAngle ShadowTime].freeze
      KINDS = %w[even sun model].freeze
      FIELDS = %w[from height time shadows light dark].freeze
      HEIGHT = 42.0        # degrees of the sun when nobody says
      EVEN_HEIGHT = 52.0
      STEP_MIN = 10        # minutes between the times tried
      EVEN = { light: 46, dark: 50 }.freeze
      SUN = { light: 72, dark: 48 }.freeze

      module_function

      # {kind:, from:, height:, time:, shadows:, light:, dark:} of what look was asked, refused before any image.
      def read(value, path)
        return { kind: value || 'even' } if value.nil? || KINDS.include?(value)
        unless value.is_a?(Hash) && (value.keys - FIELDS).empty?
          raise InvalidParams, "#{path} is #{KINDS.join(', ')} or an object with #{FIELDS.join(', ')}; got #{value.inspect[0, 80]}"
        end

        out = { kind: 'set', shadows: value['shadows'] != false }
        out[:from] = Geometry.sun_side(value['from'], "#{path}.from") unless value['from'].nil?
        %w[height light dark].each do |k|
          next if value[k].nil?

          most = k == 'height' ? 85 : 100
          raise InvalidParams, "#{path}.#{k} must be between 0 and #{most}, got #{value[k].inspect}" unless value[k].is_a?(Numeric) && value[k].between?(0, most)

          out[k.to_sym] = value[k].to_f
        end
        if value['time']
          raise InvalidParams, "#{path}: time puts the sun where it is in the model's place; leave from and height out" if out[:from] || out[:height]

          out[:time] = Geometry.sun_time(value['time'], "#{path}.time")
        end
        out
      end

      # The settings of the model, or of the scene it stands in.
      def own(model) = KEYS.to_h { |k| [k, model.shadow_info[k]] }

      # +dir+ is the way the camera looks, +own+ the settings the image starts from. Returns what to tell about the
      # light, or nil.
      def apply(model, want, dir, own)
        s = model.shadow_info
        if want[:kind] == 'model'
          own.each { |k, v| s[k] = v if s[k] != v }
          return own['DisplayShadows'] ? 'shadows on' : 'shadows off'
        end

        even = want[:kind] == 'even'
        shadows = !even && want[:shadows] != false
        base = even ? EVEN : SUN
        s['UseSunForAllShading'] = true
        s['Light'] = want[:light] || base[:light]
        s['Dark'] = want[:dark] || base[:dark]
        if want[:time]
          s['ShadowTime'] = Time.utc(Time.now.year, *want[:time])
        else
          place(s, want[:from] || Geometry.sun_behind(dir, even ? 35.0 : 55.0), want[:height] || (even ? EVEN_HEIGHT : HEIGHT))
        end
        s['DisplayShadows'] = shadows
        sun = s['SunDirection'].to_a
        return 'the sun is under the horizon at that time' if sun[2] <= 0

        even ? nil : "sun from #{Geometry.sun_name(sun)}, #{Geometry.sun_height(sun).round} degrees high#{', no shadows' unless shadows}"
      end

      # Puts the sun at +from+ degrees clockwise from the model's +y, +height+ degrees up.
      def place(s, from, height)
        key = [s['Latitude'].to_f.round(3), s['Longitude'].to_f.round(3), s['TZOffset'].to_f, height]
        @times ||= {}
        s['ShadowTime'] = @times[key] ||= time_of(s, height)
        # where north goes is read and not assumed: turn it, look, and turn it the other way when it went there
        away = Geometry.turn_between(Geometry.sun_azimuth(s['SunDirection'].to_a), from)
        north = s['NorthAngle'].to_f
        s['NorthAngle'] = (north + away) % 360.0
        return if Geometry.turn_between(Geometry.sun_azimuth(s['SunDirection'].to_a), from).abs < 1.0

        s['NorthAngle'] = (north - away) % 360.0
      end

      # A morning time of the summer solstice with the sun at that height, or the nearest to it.
      def time_of(s, height)
        month = s['Latitude'].to_f.negative? ? 12 : 6
        times = (0...(24 * 60 / STEP_MIN)).map { |i| Time.utc(2026, month, 21, i * STEP_MIN / 60, i * STEP_MIN % 60) }
        times.min_by do |t|
          s['ShadowTime'] = t
          (Geometry.sun_height(s['SunDirection'].to_a) - height).abs
        end
      end
    end
  end
end
