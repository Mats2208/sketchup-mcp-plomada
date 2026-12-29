#!/bin/bash
# Renders finales en dos procesos a la vez (GPU local).
cd "$(dirname "$0")/.."; B="/c/Program Files/Blender Foundation/Blender 5.3/blender.exe"
r(){ "$B" -b --factory-startup -P scripts/render.py -- "$@" 2>&1 | grep -E "LISTO|SIN|MATCAD|Error|Traceback"; }
r etapas despiece & r calle cad kit & wait; echo FIN
