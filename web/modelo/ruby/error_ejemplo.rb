require_relative '00_datos'

K.walls([{ path: Casa::ALTA, closed: true, side: 'left',
           openings: [{ at: 900, width: 1500, height: 2300, arch: 750 },
                      { at: 5200, width: 1500, height: 2300 }] }],
        z: Casa::PISO_1, height: 2700, thickness: 250,
        name: 'N01 Muros', material: 'Revoque')
