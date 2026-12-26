@echo off
rem Lanzador de FF-MTG: doble clic y listo.
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0iniciar.ps1" %*
if errorlevel 1 (
  echo.
  echo No se pudo arrancar FF-MTG. Revisa el mensaje de arriba.
  pause
)
