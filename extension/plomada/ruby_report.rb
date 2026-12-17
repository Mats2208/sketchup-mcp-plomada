# frozen_string_literal: true

require 'json'
require 'stringio'

module Plomada
  # What execute_ruby tells the agent, built without SketchUp: the captured
  # output, the returned value as JSON, and where an error happened.
  module RubyReport
    MAIN = '(execute_ruby)' # the file name of code sent as text
    MAX_DEPTH = 8           # nesting of a returned value
    MAX_NODES = 20_000      # items of a returned value
    FRAME = /\A(.+?):(\d+)(?::in `(.*)')?\z/
    CONSTANT_NOISE = /: warning: (?:already initialized constant|previous definition of) /

    # $stdout and $stderr while the code runs: UTF-8, at most +cap+ bytes.
    class CappedOutput < StringIO
      attr_reader :truncated

      def initialize(cap)
        super(+'')
        @cap = cap
        @truncated = false
      end

      def write(*parts)
        parts.each do |p|
          s = RubyReport.utf8(p)
          next if s.match?(CONSTANT_NOISE) # a script run twice redefines its constants: not news

          room = @cap - string.bytesize
          if s.bytesize > room
            @truncated = true
            s = s.byteslice(0, [room, 0].max).scrub('')
          end
          super(s)
        end
        parts.sum { |p| p.to_s.bytesize }
      end
    end

    module_function

    # Valid UTF-8 whatever comes in: JSON.generate raises on anything else.
    def utf8(value)
      s = value.to_s
      s = s.encoding == Encoding::BINARY ? s.dup.force_encoding(Encoding::UTF_8) : s.encode(Encoding::UTF_8)
      s.valid_encoding? ? s : s.scrub('?')
    rescue EncodingError
      value.to_s.dup.force_encoding(Encoding::UTF_8).scrub('?')
    end

    # {'result' =>, 'result_type' => 'json' | 'inspect'}. The block turns a
    # SketchUp object into plain data, or returns nil when it does not know it.
    def result(value, cap, &)
      count = [0]
      data = plain(value, 0, count, &)
      raise RangeError if JSON.generate([data]).bytesize > cap

      { 'result' => data, 'result_type' => 'json' }
    rescue RangeError, JSON::GeneratorError, SystemStackError
      { 'result' => inspected(value, cap), 'result_type' => 'inspect' }
    end

    def plain(value, depth, count, &convert)
      raise RangeError if depth > MAX_DEPTH || (count[0] += 1) > MAX_NODES

      known = convert&.call(value)
      return known unless known.nil?

      case value
      when nil, true, false, Integer then value
      when Float then value.finite? ? value : value.to_s
      when String, Symbol then utf8(value)
      when Array then value.map { |v| plain(v, depth + 1, count, &convert) }
      when Hash then value.to_h { |k, v| [utf8(k), plain(v, depth + 1, count, &convert)] }
      else inspected(value, 300)
      end
    end

    def inspected(value, cap)
      s = utf8(value.inspect)
      s.bytesize > cap ? "#{s.byteslice(0, cap).scrub('')}..." : s
    rescue StandardError => e
      "#<#{value.class}: inspect raised #{e.class}>"
    end

    # args as the code sees them: plain JSON whose hashes also answer symbols.
    def args(value)
      case value
      when Hash
        out = value.transform_values { |v| args(v) }
        out.default_proc = ->(h, k) { k.is_a?(Symbol) && h.key?(k.to_s) ? h[k.to_s] : nil }
        out
      when Array then value.map { |v| args(v) }
      else value
      end
    end

    # Class, message, file, line, excerpt and the backtrace of the agent's own
    # code: everything below the run's entry point is Plomada's and is cut. An error raised inside +helpers+ (the
    # kit) is shown where the agent's code called it: that is the line to fix.
    def error(err, main, source, own_file = nil, helpers: nil)
      frames = (err.backtrace || []).filter_map { |l| frame(l) }
      last = frames.rindex { |f| f[0] == main }
      frames = (last ? frames[0..last] : []).reject { |f| f[0] == own_file }
      refused = helpers && err.class.name.to_s.start_with?('Plomada::') # the kit said no: how it got there is noise
      frames = frames.reject { |f| f[0].start_with?(helpers) } if refused
      message = utf8(err.message).strip
      if err.is_a?(SyntaxError) && (m = message.match(/^(.+?):(\d+): /))
        frames.unshift([m[1], m[2].to_i, nil])
      end
      out = { 'class' => err.class.name, 'message' => "#{message}#{suggestion(err)}"[0, 4000] }
      file, line = frames.find { |f| helpers.nil? || !f[0].start_with?(helpers) } || frames.first
      if file
        out['file'] = file
        out['line'] = line
        out['excerpt'] = excerpt(file, line, main, source)
        call = file == main ? nil : frames.find { |f| f[0] == main }
        out['called_from'] = "#{call[0]}:#{call[1]}" if call
      end
      out['backtrace'] = frames.first(12).map { |f, n, where| where ? "#{f}:#{n} in #{where}" : "#{f}:#{n}" }
      out['cause'] = "#{err.cause.class}: #{utf8(err.cause.message)}"[0, 500] if err.cause
      out.compact
    end

    def frame(text)
      m = utf8(text).match(FRAME)
      m && [m[1], m[2].to_i, m[3]]
    end

    def suggestion(err)
      return '' unless err.respond_to?(:detailed_message)

      hint = utf8(err.detailed_message(highlight: false))[/^Did you mean\?.*/m]
      hint && !err.message.include?(hint) ? " #{hint.split(/\s*\n\s*/).join(', ')}" : ''
    rescue StandardError
      ''
    end

    # Two lines before and one after, the failing one marked with >.
    def excerpt(file, line, main, source)
      lines = file == main ? source.lines : File.readlines(file, encoding: 'UTF-8')
      return nil unless line.between?(1, lines.size + 1)

      from = [line - 2, 1].max
      (from..[line + 1, lines.size].min).map do |n|
        format('%<mark>s %<n>4d | %<text>s', mark: n == line ? '>' : ' ', n: n, text: utf8(lines[n - 1]).chomp[0, 160])
      end.join("\n")
    rescue SystemCallError, IOError
      nil
    end
  end
end
