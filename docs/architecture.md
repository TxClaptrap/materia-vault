# Arquitectura

Materia Vault es una aplicación **local** de una sola pieza: un proceso Python
que sirve una web estática y una API JSON, con SQLite como única base de datos.
No hay build de frontend, ni Node, ni frameworks, ni dependencias externas.

```
┌──────────────────────────────────────────────┐
│  Navegador / WebView2 (ventana del .exe)     │
│  web/index.html · styles.css · app.js · sw.js│
└───────────────┬──────────────────────────────┘
                │ HTTP 127.0.0.1:8765
┌───────────────▼──────────────────────────────┐
│  app/server.py  (http.server + Api.handle)   │
│  rutas regex → métodos Api.*                 │
└───────────────┬──────────────────────────────┘
                │
   ┌────────────┼─────────────┬──────────────┐
   ▼            ▼             ▼              ▼
 SQLite      Scryfall      CardTrader    data/cache
 app/db.py   app/scryfall  app/artcards  app/images
```

## Capas

| Capa | Ficheros | Responsabilidad |
| --- | --- | --- |
| Entrada | `app/cli.py`, `app/server.py` | Argumentos de consola y rutas HTTP |
| Dominio | `app/catalog.py`, `app/collection.py`, `app/groups.py`, `app/lists.py`, `app/alerts.py`, `app/artcards.py`, `app/prices.py`, `app/history.py` | Reglas de negocio |
| Datos | `app/db.py`, `app/schema.sql`, `app/transfer.py`, `app/backup.py` | SQLite, migraciones, import/export, copias |
| Red | `app/scryfall.py`, `app/artcards.py`, `app/images.py` | Cliente Scryfall con rate limit, CardTrader, caché de imágenes |
| Presentación | `web/` | HTML/CSS/JS vanilla, sin build |

## Decisiones que explican el resto

**Una tarjeta = una impresión + acabado.** La unidad de negocio es el *grupo*
(`set_code|collector_number|oracle_id`) con sus acabados `nonfoil` y `foil`. La
colección y los faltantes se agrupan así para que dos impresiones del mismo
nombre no se mezclen y para que tener la normal no oculte que falta la foil.

**El catálogo es la fuente de verdad de los faltantes.** `printings` guarda
todas las impresiones incluidas (todos los idiomas), `variants` cada
combinación impresión + acabado + idioma, y `collection_items` solo la
propiedad real. Los faltantes se calculan, no se guardan.

**Curación explícita.** Los sets genéricos (`pfin`, `pf25`, `ppro`…) no se
incluyen enteros: entran por carta, con reglas (`app/curation.py`), candidatas y
auditoría contra el bulk de Scryfall (`app/bulk.py`). Así el catálogo no se
llena de cartas que no son de Final Fantasy.

**Todo dentro del proyecto.** `data/` (BD, caché, backups) y `config/` viven
junto al código. Nada de AppData ni registro. Eso es lo que hace que la carpeta
sea portable y que el `.exe` pueda actualizar el código sin tocar los datos.

**Escrituras con copia previa.** `backup.backup_before_write()` copia la BD
antes de importar, resetear o cargar datos de prueba, con retención
configurable.

**Migraciones idempotentes.** `db.init_db()` ejecuta `schema.sql` (todo
`IF NOT EXISTS`) y luego añade columnas que falten con `_ensure_column`. Abrir
una base antigua nunca rompe.

## Rendimiento

- Una consulta por página en vez de N+1: `groups._finish_data_bulk()` resuelve
  acabados, propiedad y precio de toda la página con un `IN (...)`.
- Índices de expresión para la clave de grupo y cubriente para conteos.
- `PRAGMA temp_store=MEMORY`, `cache_size`, `mmap_size` por conexión; WAL solo
  se escribe si la base aún no está en WAL.
- Estáticos con `ETag` + `Last-Modified` (304 sin cuerpo si no cambian).
- Imágenes con `loading="lazy"` y precarga opcional de la página visible.

## Frontend

- `web/app.js` es un único fichero sin módulos ni bundler: estado global
  (`state`), `api()` para hablar con el servidor y render por plantillas de
  string.
- `web/sw.js` da soporte PWA (instalable en el móvil) con estrategia
  *network-first* para los estáticos.
- `web/styles.css` usa variables CSS, container queries para la rejilla y
  `scrollbar-gutter: stable` para evitar el bucle de scroll.

## El .exe

`tools/launcher/FFMTG.cs` es un WinForms con WebView2:

1. Busca un puerto libre y arranca `python -m app.cli serve`.
2. Abre una ventana sin bordes estándar (barra de título propia, esquinas
   redondeadas en Windows 11, DPI por monitor).
3. Si el `.exe` trae código más nuevo que el de la carpeta de datos, lo
   actualiza (payload ZIP al final del ejecutable) sin tocar `data/`.

**Un servidor por instalación.** Cada instalación guarda un identificador en
`data/.instance` y lo publica en `/api/health`. Si el puerto 8765 ya está
ocupado, el lanzador comprueba si el servidor que responde es el suyo:

- mismo identificador → reutiliza ese servidor (dos ventanas, una colección);
- otro identificador u otro programa → arranca su propio servidor en el
  siguiente puerto libre (8766, 8767…).

Así dos copias de la app (o un `.exe` recién descargado y un portable ya
abierto) nunca mezclan colecciones.

Ver [`build.md`](build.md).
