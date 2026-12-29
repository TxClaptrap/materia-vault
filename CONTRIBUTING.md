# Contributing

Gracias por querer mejorar Materia Vault. Es un proyecto local, sin dependencias
externas y pensado para ejecutarse en Windows con Python 3.10+.

## Requisitos

- Python 3.10 o superior (probado con 3.13/3.14).
- Windows para los lanzadores `.bat`/`.ps1`; el resto del código es portable.
- Sin dependencias de terceros: solo biblioteca estándar.
- Para pruebas no hace falta red: los fixtures son sintéticos.

## Cómo ejecutar

```powershell
python -m app.cli init
python -m app.cli serve --open
```

La app escucha en `http://127.0.0.1:8765`. Los datos viven en `data/` y no se
versionan.

## Tests

```powershell
python -m unittest discover -s tests -t .
```

La suite usa bases de datos temporales y no toca `data/ffmtg.db`. Si añades una
funcionalidad, añade o adapta pruebas. No se aceptan PRs con tests rojos.

## Estilo

- Python: 4 espacios, nombres claros, docstrings breves, sin dependencias.
- JavaScript/CSS: vanilla, sin build; mantén el tema oscuro y el responsive
  (360–430 px).
- Textos de UI: cortos, neutros, sin primera persona y sin punto final en
  hints/labels de una línea.
- No rompas la API existente sin necesidad; documenta cambios en README.

## Pull requests

1. Abre un issue o describe el problema en el PR.
2. Haz cambios pequeños y enfocados.
3. Ejecuta la suite completa y, si toca UI, revisa móvil.
4. Explica qué cambia, cómo probarlo y si requiere reiniciar el servidor.

## Datos personales

No subas `data/`, `config/settings.json`, CSV de colecciones, bases de datos,
logs, capturas con datos reales ni rutas personales. Usa fixtures sintéticos.
Los secretos (tokens, claves) nunca deben aparecer en el repositorio.
