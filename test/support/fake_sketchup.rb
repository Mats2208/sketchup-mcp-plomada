# frozen_string_literal: true

# A small stand-in for the SketchUp API: groups, loose faces and edges, and an undo stack with the rules
# execute_ruby relies on (one operation at a time, transparent ones merge, empty ones are dropped, an abort
# reverts only the open one). The rules themselves are checked on the real one by scripts/live_ruby.py.
class Length < Numeric
  def initialize(value)
    super()
    @value = value.to_f
  end

  def to_f = @value
end

module Geom
  class Point3d
    attr_reader :x, :y, :z

    def initialize(x = 0, y = 0, z = 0)
      @x = x.to_f
      @y = y.to_f
      @z = z.to_f
    end

    def to_a = [x, y, z]
  end

  class Vector3d < Point3d; end

  class BoundingBox
    attr_reader :min, :max

    def initialize(points = [])
      return if points.empty?

      @min = Point3d.new(*(0..2).map { |i| points.map { |p| p[i] }.min })
      @max = Point3d.new(*(0..2).map { |i| points.map { |p| p[i] }.max })
    end

    def empty? = @min.nil?
    def width = max.x - min.x
    def height = max.y - min.y
    def depth = max.z - min.z
  end
end

module Sketchup
  class << self
    attr_accessor :active_model, :quits

    def undo = active_model.undo!
    def quit = self.quits = quits.to_i + 1
    def open_file(_path) = true
  end

  class Entity
    class << self
      attr_accessor :last_id
    end
    self.last_id = 0

    attr_reader :entityID, :parent

    def initialize(model, parent)
      @model = model
      @parent = parent
      @entityID = (Entity.last_id += 1)
      @valid = true
      model.objects << self
    end

    def persistent_id = entityID + 1000
    def valid? = @valid
    def typename = self.class.name.split('::').last

    def erase!
      @valid = false
      @parent.entities.items.delete(self)
    end
  end

  class Edge < Entity
    attr_accessor :faces, :a, :b

    Vertex = Struct.new(:position)
    def start = Vertex.new(Geom::Point3d.new(*a))
    def points = [a, b]
  end

  class Face < Entity
    attr_accessor :points
  end

  class Entities
    include Enumerable
    attr_reader :items

    def initialize(model, owner)
      @model = model
      @owner = owner
      @items = []
    end

    def each(&) = @items.dup.each(&)
    def length = @items.size

    def add_group = place(Group.new(@model, @owner), ComponentDefinition.new(@model, true))
    def add_instance(defn) = place(ComponentInstance.new(@model, @owner), defn)

    def place(inst, defn)
      inst.definition = defn
      @items << inst
      inst
    end

    def add_edge(a, b)
      e = Edge.new(@model, @owner)
      e.a = a
      e.b = b
      e.faces = []
      @items << e
      e
    end

    def add_face(points)
      f = Face.new(@model, @owner)
      f.points = points
      @items << f
      f
    end

    # A closed box in inches: 6 faces and 12 edges, or 5 faces without its lid.
    def add_box(min, max, lid: true)
      ends = [min, max]
      place = ->(c) { (0..2).map { |i| ends[c[i]][i] } }
      corners = [0, 1].product([0, 1], [0, 1])
      sides = [0, 1, 2].product([0, 1])
      sides.delete([2, 1]) unless lid
      faces = sides.to_h { |axis, s| [[axis, s], add_face(corners.select { |c| c[axis] == s }.map(&place))] }
      corners.combination(2).select { |a, b| a.zip(b).count { |x, y| x != y } == 1 }.each do |a, b|
        add_edge(place.call(a), place.call(b)).faces = faces.select { |(i, s), _| a[i] == s && b[i] == s }.values
      end
    end
  end

  class ComponentDefinition < Entity
    attr_accessor :name
    attr_reader :entities

    def initialize(model, group)
      super(model, nil)
      @group = group
      @entities = Entities.new(model, self)
      @name = group ? "Group##{entityID}" : "Component##{entityID}"
      model.definitions << self
    end

    def group? = @group
    def image? = false
    def instances = @model.objects.select { |o| o.is_a?(ComponentInstance) && o.valid? && o.definition.equal?(self) }
    def points = entities.flat_map(&:points)
    def bounds = Geom::BoundingBox.new(points)
  end

  Transformation = Struct.new(:to_a)
  Layer = Struct.new(:name, :visible) { def visible? = visible }

  class ComponentInstance < Entity
    attr_accessor :definition, :name, :layer, :material, :hidden, :at

    def initialize(model, parent)
      super
      @name = ''
      @layer = model.layers.first
      @at = [0.0, 0.0, 0.0]
    end

    def entities = definition.entities
    def hidden? = hidden ? true : false
    def transformation = Transformation.new([1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, *at, 1.0])
    def points = definition.points.map { |p| p.each_index.map { |i| p[i] + at[i] } }
    def bounds = Geom::BoundingBox.new(points)

    def manifold?
      edges = entities.grep(Edge)
      !edges.empty? && entities.all? { |e| e.is_a?(Edge) || e.is_a?(Face) } && edges.all? { |e| e.faces.size == 2 }
    end
  end

  class Group < ComponentInstance; end

  # Named by su/library.rb when it loads.
  %i[Image Text Dimension ConstructionLine ConstructionPoint SectionPlane].each { |name| const_set(name, Class.new(Entity)) }

  class View
    def write_image(options) = File.write(options[:filename], 'image')
  end

  class Model
    attr_reader :entities, :definitions, :layers, :materials, :pages, :objects, :undo_stack, :active_view, :attributes
    attr_accessor :saves

    def initialize
      @objects = []
      @definitions = []
      @layers = [Layer.new('Untagged', true)]
      @materials = []
      @pages = []
      @attributes = {}
      @entities = Entities.new(self, self)
      @undo_stack = []
      @active_view = View.new
      @saves = 0
      Sketchup.active_model = self
    end

    def get_attribute(dict, key) = attributes[[dict, key]]
    def set_attribute(dict, key, value) = attributes[[dict, key]] = value
    def save(*) = self.saves += 1
    def export(path, _options = nil) = File.write(path, 'data').positive?

    # A native importer closes the open operation.
    def import(_path)
      commit_operation
      true
    end

    def start_operation(label, _disable_ui = false, _next = false, transparent = false)
      commit_operation if @open
      @open = [state, label, transparent]
      true
    end

    def commit_operation
      return false unless @open

      before, label, transparent = @open
      @open = nil
      return tell(:onTransactionEmpty) if before == state

      undo_stack.push([before, label]) unless transparent && !undo_stack.empty?
      tell(:onTransactionCommit)
    end

    def add_observer(observer) = observers.push(observer).any?
    def remove_observer(observer) = !observers.delete(observer).nil?
    def observers = (@observers ||= [])

    def tell(what)
      observers.each { |o| o.public_send(what, self) }
      true
    end

    def abort_operation
      return false unless @open

      before, _label, transparent = @open
      @open = nil
      # SketchUp 2025 takes the operation a transparent one continues down with it
      before = undo_stack.pop[0] if transparent && !undo_stack.empty?
      restore(before)
      true
    end

    def undo!
      entry = undo_stack.pop
      restore(entry[0]) if entry
    end

    private

    def state
      lists = [@objects, @definitions, @layers, @materials, @pages, @attributes] +
              [@entities, *@definitions.map(&:entities)].map(&:items)
      [lists.map { |l| [l.object_id, l, l.dup] },
       @objects.map { |o| [o, o.instance_variables.to_h { |v| [v, o.instance_variable_get(v)] }] }]
    end

    def restore(saved)
      lists, objects = saved
      lists.each { |_, list, was| list.replace(was) }
      objects.each { |o, was| was.each { |k, v| o.instance_variable_set(k, v) } }
    end
  end
end

module UI
  def self.messagebox(_text) = raise('a dialog opened')
end
