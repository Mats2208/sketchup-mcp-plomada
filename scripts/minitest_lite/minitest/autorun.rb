# frozen_string_literal: true

# The few pieces of Minitest the suite in test/ uses, for scripts/ruby_tests.py: the Ruby inside SketchUp has no
# gems. CI and anyone with a Ruby of their own run the real Minitest.
module Minitest
  class Assertion < StandardError; end
  class Skip < StandardError; end

  class Test
    @suites = []
    class << self
      attr_reader :suites

      def inherited(klass)
        super
        Test.suites << klass
      end
    end

    attr_reader :count

    def setup; end
    def teardown; end

    def text(msg, default) = [msg.respond_to?(:call) ? msg.call : msg, default].compact.join(': ')

    def assert(value, msg = nil)
      @count = (@count || 0) + 1
      value || raise(Assertion, text(msg, 'expected a truthy value'))
    end

    def refute(value, msg = nil) = assert(!value, text(msg, "expected #{value.inspect} to be falsy"))
    def flunk(msg = 'flunked') = assert(false, msg)
    def skip(msg = 'skipped') = raise(Skip, msg)
    def assert_equal(exp, act, msg = nil) = assert(exp == act, text(msg, "expected #{exp.inspect}, got #{act.inspect}"))
    def refute_equal(exp, act, msg = nil) = assert(exp != act, text(msg, "both are #{act.inspect}"))
    def assert_nil(act, msg = nil) = assert(act.nil?, text(msg, "expected nil, got #{act.inspect}"))
    def refute_nil(act, msg = nil) = assert(!act.nil?, text(msg, 'expected something, got nil'))
    def assert_empty(act, msg = nil) = assert(act.empty?, text(msg, "expected #{act.inspect} to be empty"))
    def refute_empty(act, msg = nil) = assert(!act.empty?, text(msg, 'expected something, got an empty one'))
    def assert_includes(list, item, msg = nil) = assert(list.include?(item), text(msg, "#{list.inspect} lacks #{item.inspect}"))
    def refute_includes(list, item, msg = nil) = assert(!list.include?(item), text(msg, "#{list.inspect} has #{item.inspect}"))
    def assert_kind_of(klass, act, msg = nil) = assert(act.is_a?(klass), text(msg, "#{act.inspect} is not a #{klass}"))
    def assert_operator(a, op, b, msg = nil) = assert(a.public_send(op, b), text(msg, "expected #{a.inspect} #{op} #{b.inspect}"))
    def assert_match(re, act, msg = nil) = assert(re.match?(act), text(msg, "#{act.inspect} does not match #{re.inspect}"))
    def refute_match(re, act, msg = nil) = assert(!re.match?(act), text(msg, "#{act.inspect} matches #{re.inspect}"))

    def assert_in_delta(exp, act, delta = 0.001, msg = nil)
      assert((exp - act).abs <= delta, text(msg, "expected #{exp} +- #{delta}, got #{act}"))
    end

    def assert_raises(*classes)
      classes = [StandardError] if classes.empty?
      yield
    rescue *classes => e
      assert(true)
      e
    else
      flunk("expected #{classes.join(' or ')}, nothing was raised")
    end
  end

  def self.run
    tests = asserts = 0
    failed = []
    Test.suites.each do |klass|
      klass.public_instance_methods.grep(/\Atest_/).sort.each do |name|
        t = klass.new
        tests += 1
        begin
          t.setup
          t.public_send(name)
        rescue Skip => e
          puts "skip #{klass}##{name}: #{e.message}"
        rescue Exception => e # rubocop:disable Lint/RescueException
          failed << "#{klass}##{name}: #{e.class}: #{e.message}\n  #{(e.backtrace || []).grep_v(/minitest_lite/).first(6).join("\n  ")}"
        ensure
          t.teardown
        end
        asserts += t.count.to_i
      end
    end
    puts failed, "#{tests} tests, #{asserts} assertions, #{failed.size} failures"
    failed.empty?
  end
end

at_exit { exit(Minitest.run) unless $! }
