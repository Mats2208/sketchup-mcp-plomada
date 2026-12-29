@echo off
rem SketchUp propio y aislado para este proyecto: puerto 7886, token en modelo\home. No toca otro que este abierto.
set "PLOMADA_PORT=7886"
set "PLOMADA_HOME=%~dp0..\modelo\home"
start "" "C:\Program Files\SketchUp\SketchUp 2025\SketchUp\SketchUp.exe" "%~dp0..\modelo\home\vacio.skp"
