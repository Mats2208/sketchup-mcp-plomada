# frozen_string_literal: true

require_relative 'test_helper'
require 'plomada/ruby_report'

# What execute_ruby answers, without SketchUp: output, returned value, errors.
class TestRubyReport < Minitest::Test
  R = Plomada::RubyReport

  def failing(klass, source) = assert_raises(klass) { Object.new.instance_eval { binding }.eval(source, R::MAIN, 1) }

  def test_output_is_capped_utf8_and_without_constant_noise
    out = R::CappedOutput.new(10)
    out.write("ma\xF1ana".b)
    assert out.string.valid_encoding?
    out.write("a.rb:1: warning: already initialized constant FOO\n")
    refute out.truncated
    out.write('ññññññ')
    assert out.truncated
    assert out.string.valid_encoding?
    assert_operator out.string.bytesize, :<=, 10
  end

  def test_a_value_comes_back_as_json_when_it_can
    assert_equal({ 'result' => { 'a' => [1, 2.5, nil, 'x'] }, 'result_type' => 'json' }, R.result({ a: [1, 2.5, nil, :x] }, 1000))
    assert_equal 'NaN', R.result(Float::NAN, 1000)['result']
    known = R.result([Object], 1000) { |v| v == Object ? { 'type' => 'Object' } : nil }
    assert_equal [{ 'type' => 'Object' }], known['result']
  end

  def test_a_value_json_cannot_hold_is_inspected
    endless = []
    endless << endless
    assert_equal 'inspect', R.result(endless, 1000)['result_type']
    long = R.result(['x' * 2000], 1000)
    assert_equal 'inspect', long['result_type']
    assert_operator long['result'].bytesize, :<=, 1003
  end

  def test_args_answer_symbols_too
    a = R.args({ 'wall' => { 'height' => 2800 }, 'n' => [{ 'x' => 1 }] })
    assert_equal 2800, a[:wall][:height]
    assert_equal 1, a['n'][0][:x]
    assert_nil a[:other]
  end

  def test_error_points_at_the_line
    source = "a = 1\nb = nil\nb.foo\nc = 2\n"
    rep = R.error(failing(NoMethodError, source), R::MAIN, source)
    assert_equal ['NoMethodError', R::MAIN, 3], rep.values_at('class', 'file', 'line')
    assert_equal ['     1 | a = 1', '     2 | b = nil', '>    3 | b.foo', '     4 | c = 2'], rep['excerpt'].lines(chomp: true)
    assert_equal 1, rep['backtrace'].size, 'only the frames of the code itself'
    assert_match(/\A\(execute_ruby\):3/, rep['backtrace'][0])
  end

  def test_syntax_errors_have_a_line
    source = "x = 1\nfoo("
    rep = R.error(failing(SyntaxError, source), R::MAIN, source)
    assert_equal ['SyntaxError', 2], rep.values_at('class', 'line')
    assert_includes rep['excerpt'], 'foo('
  end

  def test_misspelled_names_bring_the_suggestion
    err = NameError.new("undefined method `frist'")
    def err.detailed_message(**) = "undefined method `frist' (NameError)\n\nDid you mean?  first\n               flat_map"
    assert_equal "undefined method `frist' Did you mean?  first, flat_map", R.error(err, R::MAIN, '')['message']
  end
end
