# frozen_string_literal: true

require 'json'
require_relative 'kit'
require_relative 'snapshot'
require_relative '../jobs'
require_relative '../clock'
require_relative '../changes'
require_relative '../ruby_report'
require_relative '../security'

module Plomada
  module SU
    # execute_ruby: off unless allowed in the settings. It runs the agent's
    # Ruby as it is and says what happened. A guard against mistakes, not a
    # sandbox: only calls that would hang or close SketchUp are refused, when
    # the code makes them (a word in a comment or a string never matters).
    module RubyEval
      # Past deadline_s. Not a StandardError, so a plain rescue does not eat it.
      class Deadline < Exception; end # rubocop:disable Lint/InheritException

      # A call that would hang or close SketchUp.
      class Refused < StandardError; end

      RETHROW_MS = 5_000 # a deadline the code rescued comes back after this

      module_function

      def job(params, ctx)
        spec = { args: arguments(params['args']), deadline_s: deadline(params['deadline_s']) }
        spec[:source], spec[:file] = source(params)
        label = params['label']
        raise InvalidParams, "label must be a string, got #{label.inspect}" unless label.nil? || label.is_a?(String)

        label = nil if label.to_s.strip.empty?
        label ||= spec[:file] == RubyReport::MAIN ? 'Ruby' : File.basename(spec[:file])
        spec[:label] = "Plomada: #{label.strip[0, 60]}"
        Job.new(spec, ctx)
      end

      def source(params)
        code = params['code']
        path = params['path']
        raise InvalidParams, 'give code or path, one of the two' if code.nil? == path.nil?

        if path
          raise InvalidParams, "path must be a string, got #{path.inspect}" unless path.is_a?(String)

          path = path.tr('\\', '/')
          raise InvalidParams, "path must be absolute, got #{path.inspect}" unless path.match?(%r{\A(?:[A-Za-z]:)?/})
          raise InvalidParams, "path: no such file #{path}" unless File.file?(path)

          code = File.read(path, encoding: 'BOM|UTF-8')
        end
        name = path ? 'path' : 'code'
        raise InvalidParams, "#{name} must hold some Ruby, it is empty" unless code.is_a?(String) && !code.strip.empty?
        raise InvalidParams, "#{name} is not valid UTF-8; save the file as UTF-8" unless code.valid_encoding?
        if code.bytesize > CONFIG[:ruby_code_cap_bytes]
          raise InvalidParams, "#{name} is #{code.bytesize} bytes; the limit is #{CONFIG[:ruby_code_cap_bytes]}: " \
                               'split it in files and load them from a short one'
        end
        [code, path || RubyReport::MAIN]
      end

      def arguments(value)
        raise InvalidParams, "args must be an object, got #{value.inspect[0, 80]}" unless value.nil? || value.is_a?(Hash)

        RubyReport.args(value || {})
      end

      def deadline(value)
        lo, hi = CONFIG[:ruby_deadline_range_s]
        value = CONFIG[:ruby_deadline_s] if value.nil?
        return value if value.is_a?(Numeric) && value.between?(lo, hi)

        raise InvalidParams, "deadline_s must be between #{lo} and #{hi} s, got #{value.inspect}"
      end

      # One step that opens, closes and reverts its own operation (Operation
      # below): the code may open operations of its own in between.
      class Job < Plomada::Job
        def initialize(spec, ctx)
          super(spec[:label], 1)
          @spec = spec
          @port = ctx.server&.port
        end

        def needs_operation? = false

        # The server announced the job with the limit of the whole call; here it is the code's own.
        def step(_budget_ms)
          BusyFile.write(@port, 'execute_ruby', label, @spec[:deadline_s]) if @port
          { done: true, progress: 1, total: 1, message: 'execute_ruby', result: RubyEval.run(model, @spec, id) }
        ensure
          BusyFile.clear(@port) if @port
        end
      end

      def run(model, spec, job_id, undo: -> { Sketchup.undo })
        before = Snapshot.take(model)
        output = RubyReport::CappedOutput.new(CONFIG[:ruby_output_cap_bytes])
        operation = Operation.new(model, spec[:label], "#{job_id} execute_ruby #{Process.pid}-#{Clock.now_ms}", undo)
        guards = Guards.new(model, operation)
        watch = Watch.new(spec[:deadline_s])
        failure = nil
        value = nil
        operation.open
        t0 = Clock.now_ms
        begin
          value = guards.during { capture(output) { watch.during { EVALUATE.call(spec[:source], spec[:file], spec[:args]) } } }
        rescue NoMemoryError, SignalException
          operation.rollback
          raise
        rescue Exception => e # rubocop:disable Lint/RescueException
          failure = e
        end
        # A `rescue Exception` in the code may have eaten the deadline: the run was still cut half way.
        failure ||= watch.error
        said = { 'output' => output.string, 'output_truncated' => output.truncated,
                 'files_written' => guards.files, 'ran_ms' => (Clock.now_ms - t0).round(1) }
        return fail!(failure, spec, said, operation, guards, before) if failure

        answer = RubyReport.result(value, CONFIG[:ruby_output_cap_bytes]) { |v| plain(v) }.merge(said)
        answer['undo'] = operation.close
        notes = operation.notes + guards.notes
        answer['notes'] = notes unless notes.empty?
        answer['changes'] = changes(model, before)
        if answer['undo']['steps'] != 0 && answer['changes']['summary'] == Changes::NOTHING
          answer['changes']['summary'] = Changes::UNSEEN
        end
        answer
      end

      # Puts the model back and raises the error the bridge shows.
      def fail!(err, spec, said, operation, guards, before)
        restored = operation.rollback && unchanged?(operation.model, before)
        report = RubyReport.error(err, spec[:file], spec[:source], __FILE__, helpers: "#{File.dirname(__dir__)}/")
        report['message'] = "exit was called; to stop early use return, to fail use raise" if err.is_a?(SystemExit)
        late = err.is_a?(Deadline)
        raise Error.new(late ? Codes::CANCELLED : Codes::SKETCHUP, "#{report['class'].split('::').last}: #{report['message']}",
                        said.merge('ruby' => report, 'reverted' => restored, 'deadline_passed' => late,
                                   'notes' => operation.notes + guards.notes))
      end

      def changes(model, before)
        t0 = Clock.now_ms
        after = Snapshot.take(model, top_only: before.top_only)
        Snapshot.flatten!(before) if after.top_only && !before.top_only
        Changes.report(before, after, Snapshot::Probe.new).merge('checked_ms' => (Clock.now_ms - t0).round(1))
      rescue StandardError => e # the code did run: a failure here must not hide that
        { 'summary' => "not available: #{e.class}: #{e.message}", 'where' => e.backtrace&.first(3) }
      end

      # The model holds what it held before the run, looked at and not assumed.
      def unchanged?(model, before)
        after = Snapshot.take(model, top_only: before.top_only)
        Snapshot.flatten!(before) if after.top_only && !before.top_only
        after.loose == before.loose && Changes.compare(before, after).values.all?(&:empty?)
      rescue StandardError
        false
      end

      def capture(output)
        saved = [$stdout, $stderr]
        $stdout = $stderr = output
        yield
      ensure
        $stdout, $stderr = saved
      end

      # SketchUp values a script returns, as plain data in mm. nil: not one of these.
      def plain(value)
        case value
        when Length then SU.mm(value).round(3)
        when Geom::Point3d then SU.to_mm(value).map { |v| v.round(3) }
        when Geom::Vector3d then value.to_a.map { |v| v.to_f.round(6) }
        when Geom::BoundingBox then SU.bounds_mm(value) || 'empty box'
        when Sketchup::Entity
          return "deleted #{value.class.name.split('::').last}" unless value.valid?

          row = { 'type' => value.typename, 'id' => value.persistent_id }
          row['name'] = value.name if value.respond_to?(:name)
          row
        end
      end

      # One undo step for the whole run, whatever the code does.
      #
      # SketchUp has no nested operations: starting one closes the one that
      # was open. So the run is a chain of transparent operations over a first
      # one, the way server.rb chains the steps of a job, and the code's own
      # start/commit/abort (Guards sends them here) cut that chain. Its
      # abort_operation reverts the whole run up to there (SketchUp 2025
      # aborts a transparent operation with all it continues): a note says
      # so and the run goes on as a new operation. Before the first cut the run's mark goes on the model: a
      # chain over an empty operation would merge into the user's last step.
      # A run that never cuts writes no mark, so one that only looks at the
      # model leaves no undo step.
      class Operation
        MARK = 'last_job'
        MAX_UNDO = 50

        attr_reader :model, :notes

        def initialize(model, label, mark, undo)
          @model = model
          @label = label
          @mark = mark
          @undo = undo
          @start = model.method(:start_operation)
          @commit = model.method(:commit_operation)
          @abort = model.method(:abort_operation)
          @inner = nil
          @notes = []
          @sure = true
          @marked = false
        end

        def open
          @before = mark
          return if @start.call(@label, true)

          raise Error.new(Codes::SKETCHUP, "SketchUp refused to start the operation #{@label.inspect}")
        end

        def inner_start(name)
          note("start_operation(#{name.to_s.inspect}) while #{@inner.inspect} was open: the first was committed, SketchUp " \
               'has no nested operations') if @inner
          cut
          @inner = name.to_s
          true
        end

        def inner_commit
          return false unless @inner

          @inner = nil
          true
        end

        def inner_abort
          unless @inner
            note('abort_operation without a start_operation in this code: ignored (raise an error to revert the whole run)')
            return false
          end
          @inner = nil
          @abort.call
          note('abort_operation reverted this run back to its beginning, not only its own part: a run is one undo step and ' \
               'SketchUp reverts it whole. What came before it in this run is gone; what came after it stays')
          restart
          true
        end

        # What the run left in the undo list, asked to SketchUp: {'label' =>, 'steps' => 1}; steps 0 when it changed
        # nothing (SketchUp drops an empty operation); '0 or 1' when SketchUp did not say; nil and a note when it
        # may be more than one.
        def close
          note("start_operation(#{@inner.inspect}) was never committed: committed at the end of the run") if @inner
          ok, kept = watched { @commit.call }
          return { 'steps' => 0 } if kept == false && !@marked && @sure
          one = @sure && ok != false && (!@marked || mark == @mark)
          note('something in this run closed the undo step before its end (an import, an undo, another extension): ' \
               'it may take more than one undo to revert it') unless one
          steps = kept.nil? && !@marked ? '0 or 1' : 1
          { 'label' => @label, 'steps' => one ? steps : nil }
        end

        # [value of the block, true | false | nil]: whether SketchUp kept the operation closed in it as an undo step.
        def watched
          seen = Commit.new
          listening = @model.respond_to?(:add_observer) && @model.add_observer(seen)
          [yield, seen.kept]
        ensure
          @model.remove_observer(seen) if listening
        end

        # Hears how an operation ended. The class itself needs SketchUp only when it is there.
        class Commit < (defined?(Sketchup::ModelObserver) ? Sketchup::ModelObserver : Object)
          attr_reader :kept

          def onTransactionCommit(_model) = @kept = true # rubocop:disable Naming/MethodName
          def onTransactionEmpty(_model) = @kept ||= false # rubocop:disable Naming/MethodName
        end

        # Reverts everything since #open. False when SketchUp did not do it; true still has to be checked on the model.
        def rollback
          return @abort.call != false unless @marked

          @abort.call
          tries = 0
          while mark == @mark && tries < MAX_UNDO
            @undo.call
            tries += 1
          end
          mark == @before
        rescue StandardError => e
          note("reverting failed: #{e.class}: #{e.message}")
          false
        end

        # The code is about to call something that closes the operation or records undo steps of its own.
        def unsure!
          stamp
          @sure = false
        end

        private

        def mark = @model.get_attribute(DICT, MARK)

        def stamp
          return if @marked

          @model.set_attribute(DICT, MARK, @mark)
          @marked = true
        end

        def cut
          stamp
          @sure = false if @commit.call == false
          chain
        end

        # After an abort the model is as it was before the run: the next operation is a new one. Chained, it would
        # merge into the user's last step.
        def restart
          return chain unless mark == @before

          @marked = false
          return if @start.call(@label, true)

          raise Error.new(Codes::SKETCHUP, 'SketchUp refused to continue the operation')
        end

        def chain
          return if @start.call(@label, true, false, true)

          raise Error.new(Codes::SKETCHUP, 'SketchUp refused to continue the operation')
        end

        def note(text)
          @notes << text if @notes.size < 5 && !@notes.include?(text)
        end
      end

      # Methods replaced while the code runs, and put back after it: the
      # calls that would hang or close SketchUp, the model's operations, and
      # the ones that write files (undo does not delete a file, so the answer
      # names them). Files the code loads are covered too.
      class Guards
        SHELL = 'run programs from your own shell, not from SketchUp'
        ASK = 'nobody can answer a dialog while this runs and SketchUp would hang; '
        KERNEL = {
          'exec' => 'it would close SketchUp; ', 'exit!' => 'it would close SketchUp; ', 'fork' => '',
          'system' => 'SketchUp would hang until the program ends; ', '`' => 'SketchUp would hang until the program ends; ',
          'spawn' => ''
        }.to_h { |name, why| [name, "#{why}#{name == 'exit!' ? 'use return or raise' : SHELL}"] }.freeze
        WRITE = /[wa+]/

        def initialize(model, operation)
          @model = model
          @op = operation
          @files = {}
          @refused = []
          @restore = []
        end

        def during
          install
          yield
        ensure
          @restore.reverse_each(&:call)
          @restore.clear
        end

        # [{path:, bytes:}] of what the run wrote, as far as it can tell.
        def files
          @files.keys.first(20).map do |path|
            size = File.size?(path) || (File.exist?(path) ? 0 : nil)
            size ? { 'path' => path, 'bytes' => size } : { 'path' => path, 'missing' => true }
          end
        end

        def notes = @refused.uniq.map { |r| "refused: #{r}" }

        private

        def install
          KERNEL.each do |name, why|
            kernel(name) { refuse(name, why) }
            [Kernel, Process].each { |m| swap(m, name) { refuse("#{m}.#{name}", why) } }
          end
          swap(UI, :messagebox) { refuse('UI.messagebox', "#{ASK}print the text with puts") }
          swap(UI, :inputbox) { refuse('UI.inputbox', "#{ASK}pass the values in args") }
          %i[openpanel savepanel select_directory].each do |name|
            swap(UI, name) { refuse("UI.#{name}", "#{ASK}pass the path in args") }
          end
          swap(Sketchup, :quit) { refuse('Sketchup.quit', 'it would close SketchUp; the user closes it') }
          %i[open_file file_new].each do |name|
            swap(Sketchup, name) { refuse("Sketchup.#{name}", 'it asks to save and leaves this run without its model; ask the user to open it') }
          end
          swap(Sketchup, :undo) { refuse('Sketchup.undo', 'it would break this run\'s undo step; use the undo tool, or raise to revert the run') }
          model_guards
          file_notes
        end

        def model_guards
          swap(@model, :start_operation) { |_o, a, _k, _b| quietly { @op.inner_start(a[0]) } }
          swap(@model, :commit_operation) { quietly { @op.inner_commit } }
          swap(@model, :abort_operation) { quietly { @op.inner_abort } }
          swap(@model, :save) { refuse('Model#save', 'it can open the "Purge Unused?" dialog and hang SketchUp; use the save_model tool') }
          swap(@model, :close) { refuse('Model#close', 'it asks to save; the user closes the model') }
          swap(@model, :import) do |original, a, k, b|
            @op.unsure!
            original.call(*a, **k, &b)
          end
        end

        def file_notes
          %i[export save_copy].each { |name| swap(@model, name) { |o, a, k, b| wrote(a[0]) { o.call(*a, **k, &b) } } }
          swap(@model.active_view, :write_image) do |o, a, k, b|
            h = a[0].is_a?(Hash) ? a[0] : k
            wrote(a[0].is_a?(String) ? a[0] : h[:filename]) { o.call(*a, **k, &b) }
          end
          %i[write binwrite].each { |name| swap(File, name) { |o, a, k, b| wrote(a[0]) { o.call(*a, **k, &b) } } }
          swap(File, :open) do |o, a, k, b|
            mode = a[1] || k[:mode] || 'r'
            writes = mode.is_a?(Integer) ? (mode & (File::WRONLY | File::RDWR)).positive? : mode.to_s.match?(WRITE)
            writes ? wrote(a[0]) { o.call(*a, **k, &b) } : o.call(*a, **k, &b)
          end
        end

        def wrote(path)
          @files[File.expand_path(path.to_s).tr('\\', '/')] = true if path.respond_to?(:to_str) || path.respond_to?(:to_path)
          yield
        end

        # The deadline must not land between a commit and the start that follows it.
        def quietly(&) = Thread.handle_interrupt(Deadline => :never, &)

        def refuse(call, why)
          text = "#{call} is refused here: #{why}"
          @refused << text
          raise Refused, text
        end

        # Replaces obj.name; the block gets (original, args, keywords, block).
        def swap(obj, name, &body)
          return unless obj.respond_to?(name, true)

          single = obj.singleton_class
          own = single.method_defined?(name, false) || single.private_method_defined?(name, false)
          original = obj.method(name)
          single.send(:define_method, name) { |*a, **k, &b| body.call(original, a, k, b) }
          @restore << -> { own ? single.send(:define_method, name, original) : single.send(:remove_method, name) }
        end

        # The private Kernel method every object answers to.
        def kernel(name, &body)
          return unless Kernel.private_method_defined?(name, false)

          original = Kernel.instance_method(name)
          Kernel.send(:define_method, name) { |*_a, **_k, &_b| body.call }
          Kernel.send(:private, name)
          @restore << lambda {
            Kernel.send(:define_method, name, original)
            Kernel.send(:private, name)
          }
        end
      end

      # The time limit. A second Ruby thread sleeps until the deadline and
      # raises in this one: code without loops or with millions of them runs
      # at full speed (a TracePoint on every line made tight loops 3 to 5
      # times slower). Where threads do not run, a TracePoint that looks at
      # the clock once every 256 lines takes over. Neither can interrupt a
      # single native SketchUp call: the deadline lands when it returns.
      class Watch
        LINES = 255

        class << self
          # Does a thread get to interrupt a busy loop in this SketchUp? Asked once.
          def threads?
            return @threads unless @threads.nil?

            @threads = begin
              new(0.02, threads: true).during do
                till = Clock.now_ms + 500
                nil while Clock.now_ms < till
              end
              false
            rescue Deadline
              true
            end
          end
        end

        attr_reader :error

        def initialize(seconds, threads: nil)
          @seconds = seconds
          @threads = threads
        end

        def during(&)
          @threads.nil? && (@threads = Watch.threads?)
          @threads ? by_thread(&) : by_lines(&)
        end

        private

        def passed
          @error ||= Deadline.new("the code was still running at its #{@seconds} s limit (deadline_s)")
        end

        def by_thread
          main = Thread.current
          Thread.handle_interrupt(Deadline => :never) do
            dog = Thread.new do
              sleep(@seconds)
              loop do
                main.raise(passed)
                sleep(RETHROW_MS / 1000.0)
              end
            end
            begin
              Thread.handle_interrupt(Deadline => :immediate) { yield }
            ensure
              dog.kill
              dog.join
              drain
            end
          end
        end

        # A deadline raised just as the code ended must not go off later, in the pump.
        def drain
          while Thread.pending_interrupt?(Deadline)
            begin
              Thread.handle_interrupt(Deadline => :immediate) { Thread.pass }
            rescue Deadline
              nil
            end
          end
        end

        def by_lines
          limit = Clock.now_ms + (@seconds * 1000)
          lines = 0
          tracer = TracePoint.new(:line) do
            lines += 1
            if (lines & LINES).zero? && Clock.now_ms > limit
              limit += RETHROW_MS
              raise passed
            end
          end
          tracer.enable { yield }
        end
      end
    end
  end
end

# Outside every module, so a class or a constant the code defines is a normal
# top-level one (and Plomada's own names are not in its way), as in the Ruby
# Console. Methods and variables live only for the run. A lambda, so the code
# may stop early with `return value`.
Plomada::SU::RubyEval::EVALUATE = lambda do |source, file, args|
  scope = Object.new.instance_eval { binding }
  scope.local_variable_set(:args, args)
  scope.eval(source, file, 1)
end
