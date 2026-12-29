require_relative '00_datos'
planta, alta, piso = Casa::PLANTA, Casa::ALTA, Casa::PISO_1
buscar = ->(n) { Sketchup.active_model.entities.grep(Sketchup::Group).find { |g| g.name == n } }

# Una moldura es un perfil que recorre un camino
moldura = [[0, 0], [40, 0], [40, 70],
           [110, 140], [110, 250], [0, 250]]
K.sweep(planta, moldura, z: 2950, closed: true,
        name: 'Cornisa', material: 'Revoque')
K.sweep(alta, moldura, z: 5600, closed: true,
        name: 'Cornisa alta', material: 'Revoque')

# Una hoja por hueco, y la baranda sigue la escalera
hojas = K.joinery(buscar['N00 Muros'], name: 'N00 Carpintería')
K.joinery(buscar['N01 Muros'], name: 'N01 Carpintería')
K.railing(buscar['Escalera'], side: 'right', height: 1000,
          name: 'Baranda escalera')

# Los arcos de la galería quedan abiertos
hojas.entities.to_a.each do |h|
  h.erase! if h.respond_to?(:name) && h.name.start_with?('arco')
end
K.curtain_wall([[250, 2300], [6525, 2300]], height: 3000,
               transoms: [2200], spacing: 1050, name: 'Galería')

K.railing([[130, 3200], [130, 130], [7000, 130, 0.4142], [9870, 3000], [9870, 6760]],
          z: piso, height: 1000, name: 'Baranda terraza')
K.railing([[11_130, 6760], [11_130, 7930], [6000, 7930]],
          z: piso, height: 1000, name: 'Baranda descanso')

K.group('Pérgola', material: 'Roble') do |g|
  [6400, 9300].product([3500, 7400]) { |x, y| K.box([x, y, piso], [x + 120, y + 120, piso + 2150], into: g) }
  [3500, 7400].each { |y| K.box([6100, y, piso + 2150], [9700, y + 120, piso + 2330], into: g) }
  11.times { |i| K.box([6200 + (i * 325), 3200, piso + 2330], [6260 + (i * 325), 7820, piso + 2450], into: g) }
end
