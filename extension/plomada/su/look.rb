# frozen_string_literal: true

require 'fileutils'
require_relative 'stage'
require_relative 'light'
require_relative '../jobs'
require_relative '../geometry'

module Plomada
  module SU
    # look: several named views of any model in one call, one image per job
    # step, each taken on a Stage (nothing changes in the model).
    module Look
      KEYS = %w[name from eye target fov scene cut fit only hide style light].freeze
      MAX_VIEWS = 24
      NEAR_MM = 300.0      # an eye this close to a face sees little else
      STANDS_MM = 1000.0   # a left-out piece taller than this over the subject's foot hides it in a level view

      module_function

      def job(params, ctx)
        model = ctx.model
        raise Error.new(Codes::SKETCHUP, 'the SketchUp window is minimized; restore it and retry') if model.active_view.vpwidth.to_i < 1

        dir = Plan.text(params['dir'], 'dir').tr('\\', '/')
        width, height = Capture.dims(params, 960, 640)
        base = { 'only' => params['only'], 'hide' => params['hide'], 'style' => params['style'], 'light' => params['light'] }.compact
        views = views(model, params['views'], base)
        shots = views.each_with_index.map { |v, i| shot(model, v, i, width, height) }
        images = []
        names = {}
        units = shots.map do |s|
          ["view #{s[:name]}", lambda {
            FileUtils.mkdir_p(dir)
            slug = s[:name].gsub(/[^\w\-.@]+/, '_')[0, 60]
            n = (names[slug.downcase] = names.fetch(slug.downcase, 0) + 1)
            path = File.join(dir, "#{slug}#{"_#{n}" if n > 1}.#{s[:style] == 'line' ? 'png' : 'jpg'}")
            images << take(model, s, path)
          }]
        end
        UnitJob.new('Plomada: look', units, operation: false) { { 'images' => images }.merge(shadows(model, shots), dark(model)) }
      end

      def views(model, value, base)
        value = %w[aerial] if value.nil?
        raise InvalidParams, "views must be a list of 1 to #{MAX_VIEWS} views" unless value.is_a?(Array) && value.size.between?(1, MAX_VIEWS)

        value.flat_map do |v|
          next model.pages.map { |p| base.merge('name' => "scene:#{p.name}", 'scene' => p.name) } if v == 'scenes'

          v = v.is_a?(String) ? Geometry.shot_words(v) : v
          raise InvalidParams, "a view is a string or an object, got #{v.inspect[0, 80]}" unless v.is_a?(Hash)

          bad = v.keys - KEYS
          raise InvalidParams, "a view takes #{KEYS.join(', ')}; not #{bad.join(', ')}" unless bad.empty?

          v['from'].is_a?(String) && v['from'].match?(/[+@:]/) ? base.merge(Geometry.shot_words(v['from'])).merge(v.except('from')) : base.merge(v)
        end.tap { |l| raise InvalidParams, 'the model has no scenes' if l.empty? }
      end

      # Everything one image needs, worked out (and refused) before the first one is taken.
      def shot(model, v, index, width, height)
        path = "views[#{index}]"
        s = { name: (v['name'] || v['scene'] || v['from'] || "view_#{index + 1}").to_s, notes: [], width: width, height: height }
        s[:style] = Plan.choice(v['style'] || 'shaded', "#{path}.style", Stage::STYLES)
        s[:light] = Light.read(v['light'], "#{path}.light")
        s[:only] = v['only'] && Pick.find(model, v['only'], "#{path}.only")
        s[:hide] = v['hide'] ? Pick.find(model, v['hide'], "#{path}.hide") : []
        s[:cut] = v['cut'] && cut(v['cut'], "#{path}.cut")
        dark = (s[:only] || []).reject(&:shown)
        s[:notes] << "shown although hidden in the model: #{dark.map(&:path).uniq.first(5).join(', ')}" unless dark.empty?
        if v['eye'] || v['target']
          eye(model, v, path, s)
        elsif v['scene']
          s[:page] = model.pages[v['scene'].to_s] ||
                     raise(InvalidParams, "#{path}: no scene #{v['scene'].inspect}; there are #{model.pages.map(&:name).first(20).inspect}")
        elsif v['from'] == 'current'
          s[:current] = true
        else
          fitted(model, v, path, s)
        end
        s
      end

      def cut(value, path)
        raise InvalidParams, "#{path} must be {axis, at, look} or {point, normal}, got #{value.inspect[0, 60]}" unless value.is_a?(Hash)
        return Geometry.shot_cut(value) unless value['point'] || value['normal']

        { point: point(value['point'], "#{path}.point"), normal: Geometry.shot_unit(point(value['normal'], "#{path}.normal")) }
      end

      def point(value, path)
        ok = value.is_a?(Array) && value.size == 3 && value.all? { |x| x.is_a?(Numeric) && x.finite? }
        raise InvalidParams, "#{path} must be [x, y, z] in mm, got #{value.inspect[0, 60]}" unless ok

        value.map(&:to_f)
      end

      def eye(model, v, path, s)
        eye = point(v['eye'], "#{path}.eye")
        target = point(v['target'], "#{path}.target")
        dir = Geometry.shot_unit((0..2).map { |i| target[i] - eye[i] })
        fov = v['fov'].nil? ? Geometry::EYE_FOV : Plan.positive(v['fov'], "#{path}.fov", 150.0)
        s[:camera] = { eye: eye, target: target, up: dir[2].abs > 0.999 ? [0, 1, 0] : [0, 0, 1], fov: fov }
        return if s[:only] || s[:cut]

        hit = model.raytest([SU.pt(eye), Geom::Vector3d.new(*dir)], true)
        return unless hit && (d = SU.mm(hit[0].distance(SU.pt(eye)))) < NEAR_MM

        s[:notes] << "the eye is #{d.round} mm from #{hit[1].grep_v(Sketchup::Face).grep_v(Sketchup::Edge).map { |e| Pick.title(e) }.join('/')}: little else shows"
      end

      # A side, a corner, the top, or the plane of the cut, framed on the subject.
      def fitted(model, v, path, s)
        box, left_out = subject(model, v, path, s)
        raise InvalidParams, "#{path}: nothing visible to frame" unless box

        from = v['from'] || (s[:cut] && s[:cut][:look] ? nil : 'aerial')
        level = from.nil? ? s[:cut][:look] : Geometry::SIDES[from] || { 'top' => 'down', 'bottom' => 'up' }[from]
        if level
          hidden = %w[down up].include?(level) ? [] : left_out.select { |_, b| b[5] > box[2] + STANDS_MM }.map(&:first)
          s[:hide] += hidden
          s[:width], s[:height] = Geometry.shot_shape(level, box, s[:width], s[:height])
          s[:camera] = Geometry.shot_parallel(level, box, s[:width].to_f / s[:height])
        else
          dir = Geometry::CORNERS[from] || raise(InvalidParams, "#{path}.from must be one of #{Geometry::FROM.join(', ')}, got #{from.inspect}")
          fov = v['fov'].nil? ? Geometry::AERIAL_FOV : Plan.positive(v['fov'], "#{path}.fov", 150.0)
          box = Geometry.shot_kept(box, s[:cut]) if s[:cut]
          s[:camera] = Geometry.shot_perspective([*dir, Geometry::AERIAL_RISE], box, fov, s[:width].to_f / s[:height])
        end
        return if left_out.empty?

        gone = hidden && !hidden.empty? ? ', and hidden here because it stands in the way' : ''
        s[:notes] << "outside the frame because it dwarfs the rest: #{some(left_out.map(&:first))}#{gone} (fit chooses the frame)"
      end

      def some(pieces) = pieces.map(&:name).uniq.first(5).join(', ')

      # [box to frame, [[piece, box] left out of it]].
      def subject(model, v, path, s)
        fit = v['fit']
        if fit.is_a?(Array) && fit.size == 2 && fit.all?(Array)
          a, b = fit.each_with_index.map { |p, i| point(p, "#{path}.fit[#{i}]") }
          return [(0..2).map { |i| [a[i], b[i]].min } + (0..2).map { |i| [a[i], b[i]].max }, []]
        end
        return [Pick.union(Pick.find(model, fit, "#{path}.fit").map { |p| Pick.box(p) }), []] if fit
        return [Pick.union(s[:only].map { |p| Pick.box(p) }), []] if s[:only]

        hidden = s[:hide].to_h { |p| [p.entity.entityID, true] }
        boxes = Pick.top(model).reject { |p| hidden[p.entity.entityID] }.to_h { |p| [p, Pick.shown_box(p)] }.compact
        return [Pick.loose_box(model), []] if boxes.empty?

        keys = Geometry.shot_subject(boxes)
        [Pick.union(keys.map { |k| boxes[k] }), boxes.reject { |k, _| keys.include?(k) }.to_a]
      end

      def take(model, s, path)
        view = model.active_view
        Stage.use(model, scene: !s[:page].nil?) do
          own = s[:page] ? scene(model, s) : Light.own(model)
          Stage.style(model, s[:style])
          Stage.isolate(model, s[:only]) if s[:only]
          Stage.hide(s[:hide])
          Stage.cut(model, s[:cut][:point], s[:cut][:normal]) if s[:cut]
          camera(view, s[:camera]) if s[:camera]
          lit = s[:light]
          lit = nil if s[:style] == 'line' && lit[:kind] == 'even' # white faces: there is nothing to shade
          said = lit && Light.apply(model, lit, view.camera.direction.to_a, own)
          s[:lit] = said if said
          Stage.write(view, path, s[:width], s[:height])
        end
        out = { 'name' => s[:name], 'path' => path, 'style' => s[:style] }
        cam = s[:camera]
        out['frame'] = cam[:frame] if cam && cam[:frame]
        out['eye_mm'] = cam[:eye].map(&:round) if cam && !cam[:frame]
        out['target_mm'] = cam[:target].map(&:round) if cam && !cam[:frame]
        out['light'] = s[:lit] if s[:lit]
        out['notes'] = s[:notes] unless s[:notes].empty?
        out
      end

      def camera(view, c)
        cam = Sketchup::Camera.new(SU.pt(c[:eye]), SU.pt(c[:target]), Geom::Vector3d.new(*c[:up]), c[:height_mm].nil?)
        c[:height_mm] ? cam.height = c[:height_mm].mm : cam.fov = c[:fov]
        view.camera = cam
      end

      # The scene as SketchUp shows it: camera, tags, hidden pieces and section cut. Returns its sun and shadows.
      def scene(model, s)
        model.options['PageOptions']['ShowTransition'] = false
        back = model.pages.selected_page
        model.pages.selected_page = s[:page]
        model.active_view.camera = s[:page].camera
        tags = model.layers.map { |l| [l, l.visible?] }
        own = Light.own(model)
        plane = model.entities.active_section_plane
        if back && back != s[:page] # the tab goes back now; what the scene set is put on again for the image
          cam = Stage.copy(model.active_view.camera)
          model.pages.selected_page = back
          tags.each { |l, v| l.visible = v if l.visible? != v }
          model.entities.active_section_plane = plane
          model.active_view.camera = cam
        end
        own
      end

      # An image without the shadows the model has on is not how its window shows it: say so.
      def shadows(model, shots)
        return {} unless model.shadow_info['DisplayShadows'] && shots.any? { |s| s[:light][:kind] == 'even' }

        { 'shadows_in_model' => 'the model has its shadows on and these images do not draw them: light="model" shows them, light="sun" ' \
                                'casts some that suit each view' }
      end

      # Tags switched off that hold something: the usual reason a piece is missing from an image.
      def dark(model)
        off = model.layers.reject { |l| Pick.tag_on?(l) }.map(&:name)
        return {} if off.empty?

        used = Pick.top(model).map(&:tag).tally.slice(*off)
        used.empty? ? {} : { 'hidden_tags' => used }
      end
    end
  end
end
