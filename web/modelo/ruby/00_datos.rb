# Datos de la casa. Milímetros, z hacia arriba. Los demás scripts leen de acá.
K = Plomada::Kit unless defined?(K)

module Casa
  # [x, y, bulge]: 0.4142 es un cuarto de círculo
  PLANTA = [[0, 0], [7000, 0, 0.4142], [10_000, 3000],
            [10_000, 8000], [0, 8000]].freeze
  ALTA   = [[0, 3200], [6000, 3200], [6000, 8000], [0, 8000]].freeze
  ZOCALO = [[-600, -1400], [7000, -1400, 0.4142], [11_400, 3000], [11_400, 8600], [-600, 8600]].freeze
  PISO_1 = 3200
  ALERO  = 5900

  K.material('Revoque', '#EFEAE0')
  K.material('Piedra', '#CFC9BE')
  K.material('Teja', '#B8502A')
  K.material('Roble', '#B98E5C')
  K.material('Acero', '#333638')
  K.material('Eje', '#1F3A4D')
end
