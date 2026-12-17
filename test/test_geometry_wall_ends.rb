# frozen_string_literal: true

require_relative 'test_helper'

# Walls drawn as drawings have them, up to the face of the wall they meet, end up joined.
class TestGeometryWallEnds < Minitest::Test
  G = Plomada::Geometry
  HOST = [[0, 0], [6000, 0]].freeze

  def wall(id, path, thickness = 200)
    { 'id' => id, 'axis' => path.map { |p| p.map(&:to_f) }, 'thickness' => thickness.to_f, 'height' => 2800.0, 'closed' => false,
      'justification' => 'center' }
  end

  # [plan area of the solved walls, what was said, layout]
  def met(*paths, openings: [])
    walls = paths.each_with_index.map { |(path, thickness), i| wall("w#{i + 1}", path, thickness || 200) }
    walls, openings, said = G.meet_ends(walls, openings)
    out = G.solve_walls(walls, openings, storey_height: 2800.0)
    under = out[:faces].select { |f| f[:normal][2] < -0.9 }
    [under.sum { |f| G.signed_area(f[:outer].map { |p| p[0, 2] }).abs }, said, out]
  end

  def test_an_end_on_the_face_or_inside_joins_and_says_so
    [100, 60, -40, -100, 103].each do |y|
      area, said, = met([HOST], [[[3000, y], [3000, 3000]]])
      assert_in_delta 6000 * 200 + 2900 * 200, area, 1, "end at #{y}"
      assert_match(/wall w2 ends at \(3000, #{y}\).*wall w1: joined at \(3000, 0\)/, said.join)
    end
    assert_empty met([HOST], [[[3000, 0], [3000, 3000]]])[1], 'on the axis there is nothing to say'
  end

  def test_two_ends_that_overlap_make_a_corner
    corner = 6000 * 200 + 2900 * 200
    [[100, 100], [100, -100], [100, 0]].each do |x, y|
      area, said, = met([HOST], [[[x, y], [x, 3000]]])
      assert_in_delta corner, area, 1, "corner from #{[x, y]}"
      assert_match(/made a corner/, said.join)
    end
    assert_in_delta corner + (40 * 200), met([HOST], [[[60, 100], [60, 3000]]])[0], 1
    assert_in_delta corner + (100 * 200), met([HOST], [[[0, 100], [0, 3000]]])[0], 1
  end

  def test_openings_stay_in_their_place
    opening = { 'id' => 'D', 'wall' => 'w2', 'opening_kind' => 'door', 'offset' => 900.0, 'width' => 800.0, 'height' => 2100.0, 'sill' => 0.0 }
    out = met([HOST], [[[3000, 100], [3000, 3000]]], openings: [opening])[2]
    assert_in_delta 1000, out[:openings][0][:origin][1], 1e-6
    assert_equal 900.0, opening['offset'], 'the records given are not touched'
  end

  def test_a_real_gap_is_kept_and_told
    area, said, = met([HOST], [[[3000, 130], [3000, 3000]]])
    assert_in_delta 6000 * 200 + 2870 * 200, area, 1
    assert_match(/stops 30 mm short of the face of wall w1.*not joined/, said.join)
    assert_empty met([HOST], [[[3000, 400], [3000, 3000]]])[1]
  end

  def test_a_wall_that_crosses_another_is_left_alone
    assert_empty met([HOST], [[[3000, -130], [3000, 3000]]])[1]
  end
end
