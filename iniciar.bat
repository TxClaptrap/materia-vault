@echo off
rem Lanzador de Materia Vault: doble clic y listo.
setlocal
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0iniciar.ps1" %*
if errorlevel 1 (
  echo.
  echo No se pudo arrancar Materia Vault. Revisa el mensaje de arriba.
  pause
)
