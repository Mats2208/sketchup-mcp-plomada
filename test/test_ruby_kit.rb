# frozen_string_literal: true

require_relative 'test_helper'
require_relative 'support/fake_sketchup'
require 'plomada/ruby_kit'

# Plomada::Kit without SketchUp: what it says of itself, and what it refuses before drawing. What it draws is checked
# in the real one by scripts/live_kit.py, which runs the example of every function.
class TestRubyKit < Minitest::Test
  K = Plomada::Kit

  def refusal(&) = assert_raises(Plomada::InvalidParams, &).message

  def test_every_function_is_listed_with_an_example_that_compiles
    assert_equal K.singleton_methods(false).sort, K::DOCS.keys.sort
    K::DOCS.each_key do |name|
      call, text, example = K.help(name)
      assert call.start_with?("K.#{name}("), call
      assert text.end_with?('.'), name
      assert_includes example, "K.#{name}("
      RubyVM::InstructionSequence.compile(example)
    end
    assert_equal K::DOCS.size + 1, K.help.size
    assert_operator K.help.sum(&:size), :<, 2600, 'the list has to fit in an answer with room to spare'
    assert_equal K.help(:walls) + K.help(:roof), K.help(:walls, 'roof')
    assert_match(/it has .*walls/, refusal { K.help(:wall) })
  end

  def test_every_argument_is_in_the_signature_it_shows
    K::DOCS.each do |name, (call, *)|
      K.method(name).parameters.each do |kind, arg|
        next unless %i[key keyreq].include?(kind)

        assert_match(/\b#{arg}:/, call, "#{name} does not show #{arg}:")
      end
    end
  end

  def test_paths
    assert_equal [[0.0, 0.0], [3000.0, 0.0]], K.points([[0, 0], [3000, 0]])
    quarter = K.points([[0, 0, Math.tan(Math::PI / 8)], [1000, 1000]])
    assert_operator quarter.size, :>, 4
    quarter.each { |p| assert_in_delta 1000, Math.hypot(p[0], p[1] - 1000), 1e-6 }
    ring = K.points(K.circle([100, 200], 600), closed: true)
    ring.each { |p| assert_in_delta 300, Math.hypot(p[0] - 100, p[1] - 200), 1e-6 }
    assert_equal [[25.4, 0.0], [50.8, 0.0]], K.points([[Length.new(1), 0], [Length.new(2), 0]]), 'a Length is inches'
  end

  def test_it_says_what_is_wrong_before_drawing
    assert_match(/path\[1\] must be 2 numbers/, refusal { K.points([[0, 0], ['a', 0]]) })
    assert_match(/split arcs above 180/, refusal { K.points([[0, 0, 1.5], [1, 0]]) })
    assert_match(/takes path, thickness.*not width/, refusal { K.walls([{ path: [[0, 0], [1000, 0]], width: 100 }]) })
    assert_match(/wall_1_1 width must be more than 0/, refusal { K.walls([{ path: [[0, 0], [1000, 0]], openings: [{ at: 1, height: 9 }] }]) })
    assert_match(/rises half its width at most/, refusal do
      K.walls([{ 'path' => [[0, 0], [4000, 0]], 'openings' => [{ 'at' => 1000, 'width' => 900, 'height' => 2400, 'arch' => 600 }] }])
    end)
    assert_match(/a profile is a closed shape/, refusal { K.sweep([[0, 0], [1, 0]], [[0, 0], [1, 1]]) })
    assert_match(/kind is one of flat, gable, hip/, refusal { K.roof([[0, 0], [1, 0], [1, 1]], kind: 'dome') })
    assert_match(/2 risers or more/, refusal { K.stairs([0, 0], rise: 100) })
    assert_match(/3 points, 2 heights/, refusal { K.railing([[0, 0], [1, 0], [2, 0]], z: [0, 1]) })
    assert_match(/D open goes from 0 to 120/, refusal do
      K.walls([{ path: [[0, 0], [4000, 0]], openings: [{ id: 'D', at: 1000, width: 900, height: 2100, open: 200 }] }])
    end)
  end
end
