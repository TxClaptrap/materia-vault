# API local

Servidor HTTP sin frameworks (`http.server`) que escucha en
`http://127.0.0.1:8765`. Todas las respuestas son JSON salvo las descargas
(CSV, ZIP, HTML, imágenes) y los estáticos de `web/`.

- Sin autenticación: la app es local. Si activas el acceso por LAN, cualquiera
  en tu red puede entrar; actívalo solo en redes de confianza.
- Los `POST` reciben JSON (`Content-Type: application/json`).
- Los errores devuelven `{"error": "mensaje"}` con código 400/404/500.
- Los listados paginan con `page` y `per_page`.

## Estado y ajustes

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/health` | Comprobación rápida de vida |
| GET | `/api/license` | Texto de la licencia MIT |
| GET | `/api/summary` | Resumen: colección, valor, por set/rareza/color, alertas |
| GET | `/api/filters` | Valores disponibles para los filtros |
| GET | `/api/settings` | Ajustes actuales |
| POST | `/api/settings` | Cambia ajustes (parcial) |
| POST | `/api/server/restart` | Reinicia el servidor |
| GET | `/api/sync/status` | Estado de la sincronización en curso |
| GET | `/api/sync/log` | Historial de sincronizaciones |
| POST | `/api/sync/catalog` | Lanza la sincronización de catálogo |
| POST | `/api/sync/prices` | Lanza la actualización de precios |
| POST | `/api/sets/check` | Busca sets nuevos de Final Fantasy |

## Colección

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/collection` | Galería agrupada por impresión (`q`, `set`, `rarity`, `finish`, `language`, `color`, `type`, `cmc_min`, `cmc_max`, `repeated`, `kind`, `sort`) |
| POST | `/api/collection/add` | Añade copias de una variante |
| POST | `/api/collection/remove` | Quita copias |
| POST | `/api/collection/reset` | Vacía la colección (exige `{"confirm":"RESET"}`) |
| POST | `/api/collection/item/{id}` | Edita cantidad, estado, precio o notas |
| DELETE | `/api/collection/item/{id}` | Borra un ejemplar |
| GET | `/api/variant/{vid}` | Estado de una variante |
| GET | `/api/group/{group_key}` | Detalle de un grupo (impresión) |
| GET | `/api/card/{scryfall_id}` | Ficha completa de una impresión |
| GET | `/api/price-compare?scryfall_id=…` | Precio por idioma y acabado |

## Faltantes y descartes

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/missing` | Faltantes agrupados (`kind=none` para «sin ninguna copia», `include_art`) |
| GET | `/api/missing/export.csv` | Exporta los faltantes |
| POST | `/api/missing/ignore` | Descarta un grupo + acabado |
| POST | `/api/missing/restore` | Restaura un descarte |
| POST | `/api/missing/restore-group` | Restaura todos los acabados de un grupo |
| GET | `/api/missing/ignored` | Lista de descartadas |

## Listas

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/lists` | Todas las listas |
| POST | `/api/lists` | Crea una lista |
| POST | `/api/lists/{id}` | Renombra o cambia la descripción |
| DELETE | `/api/lists/{id}` | Borra la lista (no las cartas) |
| GET | `/api/lists/{id}/items` | Cartas de la lista |
| POST | `/api/lists/{id}/items` | Añade una carta |
| POST | `/api/lists/items/{id}` | Edita cantidad o notas |
| DELETE | `/api/lists/items/{id}` | Quita la carta de la lista |
| POST | `/api/lists/items/{id}/move` | Mueve a otra lista |
| POST | `/api/lists/items/{id}/move-to-collection` | Pasa a la colección |
| GET | `/api/lists/{id}/export.csv` | Exporta la lista |

## Importar y exportar

