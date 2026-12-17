# frozen_string_literal: true

require_relative 'errors'

module Plomada
  # How a tool names pieces of a model: "N00_walls", "N00_*" (* and ? as in
  # file names, case ignored), "House/door*" (a door inside House, at any
  # depth), "tag:Walls", "id:12345" (persistent id, or just the number).
  class Selector
    MAX = 50

    def self.list(value, path)
      items = value.is_a?(Array) ? value : [value]
      ok = !items.empty? && items.size <= MAX && items.all? { |v| v.is_a?(Integer) || (v.is_a?(String) && !v.strip.empty?) }
      unless ok
        raise InvalidParams, "#{path} must be a name, \"tag:Name\", \"id:123\" or a list of up to #{MAX} of them, got #{value.inspect[0, 80]}"
      end

      items.map { |v| new(v) }
    end

    attr_reader :text

    def initialize(value)
      @text = value.to_s.strip
      case value.is_a?(Integer) ? "id:#{value}" : @text
      when /\Aid:\s*(\d+)\z/i then @id = Regexp.last_match(1).to_i
      when /\A(?:tag|layer):(.+)\z/i then @tag = glob(Regexp.last_match(1).strip)
      else
        @whole = glob(@text) # a name may hold a slash
        @steps = @text.split('/').map { |s| glob(s.strip) }
      end
    end

    # names: from the top level down to the piece itself.
    def match?(names, tag, id)
      return id == @id if @id
      return @tag.match?(tag) if @tag
      return true if @whole.match?(names.last)
      return false if @steps.size < 2 || !@steps.last.match?(names.last)

      left = @steps[0..-2]
      names[0..-2].each { |n| left.shift if !left.empty? && left.first.match?(n) }
      left.empty?
    end

    def near?(name)
      return false if @id || @tag

      word = @text.split('/').last.to_s.downcase.delete('*?')
      word.size >= 3 && (name.downcase.include?(word) || (name.size >= 3 && word.include?(name.downcase)))
    end

    private

    def glob(text)
      Regexp.new("\\A#{Regexp.escape(text).gsub('\*', '.*').gsub('\?', '.')}\\z", Regexp::IGNORECASE | Regexp::MULTILINE)
    end
  end
end
