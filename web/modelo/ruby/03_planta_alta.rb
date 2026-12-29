require_relative '00_datos'

puertas = [900, 3600].map do |x|
  { at: x, width: 1500, height: 2300, arch: 750 }
end
corrediza = { at: 7300, width: 2200, height: 2200, leaf: 'sliding', open: 45 }
fondo = [12_000, 14_600, 18_400].map do |x|
  { at: x, width: 1200, height: 1200, sill: 900 }
end

K.walls([{ path: Casa::ALTA, closed: true, side: 'left',
           openings: puertas + [corrediza] + fondo }],
        z: Casa::PISO_1, height: 2700, thickness: 250,
        name: 'N01 Muros', material: 'Revoque')

K.roof(Casa::ALTA, kind: 'hip', base: Casa::ALERO,
       pitch: 24, overhang: 500, thickness: 160,
       name: 'Cubierta', material: 'Teja')

# Sube por afuera y llega justo a la terraza
K.stairs([10_650, 2000], rise: Casa::PISO_1, width: 1100,
         direction: 90, name: 'Escalera', material: 'Revoque')

K.slab([[10_000, 6760], [11_200, 6760], [11_200, 8000], [10_000, 8000]],
       top: Casa::PISO_1, thickness: 3200, name: 'Descanso', material: 'Revoque')
