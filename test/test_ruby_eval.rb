# frozen_string_literal: true

require_relative 'test_helper'
require_relative 'support/fake_sketchup'
require 'plomada/su/ruby_eval'
require 'tmpdir'

# execute_ruby against a small fake of the SketchUp API. What only the real one can tell (does its undo merge
# transparent operations, do threads run) is in scripts/live_ruby.py.
class TestRubyEval < Minitest::Test
  E = Plomada::SU::RubyEval
  Ctx = Struct.new(:server)

  def setup
    @model = Sketchup::Model.new
    @model.start_operation('user', true)
    old = @model.entities.add_group
    old.name = 'viejo'
    old.entities.add_box([0, 0, 0], [1, 1, 1])
    @model.commit_operation
  end

  def run_ruby(code = nil, **params)
    job = E.job({ 'code' => code }.compact.merge(params.transform_keys(&:to_s)), Ctx.new(nil))
    job.id = 'j1'
    job.model = @model
    job.step(0)[:result]
  end

  def failure(code = nil, **params) = assert_raises(Plomada::Error) { run_ruby(code, **params) }
  def names = @model.entities.grep(Sketchup::Group).map(&:name)

  BOX = "g = Sketchup.active_model.entities.add_group\ng.name = 'caja'\ng.entities.add_box([5, 0, 0], [9, 4, 4])\n"

  def test_value_output_args_and_changes
    out = run_ruby("#{BOX}puts 'hola'\nwarn 'ojo'\n{ n: args[:n] + 1, p: Geom::Point3d.new(1, 0, 0), g: g }", args: { 'n' => 2 })
    assert_equal({ 'n' => 3, 'p' => [25.4, 0.0, 0.0] }, out['result'].slice('n', 'p'))
    assert_equal %w[Group caja], out['result']['g'].values_at('type', 'name')
    assert_equal "hola\nojo\n", out['output']
    assert_equal({ 'label' => 'Plomada: Ruby', 'steps' => 1 }, out['undo'])
    row = out['changes']['created'][0]
    assert_equal ['caja', 'Untagged', 6, true], row.values_at('name', 'tag', 'faces', 'solid')
    refute out.key?('notes')
    @model.undo!
    assert_equal ['viejo'], names
  end

  def test_definitions_are_top_level_and_locals_do_not_leak
    run_ruby("module LibPrueba; N = 4; def self.n = N; end\ndef helper = 1\nzz = helper")
    assert_equal 4, run_ruby('LibPrueba.n')['result']
    assert_match(/NameError/, failure('zz').message)
    assert_match(/NameError/, failure('helper').message)
    assert_equal 7, run_ruby("return 7\nraise 'no'")['result']
  end

  def test_a_run_that_only_looks_leaves_no_undo_step
    out = run_ruby('Sketchup.active_model.entities.length')
    assert_equal({ 'steps' => 0 }, out['undo'])
    assert_equal Plomada::Changes::NOTHING, out['changes']['summary']
    assert_equal 1, @model.undo_stack.size
    assert_empty @model.observers
  end

  def test_a_change_the_summary_cannot_see_is_told_as_an_undo_step
    out = run_ruby("Sketchup.active_model.set_attribute('mine', 'x', 1)")
    assert_equal 1, out['undo']['steps']
    assert_equal Plomada::Changes::UNSEEN, out['changes']['summary']
    assert_equal 2, @model.undo_stack.size
    @model.define_singleton_method(:add_observer) { |_| false } # a SketchUp that does not say how it ended
    assert_equal '0 or 1', run_ruby("Sketchup.active_model.set_attribute('mine', 'x', 2)")['undo']['steps']
  end

  def test_empty_operations_do_not_take_the_step_below
    out = run_ruby("m = Sketchup.active_model\nm.start_operation('a')\nm.commit_operation\n#{BOX}")
    assert_equal 1, out['undo']['steps']
    @model.undo!
    assert_equal ['viejo'], names
  end

  def test_a_failure_after_an_import_is_reverted_too
    assert_equal true, failure("#{BOX}Sketchup.active_model.import('x.dae')\n#{BOX}raise 'x'").data['reverted']
    assert_equal ['viejo'], names
  end

  def test_what_could_not_be_reverted_is_not_claimed
    @model.define_singleton_method(:abort_operation) { true }
    assert_equal false, failure("#{BOX}raise 'x'").data['reverted']
  end

  def test_an_error_reverts_everything_and_keeps_the_output
    err = failure("#{BOX}puts 'antes'\nnil.foo")
    assert_equal Plomada::Codes::SKETCHUP, err.code
    assert_equal ['NoMethodError', 5], err.data['ruby'].values_at('class', 'line')
    assert_equal ["antes\n", true], err.data.values_at('output', 'reverted')
    assert_equal ['viejo'], names
    assert_equal 1, @model.undo_stack.size
  end

  def test_operations_of_the_code_stay_inside_one_undo_step
    out = run_ruby("m = Sketchup.active_model\n3.times { |i| m.start_operation('p', true)\n#{BOX}m.commit_operation }")
    assert_equal 3, names.count('caja')
    assert_equal 1, out['undo']['steps']
    assert_equal 2, @model.undo_stack.size
    @model.undo!
    assert_equal ['viejo'], names
  end

  def test_abort_operation_reverts_the_run_so_far_and_says_so
    out = run_ruby("m = Sketchup.active_model\n#{BOX}m.start_operation('b', true)\nm.entities.add_group.name = 'fuera'\n" \
                   "m.abort_operation\nm.entities.add_group.name = 'dentro'")
    assert_equal %w[viejo dentro], names
    assert_match(/back to its beginning/, out['notes'].join)
    assert_equal 1, out['undo']['steps']
    @model.undo!
    assert_equal ['viejo'], names
  end

  def test_a_failure_after_committed_operations_reverts_them_too
    err = failure("m = Sketchup.active_model\nm.start_operation('a')\n#{BOX}m.commit_operation\nm.start_operation('b')\n#{BOX}raise 'x'")
    assert_equal true, err.data['reverted']
    assert_equal ['viejo'], names
    assert_equal 1, @model.undo_stack.size, "the user's own step is still there"
  end

  def test_operations_left_open_or_unmatched_are_told
    out = run_ruby("m = Sketchup.active_model\nm.abort_operation\nm.start_operation('a')\n#{BOX}")
    assert_match(/ignored/, out['notes'][0])
    assert_match(/never committed/, out['notes'][1])
    assert_equal 1, out['undo']['steps']
  end

  def test_one_step_is_not_promised_when_something_closed_the_operation
    out = run_ruby("#{BOX}Sketchup.active_model.import('x.dae')")
    assert_nil out['undo']['steps']
    assert_match(/more than one undo/, out['notes'].join)
  end

  def test_words_in_texts_and_comments_are_free
    out = run_ruby("# system exit! `ls` Sketchup.quit\nx = 'exec spawn UI.messagebox'\nsystem_name = :exit\nx.size")
    assert_equal 24, out['result']
  end

  def test_only_real_calls_are_refused
    { 'Sketchup.quit' => /Sketchup.quit/, 'Sketchup.active_model.save' => /save_model/, 'UI.messagebox("a")' => /puts/,
      'system("dir")' => /your own shell/, '`dir`' => /your own shell/, 'Process.exit!' => /return or raise/,
      'exit!' => /return or raise/, 'Kernel.exec("x")' => /your own shell/, 'Sketchup.undo' => /undo tool/,
      'Sketchup.open_file("x.skp")' => /ask the user/ }.each do |code, why|
      err = failure("#{BOX}#{code}")
      assert_match(/Refused: .*refused here/, err.message, code)
      assert_match(why, err.message, code)
      assert_equal ['viejo'], names, code
    end
    assert_equal [0, nil], [@model.saves, Sketchup.quits]
    assert_match(/exit was called/, failure('exit').message)
  end

  def test_a_rescued_refusal_is_still_told
    out = run_ruby('Sketchup.active_model.save rescue 5')
    assert_equal 5, out['result']
    assert_match(/refused: Model#save/, out['notes'][0])
  end

  def replaced_methods
    [File.singleton_methods(false), @model.singleton_methods(false), Kernel.instance_method(:system), UI.method(:messagebox).owner]
  end

  def test_every_replaced_method_is_put_back
    before = replaced_methods
    failure("raise 'x'")
    run_ruby('1')
    assert_equal before, replaced_methods
    assert Kernel.private_method_defined?(:system, false)
    assert_equal 'hi', `echo hi`.strip
    assert_raises(RuntimeError) { UI.messagebox('x') }
    Sketchup.quit
    assert_equal 1, Sketchup.quits
  ensure
    Sketchup.quits = nil
  end

  def test_files_written_are_named_and_survive_a_failure
    Dir.mktmpdir do |dir|
      code = "d = args[:d]\nFile.write(d + '/a.txt', 'hola'); File.open(d + '/b.txt', 'w') { |f| f << 'x' }\n" \
             "File.read(d + '/a.txt')\nSketchup.active_model.export(d + '/c.glb', {})\n" \
             "Sketchup.active_model.active_view.write_image(filename: d + '/d.png')\nraise 'x'"
      err = failure(code, args: { 'd' => dir })
      assert_equal(%w[a.txt b.txt c.glb d.png], err.data['files_written'].map { |f| File.basename(f['path']) })
      assert_equal 4, err.data['files_written'][0]['bytes']
      assert File.exist?("#{dir}/a.txt")
    end
  end

  def test_a_file_runs_with_its_own_path
    Dir.mktmpdir do |dir|
      File.write("#{dir}/lib.rb", "# ñ\nmodule LibDos; def self.z = nil.bar; end\n")
      File.write("#{dir}/casa.rb", "\uFEFFrequire_relative 'lib'\nputs __dir__\nLibDos.z if args[:fail]\n" \
                                   "Sketchup.active_model.entities.add_group\n[__FILE__, args['h']]")
      out = run_ruby(path: "#{dir}/casa.rb", args: { 'h' => 3 })
      assert_equal 'casa.rb', File.basename(out['result'][0])
      assert_equal 'Plomada: casa.rb', out['undo']['label']
      rep = failure(path: "#{dir}/casa.rb", args: { 'fail' => true }).data['ruby']
      assert_equal ['lib.rb', 2], [File.basename(rep['file']), rep['line']]
      assert_match(/casa\.rb:3\z/, rep['called_from'])
      assert_includes rep['excerpt'], 'nil.bar'
    end
  end

  def test_the_deadline_stops_a_loop_and_reverts
    [true, false].each do |threads|
      E::Watch.instance_variable_set(:@threads, threads)
      t0 = Plomada::Clock.now_ms
      err = failure("#{BOX}puts 'x'\ni = 0\nloop do\n  i += 1\nend", deadline_s: 1)
      assert_operator Plomada::Clock.now_ms - t0, :<, 3000
      assert_equal Plomada::Codes::CANCELLED, err.code
      assert_equal [true, true, "x\n"], err.data.values_at('deadline_passed', 'reverted', 'output')
      assert_operator err.data['ruby']['line'], :>=, 6
      assert_equal ['viejo'], names
      err = failure("begin\n  loop {\n a = 1\n }\nrescue Exception\n  'comido'\nend", deadline_s: 1)
      assert_equal true, err.data['deadline_passed'], 'rescue Exception does not hide it'
    end
  ensure
    E::Watch.instance_variable_set(:@threads, nil)
  end

  def test_a_thread_can_interrupt_a_busy_loop_here
    assert_equal true, E::Watch.threads?
  end

  def test_bad_input_is_refused
    [{}, { 'code' => ' ' }, { 'code' => '1', 'path' => 'C:/x.rb' }, { 'path' => 'x.rb' }, { 'path' => 'C:/no/existe.rb' },
     { 'code' => '1', 'args' => [1] }, { 'code' => '1', 'deadline_s' => 0 }, { 'code' => '1', 'deadline_s' => 601 },
     { 'code' => '1', 'label' => 3 }].each do |params|
      assert_raises(Plomada::InvalidParams) { E.job(params, Ctx.new(nil)) }
    end
  end

  def test_open_pieces_and_duplicates_are_found
    out = run_ruby("2.times { g = Sketchup.active_model.entities.add_group\ng.name = 'sin_tapa'\n" \
                   "h = g.entities.add_group\nh.name = 'cuba'\nh.entities.add_box([0, 0, 0], [2, 2, 2], lid: false) }")
    row = out['changes']['created'][0]
    assert_equal ['sin_tapa', 2, 10, 2], row.values_at('name', 'count', 'faces', 'groups_inside')
    text = out['changes']['warnings'].join("\n")
    assert_match(/cuba \[4 open edges, first at \[0, 0, 51\] mm\]/, text)
    assert_match(/1 new objects sit exactly on another/, text)
  end

  def test_a_big_model_is_compared_at_its_top_level
    config = Plomada::CONFIG.merge(changes_max_objects: 2)
    old = Plomada.send(:remove_const, :CONFIG)
    Plomada.const_set(:CONFIG, config)
    out = run_ruby("3.times { |i| h = Sketchup.active_model.entities.add_group\nh.name = \"n\#{i}\"\n" \
                   "h.entities.add_group.entities.add_box([i * 9, 0, 0], [i * 9 + 1, 1, 1]) }")
    assert_equal '3 created', out['changes']['summary']
    assert_match(/only top-level/, out['changes']['warnings'].join)
  ensure
    Plomada.send(:remove_const, :CONFIG)
    Plomada.const_set(:CONFIG, old)
  end

  def test_the_busy_file_is_there_only_while_it_runs
    Dir.mktmpdir do |dir|
      ENV['PLOMADA_HOME'] = dir
      job = E.job({ 'code' => 'File.read(args[:f])', 'args' => { 'f' => Plomada::Paths.busy_path(7999) }, 'label' => 'muros' },
                  Ctx.new(Struct.new(:port).new(7999)))
      job.id = 'j2'
      job.model = @model
      info = JSON.parse(job.step(0)[:result]['result'])
      assert_equal ['execute_ruby', 'Plomada: muros', 60, Process.pid], info.values_at('method', 'label', 'deadline_s', 'pid')
      refute File.exist?(Plomada::Paths.busy_path(7999))
    end
  ensure
    ENV.delete('PLOMADA_HOME')
  end
end
