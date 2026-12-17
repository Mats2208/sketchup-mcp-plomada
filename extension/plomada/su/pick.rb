# frozen_string_literal: true

require_relative 'kit'
require_relative '../selector'

module Plomada
  module SU
    # Finds pieces (groups and components, at any depth) in any model, by the
    # selectors of selector.rb, and reads their geometry in world mm.
    module Pick
      # names: the titles from the top level down to the piece; chain: the same entities;
      # tr: from inside the piece to the model; shown: it and everything above it is visible.
      Piece = Struct.new(:entity, :names, :chain, :tr, :shown) do
        def path = names.join('/')
        def name = names.last
        def tag = entity.layer.name
        def defn = entity.definition
        def depth = chain.size
      end

      MAX_PIECES = 60_000
      UNNAMED = '(unnamed group)'

      module_function

      def piece?(e) = e.is_a?(Sketchup::Group) || e.is_a?(Sketchup::ComponentInstance)

      def title(e)
        return e.name unless e.name.empty?

        e.is_a?(Sketchup::Group) ? UNNAMED : e.definition.name
      end

      # How an observation calls a piece: its path, and for one without a name, its container, id and size, so it can be
      # told from its twins and picked ("id:123").
      def label(piece, box = nil)
        named = piece.names.rindex { |n| n != UNNAMED }
        return piece.path if named == piece.names.size - 1

        inside = named ? " in #{piece.names[0..named].join('/')}" : ''
        size = box && " (#{(0..2).map { |i| (box[i + 3] - box[i]).round }.join(' x ')} mm)"
        "unnamed group id:#{piece.entity.persistent_id}#{inside}#{size}"
      end

      # The path down to the last name around a piece, itself left out when it is a part of something.
      def holder(piece)
        around = piece.names[0..-2].reverse.drop_while { |n| n == UNNAMED }.reverse
        around.empty? ? piece.path : around.join('/')
      end

      # The tag that rules a piece: its own, or the nearest one around it when it has none.
      def worn(piece)
        own = piece.chain.reverse.find { |e| !%w[Layer0 Untagged].include?(e.layer.name) }
        own ? own.layer.name : piece.tag
      end

      def visible?(e) = !e.hidden? && tag_on?(e.layer)

      # A tag shows only when the tag folders around it do too.
      def tag_on?(layer)
        return false unless layer.visible?

        folder = layer.respond_to?(:folder) ? layer.folder : nil
        while folder
          return false unless folder.visible?

          folder = folder.folder
        end
        true
      end

      def piece(e, above = nil)
        Piece.new(e, (above ? above.names : []) + [title(e)], (above ? above.chain : []) + [e],
                  above ? above.tr * e.transformation : e.transformation, (above.nil? || above.shown) && visible?(e))
      end

      def top(model) = model.entities.select { |e| piece?(e) }.map { |e| piece(e) }
      def children(piece) = piece.defn.entities.select { |e| piece?(e) }.map { |e| piece(e, piece) }

      # Depth first. The block answers false to stay out of a piece.
      def walk(pieces, left = [MAX_PIECES], &block)
        pieces.each do |p|
          raise InvalidParams, "more than #{MAX_PIECES} pieces to look at; narrow it down" if (left[0] -= 1).negative?

          walk(children(p), left, &block) unless block.call(p) == false
        end
      end

      # The topmost pieces each selector names. One that names nothing is an error that says what there is.
      def find(model, selectors, path)
        rules = Selector.list(selectors, path)
        found = rules.to_h { |r| [r, []] }
        seek(top(model), rules, found, [MAX_PIECES])
        found.each do |r, list|
          raise InvalidParams, "#{path}: nothing is called #{r.text.inspect}. #{hint(model, r)}" if list.empty?
        end
        found.values.flatten(1).uniq { |p| p.chain.map(&:entityID) }
      end

      def seek(pieces, rules, found, left)
        pieces.each do |p|
          raise InvalidParams, "more than #{MAX_PIECES} pieces to look at; narrow it down" if (left[0] -= 1).negative?

          hits = rules.select { |r| r.match?(p.names, p.tag, p.entity.persistent_id) }
          hits.each { |r| found[r] << p }
          rest = rules - hits
          seek(children(p), rest, found, left) unless rest.empty?
        end
      end

      def hint(model, rule)
        near = []
        tops = top(model)
        walk(tops) do |p|
          near << p.path if near.size < 8 && rule.near?(p.name)
          near.size < 8
        end
        return "Near it: #{near.uniq.join(', ')}" unless near.empty?

        names = tops.map(&:name).tally.map { |n, c| c > 1 ? "#{n} x#{c}" : n }
        tags = tops.map(&:tag).uniq
        "At the top level: #{names.first(20).join(', ')}#{' ...' if names.size > 20}. Tags: #{tags.join(', ')}"
      end

      # --- boxes, [x0, y0, z0, x1, y1, z1] in world mm -------------------------------------

      # From the box of the definition: exact unless the piece is rotated, then never too small.
      def box(piece) = box_of(piece.defn.bounds, piece.tr)

      def box_of(bounds, transform)
        return nil if bounds.empty?

        turned_box(bounds.min.to_a, bounds.max.to_a, transform.to_a)
      end

      # The box around a turned box: its centre moved, its half sides spread over the axes. Floats only: this runs
      # for every face of a model.
      def turned_box(lo, hi, m)
        w = m[15].zero? ? 1.0 : m[15]
        c = [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2]
        e = [(hi[0] - lo[0]) / 2, (hi[1] - lo[1]) / 2, (hi[2] - lo[2]) / 2]
        mid = (0..2).map { |i| ((m[i] * c[0]) + (m[4 + i] * c[1]) + (m[8 + i] * c[2]) + m[12 + i]) / w * 25.4 }
        out = (0..2).map { |i| ((m[i].abs * e[0]) + (m[4 + i].abs * e[1]) + (m[8 + i].abs * e[2])) / w.abs * 25.4 }
        [mid[0] - out[0], mid[1] - out[1], mid[2] - out[2], mid[0] + out[0], mid[1] + out[1], mid[2] + out[2]]
      end

      def union(boxes)
        boxes = boxes.compact
        return nil if boxes.empty?

        (0..2).map { |a| boxes.map { |b| b[a] }.min } + (3..5).map { |a| boxes.map { |b| b[a] }.max }
      end

      # The box of what is inside a piece and shows, hidden tags left out.
      def shown_box(piece)
        return nil unless piece.shown
        return box(piece) if children(piece).all?(&:shown)

        loose = piece.defn.entities.reject { |e| piece?(e) }
        union(children(piece).map { |c| shown_box(c) } + loose.map { |e| e.respond_to?(:bounds) ? box_of(e.bounds, piece.tr) : nil })
      end

      def loose_box(model)
        union(model.entities.grep(Sketchup::Edge).map { |e| box_of(e.bounds, IDENTITY) })
      end

      # --- geometry ------------------------------------------------------------------------

      # Triangles [[x, y, z] * 3] in world mm of a piece and what is inside it. nil past +limit+.
      def triangles(piece, limit, only_shown: true, cache: {})
        out = []
        walk([piece]) do |p|
          next false if only_shown && !p.shown && !p.equal?(piece)

          out.concat(own_triangles(p, cache))
          return nil if out.size > limit

          true
        end
        out
      end

      # Of the faces directly in a piece.
      def own_triangles(piece, cache = {})
        cache[piece.chain.map(&:entityID)] ||= begin
          tr = piece.tr
          piece.defn.entities.grep(Sketchup::Face).flat_map { |f| cut(f) }.map { |t| t.map { |p| SU.to_mm(p.transform(tr)) } }
        end
      end

      def cut(face)
        mesh = face.mesh(0)
        mesh.polygons.map { |poly| poly.map { |i| mesh.point_at(i.abs) } }
      end
    end
  end
end
