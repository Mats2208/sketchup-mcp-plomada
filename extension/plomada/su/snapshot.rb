# frozen_string_literal: true

require_relative 'kit'
require_relative '../changes'
require_relative '../clock'

module Plomada
  module SU
    # The state of a model as plain data for Changes. It walks definitions and
    # their instances, never faces or edges, so its cost follows the number of
    # groups and not the size of the geometry.
    module Snapshot
      module_function

      def take(model, top_only: false)
        c = Changes
        items = {}
        defns = {}
        nested = Hash.new(0)
        model.definitions.each do |d|
          next if d.image?

          id = d.entityID
          instances = d.instances
          defns[id] = c::Defn.new(id, d.name, d.group?, d.entities.length, 0, instances.size, box(d.bounds))
          next if top_only

          instances.each { |i| add(items, nested, i, id) }
          return take(model, top_only: true) if items.size > CONFIG[:changes_max_objects]
        end
        if top_only
          model.entities.each do |e|
            add(items, nested, e, e.definition.entityID) if e.is_a?(Sketchup::Group) || e.is_a?(Sketchup::ComponentInstance)
          end
        end
        nested.each { |id, n| defns[id].nested = n if defns[id] }
        c::Snap.new(items, defns, loose(model, nested[0]), model.pages.map(&:name),
                    model.layers.to_h { |l| [l.name, l.visible?] }, model.materials.map(&:name), top_only)
      end

      # A full snapshot cut down to the top level, to compare it with one that had to stop there.
      def flatten!(snap)
        snap.items.select! { |_, i| i.parent.zero? }
        snap.defns.each_value { |d| d.nested = 0 }
      end

      def add(items, nested, inst, defn)
        parent = inst.parent
        pid = parent.is_a?(Sketchup::ComponentDefinition) ? parent.entityID : 0
        nested[pid] += 1
        id = inst.entityID
        items[id] = Changes::Item.new(id, inst.name, inst.layer.name, inst.material&.name, inst.hidden?,
                                      inst.transformation.to_a, defn, pid, box(inst.bounds), inst)
      end

      def box(bounds)
        bounds.empty? ? nil : bounds.min.to_a + bounds.max.to_a
      end

      # [edges, faces] drawn straight in the model; counted only when something other than groups is there.
      def loose(model, groups)
        ents = model.entities
        return [0, 0] if ents.length <= groups

        [ents.grep(Sketchup::Edge).size, ents.grep(Sketchup::Face).size]
      end

      # The probe Changes.report asks about each new or reshaped object: counts, open pieces and empty groups, down
      # through its groups, each definition walked once. It stops at changes_probe_ms or changes_probe_entities.
      class Probe
        def initialize(config = CONFIG)
          @until = Clock.now_ms + config[:changes_probe_ms]
          @left = config[:changes_probe_entities]
          @memo = {}
        end

        def call(item, world) = visit(item.entity, world, nil)

        private

        def visit(inst, world, within)
          defn = inst.definition
          return @memo[defn.entityID].merge(open: [], empty: []) if @memo.key?(defn.entityID)

          name = title(inst, defn, within)
          out = { faces: 0, inside: 0, open: [], empty: [], partial: false, solid: nil }
          size = defn.entities.length
          if size > @left || Clock.now_ms > @until
            return out.merge(partial: true)
          end

          @left -= size
          edges = []
          defn.entities.each do |e|
            case e
            when Sketchup::Face then out[:faces] += 1
            when Sketchup::Edge then edges << e
            when Sketchup::Group, Sketchup::ComponentInstance
              sub = visit(e, world && Changes.multiply(world, inst.transformation.to_a), name)
              out[:faces] += sub[:faces]
              out[:inside] += 1 + sub[:inside]
              out[:open].concat(sub[:open])
              out[:empty].concat(sub[:empty])
              out[:partial] ||= sub[:partial]
            end
          end
          out[:empty] << name if size.zero?
          if out[:faces].positive? && out[:inside].zero?
            out[:solid] = inst.manifold?
            out[:open] << { name: name, text: openness(edges, world, inst) } unless out[:solid] || flat?(defn)
          end
          @memo[defn.entityID] = out
        end

        # Without a name of its own, a group goes by the one it is in.
        def title(inst, defn, within)
          return inst.name unless inst.name.empty?
          return defn.name unless defn.group?
          return '(unnamed group)' unless within

          within.start_with?('unnamed group in ') ? within : "unnamed group in #{within}"
        end

        # A single sheet (a lawn, a pavement, a pane) is not a broken solid.
        def flat?(defn)
          b = defn.bounds
          [b.width, b.height, b.depth].min.to_f < Changes::EPS
        end

        # Why a piece is not a solid and where to look first.
        def openness(edges, world, inst)
          kinds = edges.group_by { |e| [e.faces.size, 3].min }
          parts = []
          parts << "#{kinds[1].size} open edges" if kinds[1]
          parts << "#{kinds[3].size} edges shared by 3 or more faces" if kinds[3]
          parts << "#{kinds[0].size} edges without a face" if kinds[0]
          bad = (kinds[1] || kinds[3] || kinds[0])&.first
          return 'SketchUp does not count it as a solid' unless bad

          if world
            p = Changes.apply(Changes.multiply(world, inst.transformation.to_a), bad.start.position.to_a)
            parts << "first at #{p.map { |v| (v * Changes::MM).round }.inspect} mm"
          end
          parts.join(', ')
        end
      end
    end
  end
end
