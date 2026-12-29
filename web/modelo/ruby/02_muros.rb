require_relative '00_datos'

arcos = [900, 2900, 4900].map do |x|
  { at: x, width: 1300, height: 2500, arch: 650, id: "arco_#{x}" }
end
ranuras = 5.times.map do |i|
  { at: 7500 + (i * 820), width: 420, height: 2000, sill: 500 }
end
fondo = [18_300, 21_800, 28_200, 31_200].map do |x|
  { at: x, width: 1600, height: 1300, sill: 900 }
end

# Un solo sólido: inglete, curva y huecos con jambas
K.walls([{ path: Casa::PLANTA, closed: true, side: 'left',
           openings: arcos + ranuras + fondo },
         { path: [[6600, 0], [6600, 8000]], thickness: 150,
           openings: [{ at: 3500, width: 900, height: 2100 }] }],
        height: 3000, thickness: 250,
        name: 'N00 Muros', material: 'Revoque')

K.slab(Casa::PLANTA, top: Casa::PISO_1, thickness: 200,
       name: 'N01 Losa', material: 'Revoque')