| Método | Ruta | Qué hace |
| --- | --- | --- |
| POST | `/api/import` | Reimporta el CSV de ManaBox configurado |
| POST | `/api/import/collection` | Importa un CSV de colección (multipart) |
| POST | `/api/import/list` | Importa un CSV de listas |
| POST | `/api/import/artcards` | Importa artes |
| POST | `/api/import/zip` | Restaura una copia completa |
| GET | `/api/export/collection.csv` | Exporta la colección (`format=own\|manabox\|moxfield\|…`) |
| GET | `/api/export/lists.csv` | Exporta todas las listas |
| GET | `/api/export/ignored.csv` | Exporta las descartadas |
| GET | `/api/export/zip` | Copia completa (CSV + listas + artes + metadatos) |
| POST | `/api/compare` | Compara un CSV con la colección sin tocar nada |

## Artes

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/artcards` | Lista de artes (`status`, `q`, `owned`) |
| POST | `/api/artcards` | Crea una arte |
| GET | `/api/artcards/{id}` | Detalle |
| POST | `/api/artcards/{id}` | Edita |
| POST | `/api/artcards/{id}/owned` | Marca como poseída |
| GET | `/api/artcards/{id}/image` | Imagen de la arte |
| GET | `/api/artcards/candidates` | Candidatas del catálogo |
| POST | `/api/artcards/from-catalog/{id}` | Añade desde el catálogo |
| POST | `/api/artcards/populate` | Carga todas las artes del catálogo |
| GET | `/api/artcards/export.csv` | Exporta las artes |

## Imágenes

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/image/{scryfall_id}?size=small\|normal\|large\|png&face=front\|back` | Imagen cacheada (la descarga si falta) |
| GET | `/api/seticon/{code}` | Icono del set (SVG) |
| POST | `/api/images/prefetch` | Calienta la caché de una página |
| POST | `/api/images/download-all` | Descarga todas las imágenes en segundo plano |
| GET | `/api/images/download-all` | Progreso de esa descarga |

## Histórico, alertas y actividad

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/value-history?days=90` | Puntos del valor de la colección |
| GET | `/api/alerts` | Alertas de precio |
| POST | `/api/alerts` | Crea una alerta |
| DELETE | `/api/alerts/{id}` | Borra una alerta |
| POST | `/api/alerts/{id}/ack` | Marca como vista |
| GET | `/api/activity` | Historial de cambios manuales |
| POST | `/api/activity/{id}/undo` | Deshacer |
| POST | `/api/activity/{id}/redo` | Rehacer |

## Catálogo, curación y mantenimiento

| Método | Ruta | Qué hace |
| --- | --- | --- |
| GET | `/api/inclusion` | Sets incluidos, pendientes y descartados |
| POST | `/api/inclusion` | Cambia el estado de un set |
| GET | `/api/coverage` | Informe de cobertura (JSON) |
| GET | `/api/coverage.md` | Informe en Markdown |
| POST | `/api/coverage/report` | Regenera `docs/coverage.md` |
| GET | `/api/candidates` | Candidatas a entrar en el catálogo |
| POST | `/api/candidates/{id}/promote` | Promueve una candidata |
| POST | `/api/candidates/{id}/dismiss` | Descarta una candidata |
| GET | `/api/curation` | Resumen de curación |
| GET | `/api/curation.csv` | CSV de curación |
| POST | `/api/curate` | Ejecuta reglas y curación |
| GET | `/api/bulk` | Estado del bulk de Scryfall |
| GET | `/api/backups` | Copias de seguridad |
| POST | `/api/backups/extra/test` | Prueba la carpeta de copia extra |
| POST | `/api/demo-data` | Carga datos de prueba (exige `{"confirm":"DEMO"}`) |
| GET | `/api/share/collection.html` | Ficha HTML autocontenida para compartir |

## Ejemplos

```powershell
# Resumen
curl http://127.0.0.1:8765/api/summary

# Faltantes sin ninguna copia, solo cartas
curl "http://127.0.0.1:8765/api/missing?kind=none&per_page=24"

# Descargar todas las imágenes
curl -X POST http://127.0.0.1:8765/api/images/download-all -H "Content-Type: application/json" -d "{}"
```
