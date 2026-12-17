# frozen_string_literal: true

require_relative 'kit'
require_relative 'pick'

module Plomada
  module SU
    # A look at the model that leaves no trace. What an image needs (tags and
    # pieces hidden, a section plane) happens inside an operation that is
    # aborted, so there is nothing to undo afterwards; what an abort does not
    # bring back (camera, style, shadows, a scene's tags) is put back by hand,
    # and only where it differs.
    module Stage
      OPTIONS = %w[RenderMode Texture ModelTransparency EdgeDisplayMode EdgeColorMode ForegroundColor DrawSilhouettes SilhouetteWidth
                   DrawDepthQue DrawLineEnds JitterEdges ExtendLines SectionCutFilled SectionDefaultFillColor SectionCutWidth
                   DisplaySectionPlanes DisplaySectionCuts DrawGround DrawHorizon BackgroundColor DisplayText DisplayDims
                   DisplaySketchAxes DisplayWatermarks DisplayFog InactiveHidden].freeze
      WHITE = [255, 255, 255].freeze

      module_function

      # scene: the block opens scenes, which may carry their own hidden pieces.
      def use(model, scene: false, label: 'Plomada: look')
        saved = save(model)
        saved[:hidden] = flags(model) if scene
        begin
          unless model.start_operation(label, true)
            raise Error.new(Codes::SKETCHUP, 'SketchUp refused to start an operation; finish the open edit and retry')
          end

          begin
            yield
          ensure
            model.abort_operation
          end
        ensure
          restore(model, saved)
        end
      end

      def save(model)
        ro = model.rendering_options
        { camera: copy(model.active_view.camera), options: OPTIONS.to_h { |k| [k, ro[k]] }, page: model.pages.selected_page,
          shadows: model.shadow_info['DisplayShadows'], transition: model.options['PageOptions']['ShowTransition'],
          tags: model.layers.map { |l| [l, l.visible?] }, plane: model.entities.active_section_plane }
      end

      def flags(model)
        [model.entities, *model.definitions.map(&:entities)].flat_map { |ents| ents.select { |e| Pick.piece?(e) } }.map { |e| [e, e.hidden?] }
      end

      def restore(model, saved)
        saved[:hidden]&.each { |e, v| e.hidden = v if e.valid? && e.hidden? != v }
        saved[:tags].each { |l, v| l.visible = v if l.valid? && l.visible? != v }
        plane = saved[:plane]&.valid? ? saved[:plane] : nil
        model.entities.active_section_plane = plane unless model.entities.active_section_plane == plane
        saved[:options].each { |k, v| option(model, k, v) unless v.nil? || same?(model.rendering_options[k], v) }
        model.shadow_info['DisplayShadows'] = saved[:shadows] if model.shadow_info['DisplayShadows'] != saved[:shadows]
        page = model.options['PageOptions']
        page['ShowTransition'] = saved[:transition] if page['ShowTransition'] != saved[:transition]
        model.active_view.camera = saved[:camera]
      end

      def same?(a, b) = a.is_a?(Sketchup::Color) ? a.to_a == b.to_a : a == b

      # A rendering option this SketchUp does not take is skipped, not fatal.
      def option(model, key, value)
        model.rendering_options[key] = value
      rescue ArgumentError, TypeError
        nil
      end

      def copy(cam)
        out = Sketchup::Camera.new(cam.eye, cam.target, cam.up, cam.perspective?)
        cam.perspective? ? out.fov = cam.fov : out.height = cam.height
        out.aspect_ratio = cam.aspect_ratio
        out
      end

      # --- what shows ----------------------------------------------------------------------

      # Hides everything but these pieces, level by level; their own tags are switched on.
      def isolate(model, pieces)
        pieces.each { |p| p.chain.each { |e| show(e) } }
        chosen = pieces.to_h { |p| [p.entity.entityID, true] }
        holders = pieces.flat_map { |p| p.chain[0..-2] }.uniq
        around = holders.to_h { |e| [e.entityID, true] }
        [model.entities, *holders.map { |e| e.definition.entities }].uniq.each do |ents|
          ents.to_a.each do |e|
            next if !e.respond_to?(:hidden=) || e.is_a?(Sketchup::SectionPlane) || chosen[e.entityID] || around[e.entityID]

            e.hidden = true unless e.hidden?
          end
        end
      end

      def show(entity)
        entity.hidden = false if entity.hidden?
        layer = entity.layer
        while layer
          layer.visible = true unless layer.visible?
          layer = layer.respond_to?(:folder) ? layer.folder : nil
        end
      end

      def hide(pieces) = pieces.each { |p| p.entity.hidden = true unless p.entity.hidden? }

      def cut(model, point, normal)
        plane = model.entities.add_section_plane([SU.pt(point), Geom::Vector3d.new(*normal)])
        model.entities.active_section_plane = plane
        plane
      end

      # --- how it is drawn --------------------------------------------------------------------

      STYLES = %w[shaded line mono xray].freeze

      # shaded: materials and thin edges. line: black hidden-line drawing on white. mono: shapes without
      # materials. xray: see-through faces. Section cuts filled dark in all of them.
      def style(model, name)
        set = ->(k, v) { option(model, k, v) }
        set.('BackgroundColor', Sketchup::Color.new(*WHITE))
        %w[DrawGround DrawHorizon DisplayText DisplayDims DisplaySectionPlanes DisplaySketchAxes DisplayWatermarks DisplayFog
           DrawDepthQue DrawLineEnds JitterEdges ExtendLines DrawSilhouettes].each { |k| set.(k, false) }
        set.('DisplaySectionCuts', true)
        set.('SectionCutFilled', true)
        set.('SectionDefaultFillColor', Sketchup::Color.new(45, 45, 45))
        set.('SectionCutWidth', 2)
        set.('EdgeDisplayMode', 1)
        set.('EdgeColorMode', 1)
        set.('ForegroundColor', name == 'line' ? Sketchup::Color.new(0, 0, 0) : Sketchup::Color.new(70, 70, 70))
        set.('ModelTransparency', name == 'xray')
        set.('RenderMode', { 'line' => 1, 'mono' => 5 }.fetch(name, 2))
        set.('Texture', %w[shaded xray].include?(name))
        model.shadow_info['DisplayShadows'] = false
      end

      def write(view, path, width, height, line_scale: 1.0)
        opts = { filename: path, width: width, height: height, antialias: true, transparent: false }
        opts[:compression] = 0.9 if path.end_with?('.jpg')
        ok = begin
          view.write_image(opts.merge(line_scale: line_scale))
        rescue ArgumentError
          view.write_image(opts)
        end
        raise Error.new(Codes::SKETCHUP, "SketchUp could not write #{path}: is the folder writable and the window not minimized?") unless ok
      end
    end
  end
end
