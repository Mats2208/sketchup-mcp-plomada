# frozen_string_literal: true

module Plomada
  # What a run did to the model, from two snapshots (su/snapshot.rb) of plain
  # data. No SketchUp here: the facts that need the geometry (faces, solids)
  # come from a probe the caller passes in.
  module Changes
    # One group or component instance. box is [x0, y0, z0, x1, y1, z1] in
    # inches in its parent's coordinates, tr the 16 numbers of its transformation,
    # defn and parent definition ids (parent 0 is the model), entity the live object.
    Item = Struct.new(:id, :name, :tag, :material, :hidden, :tr, :defn, :parent, :box, :entity)
    # One definition: entities directly in it, how many of them are groups or components, placed instances.
    Defn = Struct.new(:id, :name, :group, :size, :nested, :placed, :box)
    # loose is [edges, faces] at the top level; tags is {name => visible}.
    Snap = Struct.new(:items, :defns, :loose, :scenes, :tags, :materials, :top_only) do
      # The (last) instance of a definition.
      def owner(defn) = (@owners ||= items.each_value.to_h { |i| [i.defn, i] })[defn]
      def worlds = (@worlds ||= {})
    end

    ROWS = 12             # rows listed per kind of change
    NAMES = 5             # names listed in one warning
    MM = 25.4
    EPS = 1e-4            # inches; a box that moved less is the same box
    FAR_MM = 2_000_000.0  # a piece larger or farther than this is probably in the wrong unit
    TINY_MM = 1.0
    NOTHING = 'no change seen in groups, components, loose geometry, scenes, tags or materials. Not watched: shadows, ' \
              'style and camera (undo does not revert them)'

    UNSEEN = 'no change seen in groups, components, loose geometry, scenes, tags or materials, but something else ' \
             'may have changed and left an undo step (see undo): the colour of a material, an attribute, a face'

    module_function

    # {created: [ids], deleted: [ids], modified: {id => ['moved', 'geometry', ...]}}: topmost objects only; what
    # is inside a new group belongs to its row.
    def compare(before, after)
      old = before.items
      now = after.items
      created = now.keys.reject { |id| old.key?(id) }
      deleted = old.keys.reject { |id| now.key?(id) }
      touched = {}
      created.each { |id| touched[now[id].parent] = true }
      deleted.each { |id| touched[old[id].parent] = true }
      now.each { |id, n| touched[n.parent] = true if (o = old[id]) && !same_box?(o.box, n.box) }
      geometry = {}
      modified = {}
      now.each do |id, n|
        next unless (o = old[id]) && placed?(after, n.parent)

        what = []
        what << 'renamed' if o.name != n.name
        what << 'tag' if o.tag != n.tag
        what << 'material' if o.material != n.material
        what << (n.hidden ? 'hidden' : 'shown') if o.hidden != n.hidden
        what << 'moved' if o.tr != n.tr
        what << 'component' if swapped?(before.defns[o.defn], after.defns[n.defn])
        key = [o.defn, n.defn]
        geometry[key] = reshaped?(before.defns[o.defn], after.defns[n.defn], touched) unless geometry.key?(key)
        what << 'geometry' if geometry[key]
        modified[id] = what unless what.empty?
      end
      { created: created.select { |id| top?(now[id], before, after) },
        deleted: deleted.select { |id| top?(old[id], before, after) }, modified: modified }
    end

    def top?(item, before, after)
      item.parent.zero? || (before.defns.key?(item.parent) && placed?(after, item.parent))
    end

    def placed?(snap, parent) = parent.zero? || (snap.defns[parent]&.placed || 0).positive?

    def swapped?(old, now) = !old.nil? && !now.nil? && !now.group && old.id != now.id && old.name != now.name

    # The definition's own faces and edges changed (not just the groups inside it). Seen from counts and boxes: an
    # edit that keeps both (a vertex moved inside the box, a painted face) does not show.
    def reshaped?(old, now, touched)
      return false if old.nil? || now.nil?
      return true if old.size - old.nested != now.size - now.nested
      return old.nested != now.nested || !same_box?(old.box, now.box) if old.id != now.id

      !same_box?(old.box, now.box) && !touched[now.id]
    end

    def same_box?(a, b)
      return a.nil? && b.nil? if a.nil? || b.nil?

      a.each_index.all? { |i| (a[i] - b[i]).abs < EPS }
    end

    # The answer's `changes`. probe.call(item, world) -> {faces:, inside:, open: [{name:, text:}], empty: [names],
    # partial: bool, solid: true | false | nil}.
    def report(before, after, probe)
      diff = compare(before, after)
      out = {}
      warnings = []
      rows = rows(diff, before, after)
      facts = probe_all(rows, after, probe)
      %w[created replaced modified deleted].each do |kind|
        list = rows.select { |r| r[:kind] == kind }
        next if list.empty?

        out[kind] = list.first(ROWS).map { |r| row(r, before, after, facts) }
        out["#{kind}_not_listed"] = by_tag(list.drop(ROWS), before, after) if list.size > ROWS
      end
      out['loose_geometry'] = loose(before, after, warnings) if before.loose != after.loose
      named(out, 'scenes', before.scenes, after.scenes)
      named(out, 'tags', before.tags.keys, after.tags.keys)
      named(out, 'materials', before.materials, after.materials)
      out = { 'summary' => summary(rows, out) }.merge(out)
      boxes = rows.flat_map { |r| r[:now].map { |id| world_box(after.items[id], after) } }.compact
      out['box_mm'] = box_mm(union(boxes)) unless boxes.empty?
      warn_shape(rows, after, facts, warnings)
      warn_place(rows, before, after, warnings)
      warnings << 'a big model: only top-level objects were compared' if after.top_only
      out['warnings'] = warnings unless warnings.empty?
      out
    end

    # Same name, tag and parent: one row. Deleted and created again under one name: "replaced", which is what a
    # script that rebuilds its groups does.
    def rows(diff, before, after)
      kept = Hash.new { |h, k| h[k] = { now: [], was: [], what: [] } }
      key = ->(snap, i) { [title(snap, i), i.parent] }
      diff[:created].each { |id| kept[[:swap, *key.call(after, after.items[id])]][:now] << id }
      diff[:deleted].each { |id| kept[[:swap, *key.call(before, before.items[id])]][:was] << id }
      diff[:modified].each do |id, what|
        r = kept[[:edit, what, *key.call(after, after.items[id])]]
        r[:now] << id
        r[:was] << id
        r[:what] = what
      end
      kept.map do |(type, *), r|
        r[:kind] = if type == :edit then 'modified'
                   elsif r[:was].empty? then 'created'
                   elsif r[:now].empty? then 'deleted'
                   else 'replaced'
                   end
        r
      end
    end

    def title(snap, item)
      return item.name unless item.name.empty?

      d = snap.defns[item.defn]
      d.nil? || d.group ? '(unnamed group)' : d.name
    end

    def probe_all(rows, after, probe)
      rows.each_with_object({}) do |r, out|
        next if r[:kind] == 'modified' && !r[:what].include?('geometry')

        r[:now].each { |id| out[id] = probe.call(after.items[id], world(after, after.items[id].parent)) }
      end
    end

    def row(r, before, after, facts)
      snap = r[:now].empty? ? before : after
      ids = r[:now].empty? ? r[:was] : r[:now]
      first = snap.items[ids.first]
      out = { 'name' => title(snap, first) }
      out['count'] = ids.size if ids.size > 1
      out['replaces'] = r[:was].size if r[:kind] == 'replaced' && r[:was].size != r[:now].size
      tags = ids.map { |id| snap.items[id].tag }.uniq
      out['tag'] = tags.size == 1 ? tags.first : tags.first(NAMES)
      out['in'] = snap.defns[first.parent]&.then { |d| parent_name(snap, d) } unless first.parent.zero?
      out['what'] = r[:what] unless r[:what].empty?
      now = union(ids.map { |id| world_box(snap.items[id], snap) }.compact)
      out['box_mm'] = box_mm(now) if now
      if %w[replaced modified].include?(r[:kind])
        old = union(r[:was].map { |id| world_box(before.items[id], before) }.compact)
        out['box_before_mm'] = box_mm(old) if old && now && !same_box?(old, now)
      end
      known = ids.filter_map { |id| facts[id] }
      unless known.empty?
        out['faces'] = known.sum { |f| f[:faces] }
        inside = known.sum { |f| f[:inside] }
        out['groups_inside'] = inside if inside.positive?
        solids = known.map { |f| f[:solid] }.compact
        out['solid'] = solids.all? unless solids.empty?
        out['partly_counted'] = true if known.any? { |f| f[:partial] }
      end
      out['id'] = first.entity.persistent_id if ids.size == 1 && r[:kind] != 'deleted' && first.entity
      out
    end

    def parent_name(snap, defn)
      owner = snap.owner(defn.id)
      return defn.name unless owner
      return title(snap, owner) unless owner.name.empty? && defn.group && !owner.parent.zero?

      above = snap.defns[owner.parent] or return title(snap, owner)
      "#{title(snap, owner)} in #{parent_name(snap, above)}"
    end

    # {tag => objects} of the rows past the listed ones.
    def by_tag(rows, before, after)
      rows.flat_map do |r|
        r[:now].empty? ? r[:was].map { |id| before.items[id].tag } : r[:now].map { |id| after.items[id].tag }
      end.tally
    end

    def summary(rows, out)
      n = Hash.new(0)
      rows.each { |r| n[r[:kind]] += r[:now].empty? ? r[:was].size : r[:now].size }
      parts = %w[created replaced modified deleted].filter_map { |k| "#{n[k]} #{k}" if n[k].positive? }
      parts << 'loose geometry' if out['loose_geometry']
      %w[scenes tags materials].each { |k| parts << k if out[k] }
      parts.empty? ? NOTHING : parts.join(', ')
    end

    def loose(before, after, warnings)
      edges, faces = after.loose
      new_edges = edges - before.loose[0]
      new_faces = faces - before.loose[1]
      if new_edges.positive? || new_faces.positive?
        warnings << "#{new_faces} faces and #{new_edges} edges were drawn loose at the top level of the model, not in a " \
                    'group: they merge with whatever touches them'
      end
      { 'faces' => faces, 'edges' => edges, 'faces_change' => new_faces, 'edges_change' => new_edges }
    end

    def named(out, key, old, now)
      added = now - old
      removed = old - now
      return if added.empty? && removed.empty?

      out[key] = { 'added' => added.first(ROWS), 'removed' => removed.first(ROWS) }.reject { |_, v| v.empty? }
      more = [added.size - ROWS, 0].max + [removed.size - ROWS, 0].max
      out[key]['not_listed'] = more if more.positive?
    end

    def warn_shape(rows, after, facts, warnings)
      open = facts.values.flat_map { |f| f[:open] }
      unless open.empty?
        warnings << "#{open.size} pieces are not closed solids (fine for surfaces, a problem for booleans and " \
                    "sections): #{some(open.map { |o| "#{o[:name]} [#{o[:text]}]" })}"
      end
      empty = facts.values.flat_map { |f| f[:empty] }
      warnings << "#{empty.size} empty groups: #{some(empty)}" unless empty.empty?
      warnings << 'not every new piece was checked (too much geometry); counts are partial' if facts.values.any? { |f| f[:partial] }
      items = rows.reject { |r| r[:kind] == 'modified' }.flat_map { |r| r[:now] }.map { |id| after.items[id] }
      dark = items.select { |i| after.tags[i.tag] == false }.map(&:tag).tally
      dark.each { |tag, n| warnings << "#{n} new objects are on tag #{tag.inspect}, which is hidden: they will not show" }
    end

    def warn_place(rows, before, after, warnings)
      fresh = rows.reject { |r| r[:kind] == 'modified' }.flat_map { |r| r[:now] }.map { |id| after.items[id] }
      return if fresh.empty?

      odd = fresh.select { |i| odd_size?(world_box(i, after)) }
      unless odd.empty?
        warnings << "#{odd.size} new objects are under 1 mm or beyond 2 km, check the units (SketchUp works in inches; " \
                    "use 1000.mm): #{some(odd.map { |i| title(after, i) })}"
      end
      new_ids = fresh.to_h { |i| [i.id, true] }
      parents = fresh.to_h { |i| [i.parent, true] }
      seen = {}
      after.items.each_value { |i| seen[spot(i, after)] = i if i.box && parents[i.parent] && !new_ids[i.id] }
      twins = fresh.select do |i|
        next false unless i.box

        k = spot(i, after)
        seen[k] ? true : (seen[k] = i) && false
      end
      return if twins.empty?

      warnings << "#{twins.size} new objects sit exactly on another of the same shape and size (did the script run " \
                  "twice without erasing its own?): #{some(twins.map { |i| title(after, i) })}"
    end

    def spot(item, snap)
      d = snap.defns[item.defn]
      [item.parent, d&.size, item.box.map { |v| (v * MM).round }]
    end

    def odd_size?(box)
      return false if box.nil?

      mm = box.map { |v| v * MM }
      sides = (0..2).map { |i| mm[i + 3] - mm[i] }
      sides.all? { |s| s < TINY_MM } || mm.any? { |v| v.abs > FAR_MM }
    end

    def some(names)
      list = names.tally.map { |n, c| c > 1 ? "#{n} x#{c}" : n }
      list.size > NAMES ? "#{list.first(NAMES).join(', ')} and #{list.size - NAMES} more" : list.join(', ')
    end

    # --- boxes -------------------------------------------------------------------------

    def union(boxes)
      return nil if boxes.empty?

      (0..2).map { |i| boxes.map { |b| b[i] }.min } + (3..5).map { |i| boxes.map { |b| b[i] }.max }
    end

    def box_mm(box)
      v = box.map do |x|
        r = (x * MM).round(1)
        r == r.to_i ? r.to_i : r
      end
      [v[0, 3], v[3, 3]]
    end

    IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0].freeze

    # The transformation from inside definition +parent+ to the model, or nil when it is placed several times.
    def world(snap, parent)
      return IDENTITY if parent.zero?
      return snap.worlds[parent] if snap.worlds.key?(parent)

      owner = (snap.defns[parent]&.placed || 0) == 1 ? snap.owner(parent) : nil
      above = owner && world(snap, owner.parent)
      snap.worlds[parent] = above && multiply(above, owner.tr)
    end

    def world_box(item, snap)
      return item.box if item.box.nil? || item.parent.zero?

      tr = world(snap, item.parent)
      tr ? union(corners(item.box).map { |p| apply(tr, p) }.map { |p| p + p }) : item.box
    end

    def corners(b) = [b[0], b[3]].product([b[1], b[4]], [b[2], b[5]])

    # Column-major 4 x 4, as Geom::Transformation#to_a gives it.
    def multiply(a, b)
      (0..15).map { |i| (0..3).sum { |k| a[(i % 4) + (4 * k)] * b[(4 * (i / 4)) + k] } }
    end

    def apply(t, p)
      w = (t[3] * p[0]) + (t[7] * p[1]) + (t[11] * p[2]) + t[15]
      (0..2).map { |i| ((t[i] * p[0]) + (t[4 + i] * p[1]) + (t[8 + i] * p[2]) + t[12 + i]) / w }
    end
  end
end
