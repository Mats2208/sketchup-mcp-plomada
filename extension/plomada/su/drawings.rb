# frozen_string_literal: true

require 'fileutils'
require_relative 'kit'
require_relative 'storeys'
require_relative 'stage'
require_relative '../jobs'
require_relative '../geometry'

module Plomada
  module SU
    # The 2D drawings of any model as images: a plan cut per level and one of
    # the whole plot, four elevations, sections and axonometrics, each in a
    # textured ("render") and a black line ("linea") style, every orthographic
    # view at the same px per metre. The levels are the ones given, else the
    # storeys Plomada built, else the floors found in the geometry. One image
    # per job step, each on a Stage: the model stays as it was.
    module Drawings
      KINDS = %w[plans elevations sections axonometrics].freeze
      STYLES = %w[render line].freeze
      SITE = %w[terrain room site].freeze
      PX_PER_M = 110.0
      MIN_PX_PER_M = 10.0
      FLOOR_SHARE = 0.15   # of the largest floor, to count as one
      FLOOR_APART = 2000.0 # mm between two floors
      STANDS_MM = 1000.0

      module_function

      def job(params, ctx)
        model = ctx.model
        dir = Plan.text(params['dir'], 'dir').tr('\\', '/')
        kinds = list(params['views'], 'views', KINDS)
        styles = list(params['styles'], 'styles', STYLES)
        cut = params['cut_height'].nil? ? 1200.0 : Plan.positive(params['cut_height'], 'cut_height', 10_000.0)
        out = { 'dir' => dir }
        set = subjects(model, params, out)
        levels = levels(model, params['levels'], set, out)
        building = set[:building]
        plot = set[:plot]
        top = building[5]
        px_per_m = out['px_per_m'] = scale(params['px_per_m'], plot)
        ground, ground_cut = ground(model, set, levels)
        flat = ->(b) { [b[0, 2], b[3, 2]] }

        views = []
        if kinds.include?('plans')
          levels.each { |s| views << Geometry.plan_drawing("planta_#{s['name']}", flat.(building), s['elevation'] + cut, px_per_m) }
          views << Geometry.plan_drawing('planta_lote', flat.(plot), levels.first['elevation'] + cut, px_per_m) if set[:plomada]
          views << Geometry.plan_drawing('planta_techos', flat.(plot), plot[5], px_per_m).merge(section: nil) unless set[:plomada]
        end
        if kinds.include?('elevations')
          Geometry.elevation_drawings(flat.(building), ground, top, ground_cut, px_per_m)
                  .each { |v| views << v.merge(hide: set[:site] + set[:around]) }
        end
        if kinds.include?('sections')
          sections(params['sections'], flat.(building)).each do |sp|
            views << Geometry.section_drawing("corte_#{Geometry.drawing_slug(sp[:name])}", sp[:axis], sp[:at], sp[:look], flat.(plot),
                                              plot[2], top, px_per_m).merge(hide: set[:around])
          end
        end
        if kinds.include?('axonometrics')
          last = levels.last
          views << axonometric('axonometria', plot, nil, set[:around])
          views << axonometric('axonometria_seccionada', plot, last['elevation'] + last['height'] - 600.0, set[:around])
          # One per level, cut where its plan is cut and framed on the building, not the plot: the 45-degree
          # cutaway a set of drawings uses to show every floor's rooms and furniture.
          levels.each { |s| views << axonometric("axonometria_seccionada_#{s['name']}", building, s['elevation'] + cut, set[:around]) }
        end
        build_job(model, dir, views, styles, set, out)
      end

      def list(value, path, allowed)
        return allowed.dup if value.nil?
        raise InvalidParams, "#{path} must be a list drawn from #{allowed.join(', ')}" unless value.is_a?(Array) && !value.empty?

        value.map { |v| Plan.choice(v, path, allowed) }.uniq
      end

      # What is drawn and framed. Trees and cars Plomada placed, its lawn and anything that dwarfs the rest stay
      # out of the frame; hide and fit are the agent's word over that.
      def subjects(model, params, out)
        gone = params['hide'] ? Pick.find(model, params['hide'], 'hide').map(&:chain) : []
        figures = SU.stray_figures(model)
        tops = Pick.top(model).reject { |p| figures.include?(p.entity) || gone.include?(p.chain) }
        boxes = tops.to_h { |p| [p, Pick.shown_box(p)] }.compact
        raise InvalidParams, 'nothing to draw: the model shows no group or component' if boxes.empty?

        plomada = boxes.keys.any? { |p| SU.kind(p.entity) == 'walls' }
        built = boxes.reject { |p, _| SITE.include?(SU.kind(p.entity)) }
        built = boxes if built.empty?
        keys = Geometry.shot_subject(built)
        around = built.keys - keys
        building = Pick.union(keys.map { |p| boxes[p] })
        building = fit(model, params['fit']) if params['fit']
        plot = params['fit'] ? building : Pick.union((boxes.keys - around).reject { |p| %w[terrain room].include?(SU.kind(p.entity)) }.map { |p| boxes[p] })
        standing = around.select { |p| boxes[p][5] > building[2] + STANDS_MM }
        out['warnings'] = ["not framed, it dwarfs the rest: #{around.map(&:name).uniq.first(5).join(', ')} (use fit to choose)"] unless around.empty?
        site = boxes.keys.select { |p| SU.kind(p.entity) == 'site' && %w[object fence].include?(p.entity.get_attribute(DICT, 'site_kind')) }
        { building: building, plot: plot, plomada: plomada, tops: keys, around: standing.map(&:entity), site: site.map(&:entity),
          gone: gone.map(&:last) + figures }
      end

      def fit(model, value)
        if value.is_a?(Array) && value.size == 2 && value.all?(Array)
          a, b = value.each_with_index.map { |p, i| Look.point(p, "fit[#{i}]") }
          return (0..2).map { |i| [a[i], b[i]].min } + (0..2).map { |i| [a[i], b[i]].max }
        end
        Pick.union(Pick.find(model, value, 'fit').map { |p| Pick.box(p) })
      end

      # [{'name', 'elevation', 'height'}] from the lowest up.
      def levels(model, given, set, out)
        if given
          raise InvalidParams, 'levels must be a list of {name, elevation, height}' unless given.is_a?(Array) && !given.empty? && given.all?(Hash)

          out['levels_from'] = 'given'
          found = given.each_with_index.map do |l, i|
            { 'name' => Geometry.drawing_slug(Plan.text(l['name'], "levels[#{i}].name")), 'elevation' => Plan.number(l['elevation'], "levels[#{i}].elevation"),
              'height' => l['height'].nil? ? nil : Plan.positive(l['height'], "levels[#{i}].height") }
          end
        else
          found = Storeys.list(model)
          out['levels_from'] = 'the storeys Plomada built'
          if found.empty?
            found = floors(set)
            out['levels_from'] = 'guessed from the large floors in the model; give levels if they are wrong'
          end
        end
        found = found.sort_by { |l| l['elevation'] }
        found.each_with_index do |l, i|
          l['height'] ||= found[i + 1] ? found[i + 1]['elevation'] - l['elevation'] : CONFIG[:storey_height_mm]
        end
        out['levels'] = found.map { |l| { 'name' => l['name'], 'elevation' => l['elevation'].round(1) } }
        found
      end

      # The heights with much level surface, the top ones left out as roofs. A guess, and the answer says so.
      def floors(set)
        area = Hash.new(0.0)
        Pick.walk(set[:tops]) do |p|
          next false unless p.shown

          p.defn.entities.grep(Sketchup::Face).each do |f|
            n = f.normal.transform(p.tr)
            next unless n.z.abs > 0.999

            area[(SU.mm(f.vertices[0].position.transform(p.tr).z) / 50).round * 50.0] += f.area(p.tr) * 645.16
          end
          true
        end
        Geometry.floor_levels(area, set[:building][5], share: FLOOR_SHARE, apart: FLOOR_APART)
                .each_with_index.map { |z, i| { 'name' => format('N%02d', i), 'elevation' => z } }
      end

      def scale(given, plot)
        long = [plot[3] - plot[0], plot[4] - plot[1], plot[5] - plot[2]].max + (2 * Geometry::DRAWING_MARGIN_MM) + 1000.0
        return Plan.positive(given, 'px_per_m', 400.0) unless given.nil?

        most = Geometry::DRAWING_MAX_PX * 1000.0 / long
        raise InvalidParams, "the model is #{(long / 1000).round} m across: too large for a drawing set; use fit or hide" if most < MIN_PX_PER_M

        most < PX_PER_M ? most.floor.to_f : PX_PER_M
      end

      def ground(model, set, levels)
        return [set[:building][2], set[:building][2] - 10.0] unless set[:plomada]

        lowest = Storeys.list(model).first || levels.first
        settings = PlanReader.storey_settings(model, lowest['name'])
        ground = lowest['elevation'] - (settings['slab'] == false ? 0.0 : settings.fetch('slab_thickness', CONFIG[:slab_thickness_mm]).to_f)
        terrain = model.entities.grep(Sketchup::Group).find { |g| g.valid? && SU.kind(g) == 'terrain' }
        [ground, (terrain ? SU.to_mm(terrain.bounds.min)[2] : ground) - 10.0]
      end

      def sections(value, box)
        specs = value.nil? || value.empty? ? Geometry.default_sections(box) : value
        raise InvalidParams, 'sections must be a list of {name, axis, at, look}' unless specs.is_a?(Array)

        specs.each_with_index.map do |sp, i|
          raise InvalidParams, "sections[#{i}] must be an object {name, axis, at, look}" unless sp.is_a?(Hash)

          { name: Plan.text(sp['name'], "sections[#{i}].name"), axis: Plan.choice(sp['axis'], "sections[#{i}].axis", %w[x y]),
            at: Plan.number(sp['at'], "sections[#{i}].at"), look: Plan.choice(sp['look'], "sections[#{i}].look", Geometry::LOOKS.keys) }
        end
      end

      def axonometric(name, box, cut_z, around)
        v = Geometry.axonometric_drawing(name, [box[0, 2], box[3, 2]], 3000, 2000, cut_z: cut_z)
        dir = Geometry.unit3(Geometry.sub3(v[:eye], v[:target]))
        seen = cut_z ? box[0, 5] + [[cut_z, box[2] + 1].max] : box
        v.merge(Geometry.shot_axonometric(dir, seen, 1.5)).merge(hide: around)
      end

      def build_job(model, dir, views, styles, set, out)
        files = []
        hidden = set[:gone] + labels(model)
        units = [['prepare', -> { FileUtils.mkdir_p(dir) }]]
        views.each do |v|
          styles.each do |style|
            units << ["#{v[:name]} #{style}", lambda {
              path = File.join(dir, "#{v[:name]}_#{style == 'render' ? 'render' : 'linea'}.png")
              Stage.use(model) do
                (hidden + (v[:hide] || [])).each { |e| e.hidden = true if e.valid? && !e.hidden? }
                Stage.cut(model, v[:section][:point], v[:section][:normal]) if v[:section]
                look(model, style, v[:name].start_with?('axonometria'))
                c = Sketchup::Camera.new(SU.pt(v[:eye]), SU.pt(v[:target]), Geom::Vector3d.new(*v[:up]), false)
                c.height = v[:height_mm].mm
                model.active_view.camera = c
                Stage.write(model.active_view, path, v[:width_px], v[:height_px], line_scale: 2.0)
              end
              files << { 'name' => v[:name], 'style' => style, 'path' => path, 'width' => v[:width_px], 'height' => v[:height_px],
                         'px_per_m' => v[:fit] ? nil : out['px_per_m'] }
            }]
          end
        end
        UnitJob.new('Plomada: export drawings', units, operation: false) { out.merge('images' => files) }
      end

      # render: textured, soft default shading, shadows on the axonometrics only;
      # line: hidden-line drawing, black edges on white. Section cuts filled dark.
      def look(model, style, shadows)
        set = ->(k, v) { Stage.option(model, k, v) }
        set.('BackgroundColor', Sketchup::Color.new(255, 255, 255))
        set.('DrawGround', false)
        set.('DrawHorizon', false)
        set.('DisplayText', false)
        set.('DisplaySectionPlanes', false)
        set.('DisplaySectionCuts', true)
        set.('SectionCutFilled', true)
        set.('SectionDefaultFillColor', Sketchup::Color.new(30, 30, 28))
        set.('SectionCutWidth', 8)
        set.('EdgeColorMode', 1)
        set.('ForegroundColor', Sketchup::Color.new(0, 0, 0))
        set.('DrawSilhouettes', true)
        set.('SilhouetteWidth', 3)
        if style == 'render'
          set.('RenderMode', 2)
          set.('Texture', true)
          model.shadow_info['DisplayShadows'] = shadows
        else
          set.('RenderMode', 1)
          model.shadow_info['DisplayShadows'] = false
        end
      end

      def labels(model) = model.entities.to_a.select { |e| e.respond_to?(:layer) && e.layer.name == 'Ambientes' }
    end
  end
end
