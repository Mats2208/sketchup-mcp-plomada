# frozen_string_literal: true

require_relative 'test_helper'
require 'plomada/changes'

# The before/after comparison on plain snapshots (boxes in inches).
class TestChanges < Minitest::Test
  C = Plomada::Changes
  T0 = C::IDENTITY
  BOX = [0, 0, 0, 10, 10, 10].freeze
  FINE = ->(_i, _w) { { faces: 6, inside: 0, open: [], empty: [], partial: false, solid: true } }

  def at(x) = [*T0[0, 12], x.to_f, 0.0, 0.0, 1.0]

  def item(id, name, defn: id, parent: 0, box: BOX, tr: T0, tag: 'Casa')
    C::Item.new(id, name, tag, nil, false, tr, defn, parent, box.map(&:to_f), nil)
  end

  def snap(items, defns: {}, loose: [0, 0], tags: { 'Casa' => true }, scenes: [], materials: [])
    ds = items.to_h { |i| [i.defn, C::Defn.new(i.defn, "Group##{i.defn}", true, 18, 0, 1, BOX.map(&:to_f))] }
    defns.each { |id, changes| changes.each { |k, v| ds[id][k] = v } }
    C::Snap.new(items.to_h { |i| [i.id, i] }, ds, loose, scenes, tags, materials, false)
  end

  def report(before, after, probe = FINE) = C.report(before, after, probe)

  def test_nothing_changed
    assert_equal({ 'summary' => 'no change seen in the model' }, report(snap([item(1, 'muro')]), snap([item(1, 'muro')])))
  end

  def test_created_rows_fold_by_name
    now = (1..56).map { |i| item(i, 'barrote', box: [i * 10, 0, 0, (i * 10) + 1, 1, 40]) } + [item(99, 'losa')]
    out = report(snap([]), snap(now))
    assert_equal '57 created', out['summary']
    assert_equal 2, out['created'].size
    row = out['created'].first
    assert_equal ['barrote', 56, 'Casa', 336, true], row.values_at('name', 'count', 'tag', 'faces', 'solid')
    assert_equal [[254, 0, 0], [14_249.4, 25.4, 1016]], row['box_mm']
    refute out.key?('warnings')
  end

  def test_a_group_rebuilt_under_its_name_is_replaced
    out = report(snap([item(1, 'muros')]), snap([item(2, 'muros', box: [0, 0, 0, 20, 10, 10])]))
    assert_equal '1 replaced', out['summary']
    assert_equal [[0, 0, 0], [254, 254, 254]], out['replaced'][0]['box_before_mm']
    assert_equal [[0, 0, 0], [508, 254, 254]], out['replaced'][0]['box_mm']
  end

  def test_modified_says_what
    before = snap([item(1, 'a'), item(2, 'b'), item(3, 'c')])
    after = snap([item(1, 'a', tr: at(5), box: [5, 0, 0, 15, 10, 10]), item(2, 'b', tag: 'Losas'), item(3, 'c')],
                 defns: { 3 => { size: 30 } })
    out = report(before, after)
    assert_equal '3 modified', out['summary']
    assert_equal([['moved'], ['tag'], ['geometry']], out['modified'].map { |r| r['what'] })
    assert_equal([nil, nil, 6], out['modified'].map { |r| r['faces'] }, 'only a reshaped one is looked into')
  end

  def test_a_new_piece_in_an_old_group_is_reported_in_world_coordinates
    before = snap([item(1, 'casa', tr: at(100), box: [100, 0, 0, 110, 10, 10])])
    after = snap([item(1, 'casa', tr: at(100), box: [100, 0, 0, 110, 10, 20]),
                  item(2, 'puerta', parent: 1, box: [0, 0, 0, 1, 1, 20])],
                 defns: { 1 => { size: 19, nested: 1, box: [0.0, 0.0, 0.0, 10.0, 10.0, 20.0] } })
    out = report(before, after)
    assert_equal '1 created', out['summary'], 'the parent only holds the new piece'
    assert_equal 'casa', out['created'][0]['in']
    assert_equal [[2540, 0, 0], [2565.4, 25.4, 508]], out['created'][0]['box_mm']
  end

  def test_what_is_inside_a_new_group_is_not_listed_apart
    out = report(snap([]), snap([item(1, 'casa'), item(2, 'muro', parent: 1)]))
    assert_equal(['casa'], out['created'].map { |r| r['name'] })
  end

  def test_what_hangs_from_an_erased_group_is_not_reported
    before = snap([item(1, 'casa'), item(2, 'muro', parent: 1)])
    after = snap([item(2, 'muro', parent: 1)])
    after.defns[1] = C::Defn.new(1, 'Group#1', true, 1, 1, 0, nil)
    out = report(before, after)
    assert_equal '1 deleted', out['summary']
    assert_equal(['casa'], out['deleted'].map { |r| r['name'] })
  end

  def test_warnings
    probe = lambda do |i, _w|
      case i.name
      when 'roto' then FINE.call(i, nil).merge(solid: false, open: [{ name: 'roto', text: '3 open edges' }])
      when 'vacio' then FINE.call(i, nil).merge(faces: 0, solid: nil, empty: ['vacio'])
      else FINE.call(i, nil)
      end
    end
    tags = { 'Casa' => true, 'Oculto' => false }
    after = snap([item(1, 'mesa'), item(2, 'mesa'), item(3, 'roto', box: [50, 0, 0, 60, 1, 1]),
                  item(4, 'vacio', box: [70, 0, 0, 71, 1, 1], tag: 'Oculto'), item(5, 'mm', box: [0, 0, 0, 200_000, 5, 5])],
                 loose: [4, 1], tags: tags)
    text = report(snap([item(1, 'mesa')], tags: tags), after, probe)['warnings'].join("\n")
    assert_match(/1 faces and 4 edges were drawn loose/, text)
    assert_match(/not closed solids.*roto \[3 open edges\]/, text)
    assert_match(/1 empty groups: vacio/, text)
    assert_match(/tag "Oculto", which is hidden/, text)
    assert_match(/beyond 2 km.*: mm$/, text)
    assert_match(/1 new objects sit exactly on another.*: mesa/, text)
  end

  def test_scenes_tags_materials_and_the_rows_past_the_limit
    now = (1..20).map { |i| item(i, "p#{i}", box: [i * 20, 0, 0, (i * 20) + 1, 1, 1]) }
    out = report(snap([], scenes: ['A']), snap(now, scenes: ['B'], materials: ['P_x'], tags: { 'Casa' => true, 'N' => true }))
    assert_equal '20 created, scenes, tags, materials', out['summary']
    assert_equal 12, out['created'].size
    assert_equal({ 'Casa' => 8 }, out['created_not_listed'])
    assert_equal({ 'added' => ['B'], 'removed' => ['A'] }, out['scenes'])
  end

  def test_thousands_of_groups_are_quick
    many = (1..20_000).map { |i| item(i, "g#{i}", box: [i, 0, 0, i + 1, 1, 1]) }
    before = snap(many)
    after = snap(many + [item(30_000, 'nuevo', box: [-9, 0, 0, -8, 1, 1])])
    t0 = Process.clock_gettime(Process::CLOCK_MONOTONIC)
    assert_equal '1 created', report(before, after)['summary']
    assert_operator Process.clock_gettime(Process::CLOCK_MONOTONIC) - t0, :<, 2.0
  end
end
