require_relative '00_datos'
K.slab([[-950, -1750], [7000, -1750, 0.4142], [11_750, 3000], [11_750, 8950], [-950, 8950]],
       top: -150, thickness: 150, name: 'Escalón', material: 'Piedra')
K.slab([[-3200, -4200], [14_200, -4200], [14_200, 10_400], [-3200, 10_400]],
       top: -300, thickness: 260, name: 'Tablero', material: 'Roble')
# Árboles de maqueta: discos sobre un tronco
[[-2000, -2600, 1.0], [12_600, 9200, 1.25], [-2050, 9300, 1.35]].each_with_index do |(x, y, s), n|
  K.group("Árbol #{n + 1}") do |g|
    K.slab(K.circle([x, y], 110), top: 5000 * s, thickness: (5000 * s) + 300, material: 'Roble', into: g)
    9.times do |i|
      d = 2300 * s * Math.sin(Math::PI * (i + 1.2) / 10.6)
      K.slab(K.circle([x, y], d), top: (1700 + (i * 390)) * s, thickness: 110, material: '#A9AF9A', into: g)
    end
  end
end
