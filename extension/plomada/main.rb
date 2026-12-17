# frozen_string_literal: true

require 'sketchup.rb'
require 'json'
require_relative 'version'
require_relative 'config'
require_relative 'errors'
require_relative 'clock'
require_relative 'security'
require_relative 'server'
require_relative 'handlers'
require_relative 'ui'

module Plomada
  # UI.start_timer behind the scheduler interface the pump expects.
  class TimerScheduler
    def start(ms, &blk) = UI.start_timer(ms / 1000.0, true, &blk)
    def stop(id) = UI.stop_timer(id)
  end

  # Owns the running server inside SketchUp.
  module App
    class << self
      attr_reader :server, :last_error, :token

      def settings = Settings.new(Sketchup)
      def audit = (@audit ||= Audit.new)

      def start
        return @server if @server&.running?

        @token = Auth.load_or_create_token
        s = settings
        # 0.7.1: several SketchUps at once: a port another one holds moves this one to the next free port
        tries = s.port_from_env? ? 1 : CONFIG[:port_tries]
        ports = (0...tries).map { |i| s.port + i }.select { |p| p <= CONFIG[:port_range][1] }
        ports.each_with_index do |port, i|
          @server = build_server(s, port).start
          break
        rescue Errno::EADDRINUSE, Errno::EACCES
          raise if i == ports.size - 1
        end
        write_endpoint(@server.port)
        BusyFile.clear(@server.port) # left by a SketchUp that closed in the middle of a run
        @last_error = nil
        s.warnings.each { |w| puts "[Plomada] #{w}" }
        puts "[Plomada] #{VERSION} listening on #{CONFIG[:host]}:#{@server.port} (token in #{Paths.token_path})"
        @server
      rescue StandardError => e
        @server = nil
        @last_error = "#{e.class}: #{e.message}"
        puts "[Plomada] could not start: #{@last_error}"
        nil
      end

      def build_server(s, port)
        Server.new(
          registry: Handlers.install(Registry.new), token: @token,
          deps: {
            listen: ->(h, p) { TCPServer.new(h, p) },
            scheduler: TimerScheduler.new,
            model: -> { Sketchup.active_model },
            undo: ->(_model) { Sketchup.undo },
            mark: ->(model, job) { model.set_attribute(SU::DICT, 'last_job', "#{job.id} #{job.request.method}") },
            audit: audit,
            log: ->(msg) { puts msg },
            capabilities: SU.capabilities,
            info: { 'sketchup_version' => Sketchup.version, 'ruby_version' => RUBY_VERSION,
                    'token_path' => Paths.token_path },
            allow_ruby: -> { Settings.new(Sketchup).allow_ruby? },
            port: port,
            tick_busy_ms: s.tick_ms,
            busy: ->(method, label = nil, limit_s = nil) { method ? BusyFile.write(port, method, label, limit_s) : BusyFile.clear(port) }
          }
        )
      end

      def stop
        @server&.stop
        @server = nil
        File.delete(Paths.instance_path) if File.exist?(Paths.instance_path)
      rescue SystemCallError
        nil
      end

      def restart
        stop
        start
      end

      def write_endpoint(port)
        info = { 'host' => CONFIG[:host], 'port' => port, 'protocol' => CONFIG[:protocol],
                 'server_version' => VERSION, 'pid' => Process.pid }
        Auth.write_atomically(Paths.endpoint_path, JSON.generate(info))
        # 0.7.1: this SketchUp's own entry, beside the others'; the bridge lists them and picks one
        Dir.mkdir(Paths.instances_dir) unless Dir.exist?(Paths.instances_dir)
        Auth.write_atomically(Paths.instance_path, JSON.generate(info.merge('started' => Time.now.to_i)))
      rescue SystemCallError => e
        puts "[Plomada] could not write #{Paths.endpoint_path}: #{e.message}"
      end

      # Development helper: reload every file and restart the server. Reads
      # PLUGIN_DIR, which the loader points at PLOMADA_DEV_DIR when it is set.
      def reload!(dir = defined?(PLUGIN_DIR) ? PLUGIN_DIR : __dir__)
        stop
        verbose = $VERBOSE
        $VERBOSE = nil
        files = Dir.glob(File.join(dir, '**', '*.rb')).sort
        main = files.delete(File.join(dir, 'main.rb'))
        files.each { |f| load f }
        load main if main # last: its file_loaded? guard keeps the menu from doubling
        $VERBOSE = verbose
        start
      end
    end
  end

  unless file_loaded?(__FILE__)
    menu = UI.menu('Extensions').add_submenu(EXTENSION_NAME)
    menu.add_item('Settings...') { SettingsDialog.show }
    menu.add_item('Restart server') { App.restart }
    menu.add_separator
    menu.add_item('Convert file version...') { SU::SkpVersion.dialog }
    file_loaded(__FILE__)
    App.start
    at_exit { App.stop } # 0.7.1: leave no stale instance entry behind
  end
end
