# frozen_string_literal: true

require_relative 'test_helper'

# Railings that climb and leaves that slide or stand open: closed pieces, where they have to be.
class TestGeometryStairRailings < Minitest::Test
  G = Plomada::Geometry

  def stair(kind, turn = 'left', risers = 16)
    { 'start' => [0.0, 0.0], 'width' => 1000.0, 'going' => 280.0, 'risers' => risers, 'riser_height' => 175.0, 'direction_deg' => 0.0,
      'kind' => kind, 'turn' => turn }
  end

  # Every edge used once in each direction: a closed surface, all of it facing one way.
  def assert_closed(faces, name)
    key = ->(p) { p.map { |v| (v * 100).round } }
    used = Hash.new(0)
    faces.each { |f| f.each_index { |i| used[[key.(f[i]), key.(f[(i + 1) % f.size])]] += 1 } }
    open = used.reject { |(a, b), n| n == 1 && used[[b, a]] == 1 }
    assert_empty open, "#{name} is not closed"
    assert_operator G.loops_volume(faces), :>, 0, name
  end

  def test_the_side_of_a_straight_stair_is_its_nosing_line
    sides = G.stair_sides(stair('straight'))
    assert_equal [[0.0, 450.0, 175.0], [4200.0, 450.0, 2800.0]], sides['left'].map { |p| p.map { |v| v.round(6) } }
    assert_equal [-450.0, -450.0], sides['right'].map { |p| p[1].round(6) }
  end

  def test_sides_climb_from_the_first_nosing_to_the_floor_and_never_come_down
    %w[l u].product(%w[left right], [8, 15, 16]).each do |kind, turn, risers|
      rec = stair(kind, turn, risers)
      foot = G.stair_layout(rec)[:footprint]
      G.stair_sides(rec).each do |side, line|
        what = "#{kind} #{turn} #{risers} #{side}"
        assert_in_delta 175.0, line[0][2], 1e-6, what
        assert_in_delta risers * 175.0, line[-1][2], 1e-6, what
        line.each_cons(2) { |a, b| assert_operator b[2], :>=, a[2] - 1e-6, what }
        line[1..-2].each { |p| assert G.point_in_polygon?(p[0, 2], foot), "#{what}: #{p} is off the stair" }
      end
    end
  end

  def test_every_piece_is_closed_in_every_style
    lines = %w[straight l u].product(%w[left right]).flat_map { |kind, turn| G.stair_sides(stair(kind, turn)).map { |s, l| ["#{kind} #{turn} #{s}", l] } }
    lines << ['bent ramp', [[0.0, 0.0, 0.0], [3000.0, 0.0, 200.0], [4000.0, 2000.0, 900.0]]]
    lines.each do |name, line|
      %w[bars glass solid].each do |style|
        parts = G.climbing_railing(line, style, 1000.0, foot: 175.0)
        parts.each { |p| assert_closed(p[:faces], "#{name} #{style} #{p[:name]}") }
        top = parts.flat_map { |p| p[:faces].flatten(1) }.map { |p| p[2] }.max
        assert_in_delta line[-1][2] + 1000.0, top, 40.0, "#{name} #{style}"
      end
    end
  end

  def test_sliding_leaves_stay_in_the_frame_and_open
    [0, 50, 100].each do |open|
      [1.0, -1.0].each do |way|
        parts = G.sliding_parts('door', 1800.0, 2100.0, 200.0, open: open, way: way)
        parts.each { |p| 3.times { |i| assert_operator p[:max][i] - p[:min][i], :>, 1.0, "#{p[:name]} at #{open}" } }
        xs = parts.flat_map { |p| [p[:min][0], p[:max][0]] }
        assert_equal [0.0, 1800.0], xs.minmax
        fixed, moving = %w[hoja_fija_izq hoja_izq].map { |n| parts.find { |p| p[:name] == n }[:min][0] }
        assert_in_delta fixed, moving, 1e-6 if open == 100
      end
    end
  end

  def test_a_narrow_door_hangs_outside_and_clears_its_opening
    shut, wide = [0, 100].map { |o| G.sliding_parts('door', 900.0, 2100.0, 150.0, open: o).find { |p| p[:name] == 'hoja' } }
    assert_operator shut[:min][0], :<, 0
    assert_operator wide[:min][0], :>=, 900
    assert_operator shut[:min][1], :>, 75
  end

  def test_an_open_leaf_turns_to_the_side_it_swings_to
    %w[in out].product(%w[left right]).each do |swing, hand|
      leaf = G.door_parts(900.0, 2100.0, 200.0, swing, hand).find { |p| p[:hinge] }
      a = G.leaf_turn(leaf, swing, 90.0) * Math::PI / 180
      far = [leaf[:min][0], leaf[:max][0]].max_by { |x| (x - leaf[:pivot][0]).abs } - leaf[:pivot][0]
      y = leaf[:pivot][1] + (far * Math.sin(a))
      assert_operator swing == 'in' ? y : -y, :>, 800, "#{swing} #{hand}"
    end
  end
end
