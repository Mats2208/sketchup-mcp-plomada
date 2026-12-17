# frozen_string_literal: true

require_relative 'pick'
require_relative '../geometry'

module Plomada
  module SU
    # The lines a horizontal cut leaves, per piece, in world mm: what compare
    # (in the bridge) lays over a drawing. Straight from the faces, so it is exact.
    module Slice
      MAX_CUTS = 12
      MAX_SEGMENTS = 200_000
      HAIR = 0.013 # mm off the asked height, so the cut does not run along a face

      module_function

      def run(model, params)
        cuts = params['z']
        raise InvalidParams, "z must be a list of 1 to #{MAX_CUTS} heights in mm" unless cuts.is_a?(Array) && cuts.size.between?(1, MAX_CUTS) && cuts.all?(Numeric)

        roots = params['what'].nil? ? Pick.top(model) : Pick.find(model, params['what'], 'what')
        loops = {}
        count = 0
        out = cuts.map { |z| { 'z' => z, 'pieces' => [] } }
        Pick.walk(roots) do |p|
          box = p.shown ? Pick.box(p) : nil
          next false unless box

          mine = cuts.each_index.select { |i| cuts[i].between?(box[2] - 1, box[5] + 1) }
          next false if mine.empty?

          flat = loops[p.defn.entityID] ||= p.defn.entities.grep(Sketchup::Face).map { |f| f.loops.map { |l| l.vertices.map(&:position) } }
          next true if flat.empty?

          world = flat.map { |f| f.map { |l| l.map { |q| SU.to_mm(q.transform(p.tr)) } } }
          mine.each do |i|
            segs = world.flat_map { |f| Geometry.slice_loops(f, cuts[i] + HAIR) }
            next if segs.empty?

            raise InvalidParams, 'too much geometry in this cut; name the pieces to compare (what)' if (count += segs.size) > MAX_SEGMENTS

            out[i]['pieces'] << { 'piece' => p.path, 'tag' => Pick.worn(p), 'segments' => segs.map { |s| s.map { |v| v.round(2) } } }
          end
          true
        end
        { 'cuts' => out }
      end
    end
  end
end
