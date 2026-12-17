# frozen_string_literal: true

require_relative 'test_helper'
require_relative 'support/fake_sketchup'
require 'plomada/su/light'
require 'plomada/su/pick'

# The sun of look in numbers, and what its light argument takes.
class TestGeometrySun < Minitest::Test
  G = Plomada::Geometry
  L = Plomada::SU::Light

  def refusal(&) = assert_raises(Plomada::InvalidParams, &).message

  def test_directions
    assert_in_delta 90, G.sun_azimuth([1, 0, 0.2]), 1e-9
    assert_in_delta 45, G.sun_height([1, 0, 1]), 1e-9
    assert_equal 'southwest', G.sun_name([-1, -1, 1])
    assert_in_delta(-20, G.turn_between(10, 350), 1e-9)
    assert_in_delta 215, G.sun_behind([0, 1, 0], 35), 1e-9, 'looking north, the sun comes from the south and the left'
    assert_equal 315.0, G.sun_behind([0, 0, -1], 35)
  end

  def test_what_light_takes
    assert_equal({ kind: 'even' }, L.read(nil, 'light'))
    assert_equal({ kind: 'set', shadows: true, from: 135.0, height: 30.0 }, L.read({ 'from' => 'southeast', 'height' => 30 }, 'light'))
    assert_equal [6, 21, 10, 20], L.read({ 'time' => '06-21 10:20' }, 'light')[:time]
    assert_match(/leave from and height out/, refusal { L.read({ 'time' => '06-21 10:20', 'height' => 3 }, 'light') })
    assert_match(/"MM-DD HH:MM"/, refusal { L.read({ 'time' => '10:20' }, 'light') })
    assert_match(/north, northeast/, refusal { L.read({ 'from' => 'left' }, 'light') })
    assert_match(/even, sun, model/, refusal { L.read('dusk', 'light') })
  end

  def test_a_piece_without_a_name_goes_by_what_holds_it
    piece = ->(*names) { Plomada::SU::Pick::Piece.new(Struct.new(:persistent_id).new(7), names) }
    none = Plomada::SU::Pick::UNNAMED
    assert_equal 'House/door', Plomada::SU::Pick.label(piece.('House', 'door'))
    assert_equal 'unnamed group id:7 in House (10 x 20 x 30 mm)', Plomada::SU::Pick.label(piece.('House', none, none), [0, 0, 0, 10, 20, 30])
    assert_equal 'unnamed group id:7', Plomada::SU::Pick.label(piece.(none))
    assert_equal 'House', Plomada::SU::Pick.holder(piece.('House', none, none))
  end
end
