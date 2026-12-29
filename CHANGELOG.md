# Changelog

Todas las versiones relevantes de Materia Vault. Formato basado en
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado
[semver](https://semver.org/lang/es/).

## [Unreleased]

### Added

- Aislamiento por instalación: `data/.instance` y `/api/health`; el lanzador
  reutiliza su servidor si ya está arrancado o busca otro puerto libre.
- `crear-exe.ps1`: opciones `-Limpio` y `-Payload` para reutilizar un portable.
- `crear-portable.ps1 -Limpio`: cura candidatas y audita el catálogo contra
  `all_cards` antes de empaquetar.
- Paginador con números, primera/última página y salto de 10.
- Datos de prueba con precios reales de Scryfall y páginas que se recolocan si
  la página actual ya no existe.
- `VERSION` como fuente única de la versión; `VERSIONING.md` y este
  `[Unreleased]`.
- CI en GitHub Actions (Ubuntu y Windows, Python 3.12) y README con sección de
  versionado y enlaces de contribución.

### Changed

- Sin `backdrop-filter` en CSS (menos CPU y sin parpadeo); el resumen ya no
  parpadea al refrescarse y deja de sondear la sincronización al salir de
  Avanzado.
- Diálogo de confirmación propio (`askConfirm`) en lugar de `confirm()` nativo.
- `config/settings.json` ya no se cuela en el portable público (`-Limpio`).
- El lanzador `.exe` actualiza también `VERSION`, `LICENSE`, `ATTRIBUTION.md`
  y `CHANGELOG.md`, y no pisa `config/settings.json` al actualizar el código.
- `/api/health` publica la versión real de `app.__version__`.

### Fixed

- El servidor muere con el lanzador `.exe` (Job Object de Windows).
- Los tests de backup y precios ya no reescriben `config/settings.json`: usan
  un fichero temporal (`aislar_settings`) como el resto de la suite.
- Documentación de build actualizada: `MateriaVault.exe`, carpeta
  `MateriaVault` y sin mención a una regla de firewall que ya no existe.

## [0.1.0] - 2026-12-26

Primera versión pública.

### Añadido

- Colección agrupada por **impresión + acabado**, con pastillas NF/F y
  cantidades por variante.
- Catálogo de los sets de Final Fantasy en **todos los idiomas** (Scryfall),
  con curación de sets genéricos y auditoría contra el bulk.
- **Faltantes** con filtros por set, rareza, color, tipo, coste, idioma y
  acabado, incluido el filtro **«Sin ninguna copia»**.
- **Artes** (art cards) con revisión propia: normales sin firma (CardTrader) y
  doradas firmadas (Scryfall).
- **Listas** personalizadas con importación y exportación CSV, y paso a la
  colección.
- **Alertas de precio** por grupo y acabado.
- **Resumen** con valor total, reparto por set/rareza/color y gráfica del valor
  de la colección en el tiempo.
- **Precios** de Cardmarket en EUR vía Scryfall, con N/D explícito y
  comparación entre idiomas.
- **Imágenes offline**: descarga completa de la caché (pequeña, normal y
  grande) desde la app o con `python -m app.cli download-images`.
- **Datos de prueba**: `python -m app.cli demo-data` o el botón
  **Avanzado → Datos de prueba**.
- **Deshacer/rehacer** de los cambios manuales.
- **Copias de seguridad** automáticas antes de cada escritura, con retención y
  carpeta extra opcional.
- **Exportación** a ManaBox, Moxfield, Archidekt, Deckbox y Cardmarket, más ZIP
  completo y ficha HTML para compartir.
- **PWA** instalable en el móvil por la red local.
- **Portable** (ZIP con Python embebido) y **.exe** de escritorio con WebView2.
- Interfaz en español, tema oscuro, tipografía Cinzel para títulos.

### Notas

- Los precios son estimaciones diarias de Cardmarket vía Scryfall, no ofertas en
  vivo.
- El histórico de valor empieza el día en que se usa la app: Scryfall solo
  publica el precio del día.
- Proyecto fan content no oficial: ver `ATTRIBUTION.md`.

[Unreleased]: https://github.com/TxClaptrap/materia-vault/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/TxClaptrap/materia-vault/releases/tag/v0.1.0
