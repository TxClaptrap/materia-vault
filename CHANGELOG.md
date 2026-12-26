# Changelog

Todas las versiones relevantes de Materia Vault. Formato basado en
[Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y versionado
[semver](https://semver.org/lang/es/).

## [0.1.0] — 2026-12-26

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
