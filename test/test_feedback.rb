# frozen_string_literal: true

require_relative 'test_helper'
require 'plomada/geometry'
require 'plomada/selector'
require 'plomada/gltf'
require 'tmpdir'

# The arithmetic behind look, measure, inspect and compare. What needs SketchUp is in scripts/live_feedback.py.
class TestFeedback < Minitest::Test
  G = Plomada::Geometry

  # The 12 triangles of a box.
  def box(a, b)
    v = [0, 1].product([0, 1], [0, 1]).map { |c| (0..2).map { |i| [a, b][c[i]][i].to_f } }
    [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]].flat_map do |q|
      [[q[0], q[1], q[2]], [q[0], q[2], q[3]]].map { |t| t.map { |i| v[i] } }
    end
  end

  def test_distance_between_boxes
    far = G.soup_distance(box([0, 0, 0], [100, 100, 100]), box([400, 0, 0], [500, 100, 100]))
    assert_in_delta 300, far[:distance], 1e-6
    assert far[:exact]
    corner = G.soup_distance(box([0, 0, 0], [100, 100, 100]), box([130, 140, 0], [200, 200, 100]))
    assert_in_delta 50, corner[:distance], 1e-6
    inside = G.soup_distance(box([0, 0, 0], [100, 100, 100]), box([50, 50, 50], [200, 200, 200]))
    assert_in_delta 0, inside[:distance], 1e-6
    assert_nil G.soup_distance([], box([0, 0, 0], [1, 1, 1]))
  end

  def test_distance_to_a_point_and_crossed_bars
    point = [[[50.0, 50.0, 170.0]] * 3]
    assert_in_delta 70, G.soup_distance(point, box([0, 0, 0], [100, 100, 100]))[:distance], 1e-6
    bars = G.soup_distance(box([0, 45, 0], [100, 55, 10]), box([45, 0, 60], [55, 100, 70]))
    assert_in_delta 50, bars[:distance], 1e-6
  end

  def test_what_a_line_goes_through
    soup = box([0, 0, 0], [1000, 200, 2700])
    spans = G.inside_spans([500.3, -1000.0, 900.7], [0.0, 1.0, 0.0], 5000.0, soup)
    assert_equal 1, spans.size
    assert_in_delta 1000, spans[0][0], 1e-6
    assert_in_delta 1200, spans[0][1], 1e-6
    assert_nil G.inside_spans([500.3, -1000.0, 900.7], [0.0, 1.0, 0.0], 5000.0, soup.reject { |t| t.all? { |p| p[1] == 200 } })
  end

  def test_ray_meets_the_box_it_points_at
    b = [0, 0, 0, 100, 100, 100]
    assert_in_delta 50, G.ray_box([-50.0, 50.0, 50.0], [1.0, 0.0, 0.0], b), 0.1
    assert_nil G.ray_box([-50.0, 50.0, 50.0], [-1.0, 0.0, 0.0], b)
    assert_nil G.ray_box([-50.0, 150.0, 50.0], [1.0, 0.0, 0.0], b)
    assert_equal 0, G.ray_box([50.0, 50.0, 50.0], [1.0, 0.0, 0.0], b)
  end

  def test_overlap_of_two_boxes
    a = [0, 0, 0, 1000, 1000, 1000]
    b = [800, 800, 500, 2000, 2000, 2000]
    hit = G.soup_overlap(box(a[0, 3], a[3, 3]), box(b[0, 3], b[3, 3]), a, b)
    assert_in_delta 200 * 200 * 500, hit[:volume_mm3], 1
    assert_in_delta 200, hit[:depth], 1e-6
    c = [1000, 0, 0, 2000, 1000, 1000]
    assert_nil G.soup_overlap(box(a[0, 3], a[3, 3]), box(c[0, 3], c[3, 3]), a, c)
  end

  def test_pieces_near_each_other_and_islands
    boxes = [[0, 0, 0, 10, 10, 10], [100, 0, 0, 110, 10, 10], [12, 0, 0, 20, 10, 10]]
    pairs = []
    G.each_near_pair(boxes, 5) { |i, j| pairs << [i, j].sort }
    assert_equal [[0, 2]], pairs
    islands = G::Islands.new(3)
    islands.join(0, 2)
    assert_equal [[0, 2], [1]], islands.groups.map(&:sort).sort
  end

  def test_slice_of_a_face_with_a_hole
    face = [[[0, 0, 0], [8000, 0, 0], [8000, 0, 2700], [0, 0, 2700]], [[4000, 0, 1000], [5500, 0, 1000], [5500, 0, 2100], [4000, 0, 2100]]]
    assert_equal [[0, 0, 4000, 0], [5500, 0, 8000, 0]], G.slice_loops(face, 1200.0).map { |s| s.map(&:round) }
    assert_equal 1, G.slice_loops(face, 500.0).size
    assert_empty G.slice_loops(face, 3000.0)
  end

  def test_view_words
    assert_equal({ 'name' => 'x@6600:west', 'cut' => { 'axis' => 'x', 'at' => 6600.0, 'look' => 'west' } }, G.shot_words('x@6600:west'))
    both = G.shot_words('aerial_se+z@4650')
    assert_equal ['aerial_se', 4650.0], [both['from'], both['cut']['at']]
    assert_equal 'Sun set', G.shot_words('scene:Sun set')['scene']
    err = assert_raises(Plomada::InvalidParams) { G.shot_words('frontt') }
    assert_match(/"frontt" is none of front/, err.message)
    assert_raises(Plomada::InvalidParams) { G.shot_cut({ 'axis' => 'x', 'at' => 1, 'look' => 'north' }) }
  end

  def test_parallel_views_say_what_their_edges_are
    b = [0, 0, 0, 10_000, 5000, 3000]
    front = G.shot_parallel('north', b, 2.0)
    assert_equal ['x', -400.0, 10_400.0], front[:frame]['u']
    assert_operator front[:eye][1], :<, -10_000
    assert_operator G.shot_parallel('south', b, 2.0)[:frame]['u'][1], :>, 10_000 # seen from behind, x runs backwards
    assert_equal %w[x y], G.shot_parallel('down', b, 2.0)[:frame].values.map(&:first)
    w, h = G.shot_shape('down', [0, 0, 0, 17_000, 34_000, 1], 960, 640)
    assert_in_delta 0.5, w.to_f / h, 0.01
    assert_in_delta 960 * 640, w * h, 2000
  end

  def test_perspective_holds_every_corner
    b = [0, 0, 0, 10_000, 5000, 3000]
    cam = G.shot_perspective([-0.62, -0.95, 0.75], b, 35.0, 1.5)
    f = G.unit3(G.sub3(cam[:target], cam[:eye]))
    r = G.unit3(G.cross3(f, [0, 0, 1]))
    u = G.cross3(r, f)
    tan = Math.tan(35.0 * Math::PI / 360)
    [0, 3].product([1, 4], [2, 5]).each do |ix|
      p = G.sub3(ix.map { |i| b[i] }, cam[:eye])
      assert_operator G.dot3(p, r).abs, :<, G.dot3(p, f) * tan * 1.5
      assert_operator G.dot3(p, u).abs, :<, G.dot3(p, f) * tan
    end
  end

  def test_a_cut_takes_its_side_off_the_frame
    b = [0, 0, 0, 10, 10, 10]
    assert_equal [0, 0, 0, 10, 10, 4.0], G.shot_kept(b, G.shot_cut({ 'axis' => 'z', 'at' => 4 }))
    assert_equal [4.0, 0, 0, 10, 10, 10], G.shot_kept(b, G.shot_cut({ 'axis' => 'x', 'at' => 4, 'look' => 'east' }))
    assert_equal b, G.shot_kept(b, G.shot_cut({ 'axis' => 'z', 'at' => 40 }))
  end

  def test_the_subject_is_not_the_lawn
    boxes = { lawn: [-50_000, -50_000, -100, 60_000, 60_000, 0], house: [0, 0, 0, 10_000, 8000, 3000], shed: [12_000, 0, 0, 15_000, 3000, 2000] }
    assert_equal %i[house shed], G.shot_subject(boxes)
    assert_equal 2, G.shot_subject(boxes.slice(:lawn, :house)).size # two pieces: no telling which is the rest
  end

  def test_floors_from_level_surface
    area = { 0 => 837.0, -100 => 450.0, 450 => 257.0, 3300 => 180.0, 3450 => 209.0, 6300 => 171.0, 6450 => 167.0, 2400 => 48.0 }
    assert_equal [450, 3450], G.floor_levels(area, 8350.0, share: 0.15, apart: 2000.0)
    assert_equal [0.0], G.floor_levels({}, 0.0, share: 0.15, apart: 2000.0)
  end

  def test_selectors
    hit = ->(text, names, tag = 'T', id = 7) { Plomada::Selector.new(text).match?(names, tag, id) }
    assert hit.('n00_*', ['N00_walls'])
    refute hit.('n00', ['N00_walls'])
    assert hit.('House/door*', ['House', 'ground', 'door 3'])
    refute hit.('House/door*', ['Shed', 'door 3'])
    assert hit.('a/b', ['a/b'])
    assert hit.('tag:t', ['x'])
    assert hit.('id:7', ['x'])
    assert hit.(7, ['x'])
    refute hit.('door.', ['doors']) # not a regular expression
    assert_raises(Plomada::InvalidParams) { Plomada::Selector.list([], 'what') }
    assert_raises(Plomada::InvalidParams) { Plomada::Selector.list({ 'a' => 1 }, 'what') }
  end

  def test_glb_summary_reads_the_header_and_refuses_a_cut_file
    json = { 'asset' => { 'version' => '2.0' }, 'accessors' => [{ 'count' => 36 }],
             'meshes' => [{ 'primitives' => [{ 'indices' => 0, 'attributes' => { 'POSITION' => 0 } }, { 'mode' => 1, 'indices' => 0 }] }] }
    bytes = Plomada::Gltf.glb(JSON.generate(json), 'abcd'.b)
    Dir.mktmpdir do |dir|
      File.binwrite("#{dir}/a.glb", bytes)
      assert_equal [1, 12], Plomada::Gltf.summary("#{dir}/a.glb").values_at('meshes', 'triangles')
      File.binwrite("#{dir}/b.glb", bytes[0..-5])
      assert_match(/cut short/, assert_raises(Plomada::InvalidParams) { Plomada::Gltf.summary("#{dir}/b.glb") }.message)
    end
  end
end
