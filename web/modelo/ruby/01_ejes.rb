require_relative '00_datos'

# Los ejes antes que los muros: la planta, dibujada en el piso
K.group('Ejes', tag: 'Ejes') do |g|
  [Casa::PLANTA, Casa::ALTA].each do |eje|
    K.sweep(eje, [[-25, 0], [25, 0], [25, 12], [-25, 12]],
            closed: true, material: 'Eje', into: g)
  end
  Casa::PLANTA.each do |x, y|
    K.slab(K.circle([x, y], 260), thickness: 40, top: 40, material: 'Teja', into: g)
  end
end

K.slab(Casa::ZOCALO, thickness: 150, name: 'Zócalo', material: 'Piedra')
