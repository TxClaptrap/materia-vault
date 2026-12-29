<!-- SPDX-License-Identifier: MIT -->
# Manual de Materia Vault

Documentación completa de la aplicación: modelo de datos, catálogo, precios,
imágenes, API local, CLI, pruebas y guía de uso.

> **Materia Vault** es el nombre de la app (antes se llamaba FF-MTG). El
> identificador interno `ff-mtg` se mantiene en rutas, formatos de exportación y
> nombres de ficheros para no romper nada.

Proyecto open source bajo licencia **MIT** (ver `LICENSE`). Es **fan content no
oficial**: no está afiliado a Wizards of the Coast, Scryfall ni Cardmarket. Los
datos e imágenes vienen de Scryfall y los precios son estimaciones de Cardmarket
vía Scryfall; ver `ATTRIBUTION.md`.

Aplicación **portable y local** para gestionar una colección de MTG Final Fantasy:
importa el CSV de ManaBox, sincroniza el catálogo de Scryfall (todos los idiomas),
calcula faltantes por variante, guarda precios Cardmarket en EUR y mantiene una
lista aparte de revisión para las **art cards**.

- Interfaz web servida en `http://127.0.0.1:8765` (solo escucha en localhost).
- Datos, caché y configuración **dentro de la carpeta del proyecto**.
- **Cero dependencias externas**: solo la biblioteca estándar de Python 3.10+.
- Nada de instaladores, registro de Windows ni permisos de administrador.

---

## 1. Arranque rápido

```bat
:: doble clic, o desde una consola:
iniciar.bat
```

Eso busca Python, arranca el servidor y abre el navegador. Para parar: `Ctrl+C`
en la ventana de consola.

Alternativa manual:

```powershell
cd ff-mtg
python -m app.cli serve --open
```

Primera puesta en marcha (si partes de cero):

```powershell
python -m app.cli init                                   # crea la BD y siembra la inclusión
python -m app.cli import                                 # importa el CSV de ManaBox
python -m app.cli sync-catalog                           # catálogo completo (tarda)
python -m app.cli sync-prices                            # precios Cardmarket EUR
```

---

## 2. Estructura

```
ff-mtg/
├─ iniciar.bat / iniciar.ps1     lanzador de Windows
├─ app/
│  ├─ config.py                  rutas y ajustes (todo dentro del proyecto)
│  ├─ db.py                      conexión SQLite, transacciones, log de sync
│  ├─ schema.sql                 esquema completo (tablas e índices)
│  ├─ variants.py                clave lógica: Scryfall ID + acabado + idioma
│  ├─ importer.py                importación del CSV de ManaBox
│  ├─ catalog.py                 sincronización e inclusión auditable
│  ├─ prices.py                  precios Cardmarket EUR vía Scryfall
│  ├─ images.py                  caché local de imágenes (bajo demanda)
│  ├─ collection.py              resumen, galería, faltantes, comparación de precios
│  ├─ artcards.py                lista de revisión de art cards
│  ├─ server.py                  HTTP local + API JSON
│  └─ cli.py                     interfaz de línea de comandos
├─ web/                          UI (HTML/CSS/JS vanilla, sin build)
├─ config/
│  ├─ catalog_sets.json          semilla de inclusión (motivo + fuente)
│  └─ settings.json              ajustes de usuario (se crea al guardar)
├─ data/                         BD, caché de imágenes y logs (generado)
├─ fixtures/                     datos de prueba (CSV y cartas de Scryfall)
└─ tests/                        pruebas automatizadas (unittest)
```

---

## 3. Modelo de datos

La pieza central es la distinción entre **impresión** y **variante**.

| Concepto | Qué es | Dónde vive |
| --- | --- | --- |
| Impresión | Una carta concreta de un set y número de coleccionista, **en un idioma** (cada idioma tiene su propio Scryfall ID) | `printings` |
| Variante | Impresión + acabado (`nonfoil` / `foil` / `etched`) + idioma | `variants` |
| Propiedad | Cuántas tienes y en qué condición | `collection_items` |
| Revalorización | Precio de la variante al añadirla (`price_at_add`) | `collection_items` |
| Histórico | Precio diario por variante y valor diario de la colección | `price_history`, `value_history` |
| Alertas de precio | Tope por grupo + acabado y si ya saltó | `price_alerts` |
| Historial | Acciones manuales con su foto antes/después para deshacer | `activity_log` |
| Inclusión | Qué entra al catálogo, por qué y de dónde sale | `catalog_inclusion` |
| Art cards | Lista de revisión, nunca propiedad automática | `artcard_review`, `artcard_catalog` |

Reglas duras:

- La clave lógica de variante es **`scryfall_id` + `finish` + `language`**
  (`UNIQUE (scryfall_id, finish, language)`). Nunca se compara solo por nombre.
- **Cantidad y condición viven en `collection_items`**, no en la variante: dos
  filas del CSV pueden ser la misma variante con distinta condición o precio.
- `ManaBox ID` **no** es un identificador de fila: identifica la *impresión*, así
  que la misma carta en normal y foil lo comparte. La idempotencia de la
  importación usa una huella de fila (`import_key`).
- Cada fila del CSV se guarda entera en `collection_items.raw_json`: no se pierde
  ni un campo, aunque el esquema evolucione.
- La **UI** agrupa por *impresión lógica* (`set_code | collector_number |
  oracle_id`): una tarjeta con los acabados dentro. La BD sigue guardando por
  variante (idioma × acabado); el agrupado es solo de presentación.
- `price_at_add` se añade con migración idempotente y se rellena con
  `purchase_price` donde falte (backfill). No se pisa nunca un valor existente.

---

## 4. Catálogo: qué entra y por qué

La inclusión es **auditable**: cada set o carta tiene estado (`included`,
`pending`, `excluded`), motivo y fuente. Se siembra desde
`config/catalog_sets.json` y se puede cambiar desde la pestaña **Catálogo** de la
UI (o editando el JSON y volviendo a sembrar).

### Sets directos (incluidos)

| Set | Nombre | Contenido |
| --- | --- | --- |
| `fin` | Final Fantasy | set principal (598) |
| `fic` | Final Fantasy Commander | decks (486), incluye las usables de las Scene Box (FIC 444-462) |
| `fca` | Through the Ages | 65 cartas **usables** (masterpiece, **no** art cards) |
| `pfin` | Final Fantasy Promos | 94 promos |
| `rfin` | Regional Promos | 2 |
| `pss5` | FIN Standard Showdown | 2 |
| `tfin` / `tfic` / `wfin` | Tokens | 37 + 11 + 3 (tokens y emblemas) |
| `afin` | Art Series | 53 art cards → **revisión**, no faltantes |
| `afic` | Scene Box | 24 art cards → **revisión**, no faltantes |

### Sets genéricos (pendientes, entran por carta)

`sld`, `pmei`, `sch`, `slp`, `slc` mezclan cartas FF con cartas ajenas. No se
incluyen enteros: el sincronizador inspecciona `promo_types` y acepta la carta
si algún tipo empieza por `ff` (`ffx`, `ffvii`, `ffviii`, `ffix`, `ffxiv`,
`ffxv`, `ffxvi`, `sldbonus`…). Ejemplo real verificado:

```
Day of Judgment · SLD 1858 · flavor_name "Spira's Punishment"
promo_types ['ffx', 'universesbeyond']  → incluida por promo_types
```

Además se usa la sintaxis de grupos de Scryfall `(g:fin or g:fic) lang:any
game:paper` como **fuente complementaria**, no como garantía: no cubre promos
sueltas ni drops de Secret Lair.

### Idiomas

El catálogo se sincroniza con `include_multilingual=true`, así que entran
**todas las impresiones en todos los idiomas**, incluidas las exclusivas en
japonés. La colección importada está en inglés, pero los faltantes muestran esas
impresiones exclusivas (filtrables por idioma).

### Rate limits y parámetros de Scryfall

Según la documentación oficial de `GET /cards/search`
(<https://scryfall.com/docs/api/cards/search>):

| Aspecto | Valor | Cómo se aplica |
| --- | --- | --- |
| Rate limit de `/cards/search` | **2/s (500 ms)** | intervalo mínimo de **0,55 s** entre búsquedas |
| Resto de endpoints (`/cards/:id`, `/sets`) | 10/s | intervalo de **0,12 s** |
| `include_extras` | `false` por defecto | **siempre `true`**: tokens, emblemas, art series, planes… |
| `include_multilingual` | `false` por defecto | **siempre `true`**: todas las impresiones en todos los idiomas |
| `include_variations` | `false` por defecto | **siempre `true`**: variantes raras |
| 429 | — | se respeta `Retry-After`; si no viene, backoff exponencial |

Los tres `include_*` se envían en **todas** las sincronizaciones (sets directos,
grupos y sets genéricos) y también en el recuento de grupos. Sin ellos se
perderían tokens, memorabilia y variantes, que es justo lo que no queremos.

El cliente expone `search_delay` y `card_delay` por separado; `delay=` sigue
funcionando por compatibilidad y fija ambos.

### Copias de seguridad automáticas

Antes de **importar el CSV**, **sincronizar el catálogo** y **actualizar
precios** se crea una copia con la *backup API* de SQLite
(`sqlite3.Connection.backup`), que es consistente incluso con la base de datos
en uso y con WAL activo. Nunca se copia el fichero a pelo.

- Destino: `data/backups/ffmtg-AAAAMMDD-HHMMSS-<motivo>.db`
- Retención: las **10** más recientes (`backup_keep` en `config/settings.json`)
- Interruptor: `backup_enabled`
- Manual: `python -m app.cli backups --create --reason manual`

### Cobertura y fiabilidad

`python -m app.cli coverage` genera `docs/coverage.md` y la UI muestra el mismo
informe en la pestaña **Catálogo**. Incluye:

- impresiones y variantes por set y por idioma;
- cuántas entran por set directo, grupo, `promo_types`, nombre o manual;
- sets pendientes y excluidos;
- los Scryfall IDs del CSV: resueltos, sin resolver y fuera del catálogo;
- recuento real del grupo `(g:fin or g:fic)`;
- errores de red de la última sincronización.

El catálogo **no se declara fiable** (`complete`) mientras haya sets incluidos
sin sincronizar, candidatas sin curar, IDs del CSV sin resolver, errores en la
última sincronización **o la auditoría `all_cards` no esté hecha o deje
diferencias pendientes**. La UI mantiene la advertencia y enumera los motivos.

Los sets `sld`, `pmei`, `sch`, `slp` y `slc` se presentan como **sets genéricos
con selección por carta**, no como sets FF pendientes de incluir enteros: no son
producto Final Fantasy completo y marcarlos `included` globalmente metería
miles de cartas ajenas.

### Candidatas a curar

En los sets genéricos (`sld`, `pmei`, `sch`, `slp`, `slc`) no se hace *upsert* de
miles de cartas ajenas. En su lugar:

1. Las cartas con `promo_types` que empieza por `ff` se **incluyen** con motivo y
   fuente (`scryfall:promo_types`).
2. Las que no tienen esa marca pero su **`flavor_name`** coincide con el catálogo
   FF (señal fuerte: los drops usan el nombre del hechizo original) o su **nombre**
   coincide con una carta FF distintiva, se guardan en `catalog_candidate` como
   **pendientes**. No entran al catálogo hasta que las promuevas.
3. Se filtran nombres genéricos (`Hero`, `Bird`, `Treasure`, `Elemental`…) y los
   tokens para no llenar la lista de ruido.

Promover una candidata la descarga de Scryfall, la incluye y la marca como
`promoted`; descartarla la deja como `dismissed`. Ambas acciones quedan
registradas.

**Limitación honesta**: la detección por `flavor_name`/nombre es heurística. Un
drop de Secret Lair con arte FF y sin `promo_types` ni nombre reconocible puede
quedar fuera; por eso existe la lista de candidatas y la inclusión manual. Y al
revés: en la ejecución real aparecieron falsos positivos como *Dark Ritual*
(PMEI 2020-4) o *Hypnotic Sprite* (PMEI 2019-5), que coinciden por nombre con
cartas FF del catálogo sin serlo. Están como candidatas justamente para
descartarlas con un clic, no incluidas.

### Curación con evidencia

`config/curated_inclusions.json` contiene reglas con **fuente oficial** (MTG
Wiki). Cada regla incluye todas las impresiones, idiomas y acabados de sus
números:

| Regla | Set | Números | Fuente |
| --- | --- | --- | --- |
| `sld-summer-superdrop-2025` | SLD | 909, 1858-1872, 7001-7008 | [Summer Superdrop 2025](https://mtg.wiki/page/Secret_Lair_Drop_Series:_Summer_Superdrop_2025) |
| `sch-store-championship-2025` | SCH | 39, 40, 41 | [Final Fantasy #Promos](https://mtg.wiki/page/Final_Fantasy#Promos) |
| `pmei-ff-promos-2025-2026` | PMEI | 2025-11…2025-26, 2026-3, 2026-17 | [Final Fantasy #Promos](https://mtg.wiki/page/Final_Fantasy#Promos) |

Caso real que motivó la regla: **Colossus Hammer SLD 1866 japonés**
(`be6ba86d-f91f-4ef8-bbc9-86b8e39fe1d9`). Su `promo_types` solo trae
`universesbeyond`; la inglesa sí trae `ffxiv`. Sin la regla se quedaba fuera.
Hay un test de regresión con ese ID exacto.

`python -m app.cli curate` aplica las reglas y decide sobre las candidatas.
Cada decisión queda en `curation_decision` (motivo, fuente, regla) y se exporta
a **`docs/curation.csv`**.

Criterio de decisión, de más fuerte a más débil:

1. número en regla curada → `included`;
2. `promo_types` ff → `included`;
3. `flavor_name` que coincide con el catálogo FF → `included`;
4. regla de descarte documentada (PMEI anterior a 2025) → `dismissed`;
5. `flavor_name` de otro Universes Beyond → `dismissed`;
6. solo coincidencia de nombre → `dismissed`.

Si faltara información para decidir, la carta se queda `pending` y aparece en el
informe. **No se fuerza el cero**: en la ejecución real quedaron 0 pendientes
porque cada una tenía evidencia de descarte, no porque se descartara a ciegas.

### Auditoría con `all_cards`

**Corrección importante**: `default_cards` trae cada carta *en inglés o en el
idioma impreso si solo existe en uno*, así que **no sirve para auditar todos los
idiomas**. Se cambió a **`all_cards`**, que contiene todos los objetos en todos
los idiomas (~219 MB comprimidos).

`python -m app.cli audit-bulk`:

1. Comprueba espacio en disco antes de descargar (tamaño + 100 MB de margen).
2. Descarga **una vez** `all_cards` en `data/cache/bulk/` y guarda metadata:
   URL, fecha del bulk, bytes, **SHA-256** y duración.
3. Lo procesa en **streaming gzip+JSONL**, sin cargar el fichero en RAM.
4. Calcula lo que *debería* estar: sets incluidos, reglas curadas, cualquier
   carta con `promo_types` ff y las incluidas a mano.
5. Compara con `printings` y `variants` e **inserta lo que falte** (impresiones
   y acabados), dejando fuente y motivo.
6. Guarda el resultado en `data/cache/bulk/audit.json` y en `meta`.

Caso real que motivó el cambio: **Rograkh, Son of Rohgahh** (`pf25` 11) existe en
`en` y `ja`, ambos con `nonfoil`+`foil`. `default_cards` solo traía la inglesa;
`all_cards` trae las dos. Hay test de regresión con el ID japonés
(`e11adac1-b0bb-4cca-a4fa-28ba4352d6b0`).

Además, `python -m app.cli review-sets` valida los sets pequeños de promos
(`pf25`, `ppro`, `pspl`, `pw25`) contra `/cards/search` con
`include_extras`/`include_multilingual`/`include_variations`. Sirve para cubrir
lo que el bulk no tenga (por fecha o por variante rara).

`scan-bulk` sigue existiendo como descubrimiento rápido, pero la fuente de
verdad para fiabilidad es `audit-bulk`.

### Art cards (AFIN / AFIC)



- `AFIN` existe en versión **normal** y **gold-stamped**. Scryfall solo expone la
  normal, así que la gold-stamped se registra en `artcard_catalog` sin Scryfall
  ID propio y se puede añadir a la revisión a mano.
- `AFIC` (Scene Box) **no** tiene gold-stamped; sus cartas usables son FIC
  444-462 y siguen en el catálogo principal.
- El campo `Signed` del CSV de ManaBox **no** implica firma dorada (en el CSV
  actual todos son `false`). Por eso `signed_gold` es un campo independiente.
- La lista de revisión **se puebla automáticamente** con las 130 art cards del
  catálogo auxiliar (AFIN normal + gold-stamped, AFIC normal) en estado
  `pending`. Es idempotente y **no pisa** decisiones ya tomadas.
- Se puede relanzar con `python -m app.cli populate-artcards`, el botón
  **Cargar todas** de **Avanzado → Importar y exportar** o
  `POST /api/artcards/populate`. En ese mismo bloque están **Exportar artes
  (CSV)** e **Importar artes** (la antigua pestaña «Artes» ya no existe).
- La nota de cada fila recuerda que el usuario dice tener las AFIN
  gold-stamped y las AFIC, pero **siempre pendiente de confirmación**; no se
  deducen cantidades ni propiedad del campo `Signed`.
- Una art card **no** cuenta como poseída ni descuenta faltantes hasta que se
  marca `confirmed`. Si una art card llega como propiedad (p. ej. desde el CSV),
  se pasa a la revisión y se marca `counts_as_owned = 0` sin borrar nada.

#### Artes como categoría (Colección / Faltantes)

Las artes se ven en **Colección** y **Faltantes** con el filtro **Categoría**:

| Categoría | En Colección | En Faltantes |
| --- | --- | --- |
| Cartas y tokens (defecto) | impresiones poseídas | cartas/tokens que faltan |
| Solo cartas / Solo tokens / Solo emblemas | filtra por tipo | filtra por tipo |
| Artes | artes con `owned=1` (77) | artes con `owned=0` (53) |
| Artes doradas | solo `variant='gold_stamped'` | solo `variant='gold_stamped'` |

- Misma tarjeta compacta que las cartas: set, número, precio y una píldora
  **Normal** / **Dorada** en lugar de NF/F.
- Acciones: **Quitar** en Colección (`owned=0`, vuelve a Faltantes) y **Añadir a
  colección** en Faltantes (`owned=1`, sale de Faltantes). No hay «No me interesa»
  ni botón de añadir a artes. Al pulsar la tarjeta se abre el visor de arte con
  el botón contextual Añadir/Quitar que recarga la vista.
- Con categoría de artes se ocultan los filtros que no aplican (rareza, acabado,
  idioma, color, tipo, coste y repetidas) y no se pintan chips que prometan
  filtros inexistentes. Búsqueda por nombre, set y orden (nombre/set/precio)
  siguen funcionando.
- Contadores cortos: «77 artes» / «53 artes».

#### Imagen sin firma de las AFIN normales

Scryfall solo expone una imagen por art card AFIN (la firmada en dorado). Para
la variante **normal** se usa el `art_crop` apaisado **sin firma** de la carta
base en inglés, guardado en `artcard_catalog.image_art_crop` (y el `art` webp en
`image_art` para el visor grande):

- Se busca la carta base por **`illustration_id`**: los IDs de la art card
  (arriba y en `card_faces[]`) se buscan en `printings` en inglés no
  `art_series`; si hubiera varias, se prefiere `fin`, luego `fic`, luego el
  resto. Así se evitan los nombres repetidos (las artes 37-41 apuntan a
  `fin 356`, `fin 361`, `fin 363`, `fin 367` y `fic 194`).
- Si la carta base es DFC, se elige la cara cuyo `illustration_id` coincide
  (p. ej. la trasera de Braska's Final Aeon), no por nombre.
- Las artes de **Saga** (37-41) tienen un `art_crop` vertical que incluye un
  trozo de la línea de tipo; se marca `image_crop_bottom` y la UI recorta el 10%
  inferior con `clip-path` para que no se vea el texto de la carta.
- `gold_stamped` y `AFIC` conservan la URL de Scryfall (la dorada sigue firmada).
- La migración es idempotente (`db.init_db` → `artcards.resolve_catalog_images`)
  y el endpoint `/api/artcards/<id>/image?size=normal|large` usa la URL corregida
  (jpg art_crop o webp art; `Content-Type` correcto).
- La caché de imágenes de artes incluye un hash corto de la URL en el nombre del
  fichero, así que al cambiar la URL nunca se sirve la imagen firmada antigua; los
  ficheros `artcard_*` viejos sin hash se eliminan al pasar por el endpoint.
- En la UI las miniaturas y el visor usan `object-fit: contain` sobre fondo oscuro
  (las AFIN normales son apaisadas). El visor muestra la nota «Imagen sin firma:
  arte de la carta original (Scryfall solo tiene la versión firmada de la art
  card)» solo en las AFIN normales.
- La caché local `data/cache/images/artcard_*` antigua (firmada) debe limpiarse
  al desplegar; se regenera sola.

---

## 5. Faltantes

Se calculan contra el catálogo, **por variante**:

```sql
variantes del catálogo  (impresión no provisional, no art card,
                         set incluido o carta incluida a mano)
   menos  variantes con existencias >= objetivo (por defecto 1)
```

Consecuencias prácticas:

- La misma impresión en normal y foil son **dos faltantes distintos**.
- Una carta exclusiva en japonés aparece como faltante aunque tengas la inglesa.
- Las artes no entran en los faltantes de cartas: van por su categoría (`kind=art`
  / `kind=art_gold`).
- Dos impresiones del mismo nombre cuentan por separado.
- Cantidad 3 cubre un objetivo de 1, pero no uno de 4.
- Tokens y emblemas cuentan como cualquier otra variante.
- Las art cards **no** aparecen aquí: van a su lista de revisión.

La UI avisa cuando el catálogo está incompleto (sets incluidos sin sincronizar):
en ese estado los faltantes no son fiables.

---

## 6. Precios

- Fuente: **Scryfall**, que publica precios de **Cardmarket en EUR** con
  actualización **diaria** aproximada (`prices.eur`, `prices.eur_foil`,
  `prices.eur_etched`). **No son precios en tiempo real ni ofertas en vivo.**
- Sincronización por **lotes** con `POST /cards/collection`: **75 IDs por
  petición** (límite y rate limit documentados: 2/s). Nada de miles de
  peticiones individuales.
- Un lote que falla **no aborta** el resto: se anota el error y se sigue.
- Cada variante guarda su precio y la fecha (`price_synced_at`); si un idioma o
  acabado no tiene precio publicado → **N/D** (NULL en BD, nunca 0).
- **Actualización automática al arrancar**: solo si han pasado
  `prices_auto_update_hours` (24 por defecto) desde la última. Se puede
  desactivar con `"prices_auto_update": false`. No es un *async* silencioso:
  avisa por consola y queda en `sync_log`.
- Comparación entre idiomas por API (`/api/price-compare?scryfall_id=…`).
- `python -m app.cli sync-prices --offline` recalcula desde la caché local sin
  red.

### Histórico de valor

`value_history` guarda una foto del valor total de la colección **una vez al
día** (la primera vez que se abre la app o se sincronizan precios ese día). Es
decir: el histórico empieza el día que empiezas a usar la app y crece hacia
delante. Scryfall solo publica el precio del día, no una serie histórica.

La fecha de compra del CSV (`Added`) sirve para la **revalorización** de cada
carta (precio actual frente al precio del día en que la añadiste), no para la
gráfica: es un único punto por carta, no una serie.

Si algún día hace falta un histórico hacia atrás, la fuente gratuita es
**MTGJSON** (`AllPrices.json`, ~146 MB comprimido), que trae precios diarios de
Cardmarket en EUR por UUID de Scryfall. Se puede descargar una vez, filtrar solo
las cartas de Final Fantasy y rellenar `price_history`. No está implementado
porque el fichero es grande y el histórico propio ya cubre el uso normal.

---

## 7. Imágenes

- Se descargan **bajo demanda**, una a una, cuando la UI las pide
  (`/api/image/<scryfall_id>?size=small|normal|large|png`).
- La **rejilla** usa `normal` (488 px) para que no se vea pixelada al crecer; el
  **visor** usa `large`. `small` queda para usos auxiliares.
- La imagen de una tarjeta se pide con el `scryfall_id` de la **impresión en
  inglés** (si existe); si no, el del idioma disponible.
- Se cachean en `data/cache/images/` y no se vuelven a pedir.
- **Descarga completa**: el botón «Descargar todas las imágenes» (Avanzado →
  Imágenes offline) o `python -m app.cli download-images` dejan la caché llena
  (pequeña, normal y grande) para que la app funcione sin conexión. Son unos
  4.900 ficheros y ~340 MB.
- Se puede desactivar con `"allow_image_download": false` en
  `config/settings.json` (la UI muestra un marcador).
- **Doble cara**: la trasera se sirve con `&face=back` y se saca del `raw_json`
  ya guardado (sin peticiones extra ni migraciones). Se cachea con sufijo
  `_back`.

### Visor de detalle

Al pulsar una carta (Colección, Faltantes, Candidatas, Curación o
Inclusiones) se abre un `<dialog>` nativo con:

- arte ampliado (`large`, con fallback automático a `normal` y, si también
  falla, un aviso amable);
- nombre, set, número de coleccionista, rareza, idioma, acabado y tipo;
- cantidad en la colección, condiciones y valor estimado;
- tabla de variantes (acabado × idioma) con precio y unidades propias;
- enlace a Scryfall.

Detalles de implementación:

- `<dialog>` nativo: foco atrapado por el navegador y **Escape** gratis.
- Cierre con botón, clic en el fondo (se comprueba el rectángulo) y Escape.
- Al cerrar, el foco vuelve al elemento que abrió la ficha.
- Tarjetas con `role="button"`, `tabindex="0"` y `aria-label`; Enter y Espacio
  también abren.
- Los clics en botones, enlaces y campos internos **no** abren el modal.
- Responsive: en móvil ocupa pantalla completa y las columnas se apilan.

---

## 8. API local

| Método | Ruta | Para qué |
| --- | --- | --- |
| GET | `/api/health` | comprobación de vida |
| GET | `/api/summary` | resumen: colección (`units`, `variants`, `cards`, `printings`), valor, `by_set` (con `cards` y `value`), `missing` (`total`, `english`, `by_finish`), art cards y catálogo |
| GET | `/api/filters` | opciones de filtro: sets, idiomas, rarezas, colores, tipos y rango de coste |
| GET | `/api/collection` | galería paginada (una tarjeta por impresión). Filtros: `q`, `set`, `rarity`, `finish`, `language`, `color`, `type`, `cmc_min`, `cmc_max`, `repeated`, `kind` (`card`, `token`, `emblem`, `art`, `art_gold`) |
| GET | `/api/group/<group_key>` | ficha de una impresión: acabados, idiomas y variantes |
| GET | `/api/card/<scryfall_id>` | ficha de detalle: caras, variantes, precio y propiedad |
| GET | `/api/missing` | faltantes paginados (una tarjeta por impresión). Mismos filtros (`q`, `set`, `rarity`, `finish`, `language`, `color`, `type`, `cmc_min`, `cmc_max`, `kind`; `kind=art`/`art_gold` devuelve artes con `owned=0`) |
| GET | `/api/missing/export.csv` | exportación de faltantes |
| GET | `/api/price-compare?scryfall_id=` | precios por idioma y acabado |
| GET | `/api/artcards` | lista de artes (`?owned=0\|1`) |
| GET | `/api/artcards/<id>` | detalle de un arte |
| GET | `/api/artcards/<id>/image` | imagen del arte (`size=small\|normal\|large`): AFIN normal = `art_crop`/`art` sin firma de la carta base; gold y AFIC = Scryfall |
| GET | `/api/seticon/<code>` | icono SVG del set, cacheado en `data/cache/icons/<code>.svg` (`image/svg+xml`, caché larga) |
| POST | `/api/artcards/<id>/owned` | marcar/desmarcar arte en colección |
| POST | `/api/artcards/<id>` | cambiar estado, variante, notas, cantidad |
| GET | `/api/artcards/export.csv` | exportar la revisión |
| GET | `/api/artcards/candidates` | art cards del catálogo sin revisar |
| POST | `/api/artcards/from-catalog/<id>` | añadir una candidata a la revisión |
| GET/POST | `/api/inclusion` | consultar y cambiar la inclusión |
| POST | `/api/collection/add` | añadir variante a la colección |
| POST | `/api/collection/remove` | quitar copias de una variante |
| POST/DELETE | `/api/collection/item/<id>` | editar o borrar un ejemplar |
| GET | `/api/variant/<id>` | estado de una variante (owned, ignorada, items) |
| POST | `/api/missing/ignore` | no me interesa (ignorar en faltantes) |
| POST | `/api/missing/restore` | restaurar en faltantes (grupo + acabado) |
| POST | `/api/missing/restore-group` | restaurar **todos** los acabados ignorados de una impresión |
| GET | `/api/missing/ignored` | lista de ignoradas |
| GET | `/api/value-history?days=90` | histórico del valor (`days` = 7/30/90 o `all`) |
| GET | `/api/activity?limit=50` | historial de acciones (con `undoable` y `undone`) |
| POST | `/api/activity/<id>/undo` | deshace una acción del historial |
| POST | `/api/activity/<id>/redo` | rehace una acción deshecha |
| GET | `/api/export/collection.csv?format=…` | exporta la colección en el formato pedido (`repeated=1` para repetidas) |
| GET | `/api/share/collection.html?scope=…` | ficha HTML autocontenida (`collection`, `missing`, `repeated`) |
| POST | `/api/compare` | compara un CSV ajeno con tu colección (`save_list` opcional) |
| GET/POST | `/api/settings` | ajustes (`backup_extra_dir`, `new_sets_check`, `new_sets_check_hours`) |
| POST | `/api/backups/extra/test` | comprueba que la carpeta extra de copias se puede escribir |
| POST | `/api/sets/check` | busca en Scryfall sets de Final Fantasy nuevos |
| GET | `/api/alerts` | alertas de precio + resumen (total, activas, saltadas) |
| POST | `/api/alerts` | crear/actualizar alerta (`group_key`, `finish`, `max_price`) |
| DELETE | `/api/alerts/<id>` | quitar alerta |
| POST | `/api/alerts/<id>/ack` | marcar alerta como vista |
| GET/POST | `/api/lists` | listar o crear listas |
| POST/DELETE | `/api/lists/<id>` | renombrar o borrar lista |
| GET/POST | `/api/lists/<id>/items` | ver o añadir elementos |
| POST/DELETE | `/api/lists/items/<id>` | editar o quitar elemento |
| POST | `/api/lists/items/<id>/move` | mover a otra lista |
| GET | `/api/export/collection.csv` | exportar colección |
| GET | `/api/export/lists.csv` | exportar listas |
| GET | `/api/export/zip` | copia completa |
| POST | `/api/import/collection` | importar CSV de colección |
| POST | `/api/import/list` | importar CSV de lista |
| POST | `/api/import/zip` | importar copia completa |
| GET | `/api/coverage` | informe de cobertura en JSON |
| GET | `/api/coverage.md` | informe de cobertura en Markdown |
| POST | `/api/coverage/report` | escribe `docs/coverage.md` |
| GET | `/api/candidates` | candidatas a curar (`?status=pending`) |
| POST | `/api/candidates/<id>/promote` | incluir una candidata en el catálogo |
| POST | `/api/candidates/<id>/dismiss` | descartar una candidata |
| GET | `/api/backups` | copias de seguridad disponibles |
| GET | `/api/sync/status`, `/api/sync/log` | estado e historial |
| POST | `/api/sync/catalog`, `/api/sync/prices` | lanzar sincronización |
| POST | `/api/import` | reimportar el CSV |
| GET | `/api/image/<scryfall_id>` | imagen cacheada (`size=small\|normal\|large\|png`, `face=front\|back`) |
| POST | `/api/images/prefetch` | calienta en segundo plano las imágenes de la página visible (`scryfall_ids`, `size`) |

---

## 9. CLI

```powershell
python -m app.cli init
python -m app.cli import "ruta/al/export.csv"
python -m app.cli sync-catalog                       # sets incluidos + grupos + sets genéricos
python -m app.cli sync-catalog --sets tfin,tfic --no-groups --no-watched
python -m app.cli sync-prices
python -m app.cli sync-prices --offline              # recalcula desde la caché local
python -m app.cli export-artcards --status pending
python -m app.cli coverage                 # informe + docs/coverage.md
python -m app.cli coverage --json
python -m app.cli audit-bulk               # auditoría completa contra all_cards
python -m app.cli review-sets              # valida pf25/ppro/pspl/pw25 con la API
python -m app.cli backups --create --reason manual
python -m app.cli download-images           # caché completa (cartas, artes e iconos)
python -m app.cli demo-data                 # colección de ejemplo (datos de prueba)
python -m app.cli stats
python -m app.cli serve --port 8765 --open
```

---

## 10. Pruebas

```powershell
cd ff-mtg
python -m unittest discover -s tests -t .
```

660 pruebas, sin red y sin tocar los datos reales (cada test usa una BD temporal).
Cubren, entre otras cosas:

- clave de variante (normal/foil/etched, `jp`→`ja`),
- importación completa sin perder campos, idempotencia y `ManaBox ID` compartido
  entre normal y foil,
- faltantes: misma impresión normal y foil, carta exclusiva en japonés, varias
  impresiones del mismo nombre, cantidades > 1, tokens y emblemas,
- art cards: fuera de faltantes, revisión pendiente, `gold_stamped`, exportación,
- precios: por acabado, N/D, comparación entre idiomas, recálculo offline,
- catálogo: clasificación por `promo_types`, FCA no es art card, exclusiones,
- **cliente Scryfall**: los tres `include_*` en la URL, intervalo ≥ 500 ms en
  `/cards/search`, intervalo corto en `/cards/:id`, 429 con y sin `Retry-After`,
  paginación y `count()` (todo con reloj y `sleeper` simulados, sin red),
- **copias de seguridad**: copia válida, integridad, retención, copia con la BD
  en uso y respeto del interruptor,
- **cobertura**: totales, por set, por idioma, origen de inclusión y los cuatro
  motivos que la declaran no fiable,
- **candidatas**: pistas por `flavor_name`/nombre, filtrado de genéricos, que no
  se upsertean cartas ajenas, promoción y descarte,
- **auditoría all_cards**: detección de impresiones y acabados que faltan,
  regresión de Rograkh `pf25` 11 `ja` con `nonfoil`+`foil`, dry-run, estado y
  fuente de lo insertado,
- **revisión por API** de sets pequeños (`pf25`, `ppro`, `pspl`, `pw25`),
- **fiabilidad**: no es fiable sin auditoría o con diferencias pendientes,
- **visor de detalle**: ficha, caras, imagen trasera, cierre y accesibilidad,
- **art cards**: población masiva idempotente, preservación de decisiones y nota
  de pendiente de confirmación,
- **precios**: lotes de 75 con `/cards/collection`, error de lote sin abortar,
  `not_found`, intervalo de 1 s y auto-update que respeta las 24 h,
- **portable**: runtime ejecuta SQLite y `app.cli stats`, el generador excluye
  lo regenerable y el launcher prefiere `runtime\python.exe`,
- **edición y listas**: complemento normal/foil, ignoradas, CRUD de listas y
  movimientos que no alteran la propiedad,
- **transferencias**: doble importación sin duplicar cantidades ni art cards,
  reemplazo exacto, estados preservados y validación de acabado e idioma,
- **rediseño de tarjeta**: una entrada por impresión con NF/F iluminados según
  propiedad, faltantes agrupados, ignoradas agrupadas con restaurar total, filtro
  por acabado, imagen y `scryfall_id` en inglés con fallback, revalorización
  (subida, bajada y sin baseline) y stepper con *clamp* 1..cantidad,
- **rendimiento**: `_finish_data_bulk` equivalente a `_finish_data`, conteo
  ligero de faltantes igual a `missing_groups.total`, caché de cobertura que se
  invalida al cambiar los datos, índices usados en el plan, PRAGMAs, estáticos
  con ETag/304 y prefetch de imágenes con descarga simulada,
- **bloque 1**: histórico de valor (foto diaria, filtro por días, API), alertas
  de precio (crear, disparo tras sync simulado, ack, borrar, API), artes con
  precio (normal y dorada compartiendo precio), filtro de repetidas, filtros
  por color/tipo/coste en colección y faltantes, y comprobaciones estáticas de
  la UI (panel de filtros, chips, localStorage, gráfica SVG, esqueletos y
  responsive 360 px),
- **bloque 2**: historial con deshacer/rehacer (colección, listas, ignoradas,
  artes; la importación y el reset no se registran), ida y vuelta de cada
  perfil de exportación, importación de formatos de otras apps (condiciones,
  idiomas en inglés, foil vacío, `idProduct`), ficha para compartir y comparación
  con un amigo (sin tocar la colección), backup en carpeta extra (con fallo
  simulado que no rompe el backup local) y detección de sets nuevos con cliente
  simulado y sin red,
- **artes como categoría**: `kind=art` / `kind=art_gold` en Colección (owned=1)
  y Faltantes (owned=0), búsqueda/set/orden, añadir/quitar y API, pestaña «Artes»
  eliminada, filtros no aplicables ocultos y export/import/cargar en Avanzado,
- **imagen sin firma de AFIN normal**: match por nombre en inglés prefiriendo
  `fin`, caras de DFC (delantera/trasera), `gold_stamped`/`AFIC` intactos,
  idempotencia, cache-busting por hash de URL y `Content-Type` jpg/webp,
- **artes por illustration_id**: match correcto con nombres repetidos (37-41),
  flag `image_crop_bottom` para Sagas y recorte CSS; icono de set cacheado y
  endpoint `/api/seticon/<code>`; tarjeta con `#` y diseño 4-6 columnas,
- **open source**: LICENSE MIT, CONTRIBUTING, CODE_OF_CONDUCT, ATTRIBUTION,
  cabeceras SPDX y `.gitignore` ampliado,
- **auditoría de Avanzado**: precios limitados por set (bug corregido), sync de
  catálogo, curación, inclusiones, backups, settings, historial, ZIP y artes,
- **textos y rejilla**: helper `plural` y contadores cortos («1 carta», «655
  faltan», «1 apartada», «77 artes», «12 de 94»), control **Tarjetas por fila**
  en los cuatro menús de Opciones con persistencia global `ffmtg.gridCols`,
  rejilla móvil de 2 columnas por defecto y `cols-N` exacto también en móvil,
  listas sin `card-grid--wide` y defensas de 360 px (elipsis, precios y píldoras),
- **retoques de coherencia**: `cards` y `by_set.cards/value` en el resumen,
  `missing.by_finish` coherente con `missing_groups` (incluidos los grupos que
  faltan de los dos acabados), `Idioma de tu copia` / `Idioma de la carta`,
  banners largos sustituidos por una línea `.muted`, *Cargar todas* oculto sin
  candidatas, menú **Más** de pestañas en móvil (HTML/CSS/JS estático) y borrar
  alerta con deshacer (`activity_id` + restauración en `price_alerts`),
- API: endpoints, exportaciones CSV, validación y servidor HTTP real.

Los fixtures (`fixtures/`) son mínimos y sintéticos: no se descarga nada para
probar.

---

## 11. Portabilidad: qué hace falta de verdad

La app **no tiene dependencias de terceros**, pero sí necesita un intérprete de
Python 3.10 o superior. El proyecto ya incluye uno:

```
runtime\python.exe   Python 3.14.11 embeddable (Windows x64, oficial)
```

Se descargó de `python.org` (embeddable, ~13 MB) y se le añadió `..` al
`python314._pth` para que el proyecto esté en `sys.path`. Comprobado:

```powershell
.\runtime\python.exe -c "import sqlite3; print(sqlite3.sqlite_version)"
.\runtime\python.exe -m app.cli stats
```

`iniciar.bat` / `iniciar.ps1` **prefieren** `runtime\python.exe`; si no existe,
caen al Python del sistema.

### Crear el ZIP portable

```powershell
.\crear-portable.ps1
.\crear-portable.ps1 -SinCacheImagenes
```

Genera `dist\materia-vault-portable-AAAAMMDD-HHMMSS.zip` con:

| Incluye | Excluye |
| --- | --- |
| `app`, `web`, `config`, `fixtures`, `docs` | `data/cache/bulk` (209 MB, regenerable) |
| `runtime` (Python embebido) | `data/backups` |
| `iniciar.bat`, `iniciar.ps1`, `README.md`, `LICENSE` | `data/logs` |
| `ATTRIBUTION.md`, `CHANGELOG.md`, `VERSION` | `__pycache__`, `*.pyc` |
| `data/ffmtg.db` (copia consistente vía backup API) | `config/settings.json` en `-Limpio` |
| `config/settings.json` (solo copia personal) | |
| `data/cache/images` + `data/cache/icons` (offline) | |

El nombre lleva fecha y hora, así que **nunca se pisa** un ZIP anterior. Las
imágenes van dentro por defecto, así que el portable funciona sin internet; usa
`-SinCacheImagenes` si quieres un ZIP pequeño que las descargue al usarlo.

### Crear el .exe de escritorio

```powershell
.\crear-exe.ps1
.\crear-exe.ps1 -SinCacheImagenes
```

Genera `dist\MateriaVault.exe`: un **único ejecutable** con la app dentro que abre una
**ventana de Windows** (WebView2), sin consola ni navegador externo.

- La primera vez se instala en una carpeta `MateriaVault` junto al .exe (con barra de
  progreso) y arranca.
- Las siguientes veces abre la ventana directamente.
- Al cerrar la ventana se para el servidor.
- Necesita el runtime de WebView2 (viene con Edge en Windows 10/11).

También deja `dist\ff-mtg-payload.zip`: el mismo paquete que usará la versión
Android (se mete en `assets/` y se extrae al arrancar).

Todo el estado está en `data/` (BD SQLite + caché) y `config/`. Copiar esas dos
carpetas es una copia de seguridad completa.

---

## 12. Alcance y limitaciones (honestas)

- **Precios**: son los de Cardmarket vía Scryfall, con retraso de ~1 día. No hay
  tiempo real ni ofertas en vivo. Las impresiones no inglesas suelen venir sin
  precio → N/D.
- **Catálogo**: la selección de sets está sembrada y es auditable, pero la
  curaduría de `sld`, `pmei`, `sch`, `slp` y `slc` es **por carta**. Las que no
  llevan `promo_types` con prefijo `ff` solo se detectan por `flavor_name` o
  nombre, que es heurística: puede haber falsos negativos (un drop con arte FF y
  sin ninguna de esas marcas) y falsos positivos (una carta homónima ajena). Por
  eso las candidatas no se incluyen solas.
- **Velocidad**: el rate limit documentado de `/cards/search` (2/s) hace que una
  sincronización completa tarde **minutos**, no segundos. Es el precio de no
  abusar de la API.
- **Gold-stamped**: Scryfall no la expone como variante con ID propio; se modela
  en `artcard_catalog`/`artcard_review` a mano.
- **Imágenes**: solo bajo demanda; la primera visita a una galería grande puede
  tardar mientras se cachean. No se descarga el bulk de imágenes.
- **Un solo usuario y una sola máquina**: el servidor escucha en 127.0.0.1 y no
  tiene autenticación (no hace falta, no sale de tu equipo).
- **Edición**: la colección, las listas personalizadas y las variantes ignoradas
  se editan desde la UI; los borrados destructivos piden confirmación y las
  importaciones crean una copia de seguridad previa.
- **Bulk**: `all_cards` se guarda como caché opcional para auditar todos los
  idiomas. El ZIP portable lo excluye por tamaño y puede regenerarlo después.

---

## 13. Pendientes concretos

1. **Revisar las 130 art cards** de la lista (confirmar o descartar). Ya están
   cargadas y exportables; no cuentan como propiedad hasta que las confirmes.
2. **Precios por idioma**: hoy las impresiones no inglesas suelen dar N/D
   (9385 de 11503 variantes).
3. **Exportación compatible con ManaBox** de la colección y de los faltantes.
   Los CSV propios y el ZIP completo ya están implementados.
4. **Revisión periódica**: si Scryfall actualiza el bulk o Wizards publica más
   producto FF, repetir `audit-bulk` y `review-sets`.
5. **Curación viva**: una candidata nueva que aparezca en el futuro debe
   revisarse; el sistema la deja `pending` y la UI avisa.

---

## 14. Guía de uso rápida

La app tiene ocho pestañas. Las siete primeras son el día a día; **Avanzado**
guarda lo técnico (catálogo, curación, sincronización, import/export completo).
En móvil (≤760 px) **Alertas** y **Compartir** se agrupan en un desplegable
**Más ▾** dentro de la barra de pestañas para no apretar la navegación; en
escritorio siguen como pestañas normales.

### Resumen
Cuántas cartas tienes, cuánto valen, cuántas te faltan, cuántas listas y cuántas
art cards quedan por revisar. Si el catálogo no es fiable, sale un aviso. Los
contadores visibles son cortos y con singular/plural correcto mediante el helper
`plural(n, singular, plural)` del JS: «1 carta» / «1.195 cartas», «1 falta» /
«655 faltan», «1 apartada» / «2 apartadas», «1 arte» / «77 artes», «12 de 94»
en listas filtradas.

- La tarjeta **Cartas** muestra las unidades y, como pista, las **tarjetas**
  distintas (grupos/impresiones lógicas: set + número + `oracle_id`, no variantes
  de acabado/idioma). En `collection.summary` conviven `units`, `variants`,
  `cards` y `printings`.
- La tarjeta **Me faltan** muestra el total de grupos faltantes y la pista
  **«N nonfoil · M foil»** (`missing.by_finish`): grupos con cada acabado
  pendiente. Un grupo puede faltar de los dos acabados; se cuenta en ambos.
  `missing.english` se mantiene en la API por compatibilidad.
- La tabla **Por set** muestra Set, Nombre, Unidades, **Tarjetas** y **Valor**
  (`by_set[].cards` y `by_set[].value` = suma de `price_eur × quantity` de las
  copias poseídas, en €).

### Colección
Una **tarjeta por impresión** (set + número + oracle_id), no una por acabado. La
tarjeta es compacta: imagen, número formateado (`007`, `172`, `001F`…), dos
píldoras **NF** y **F** (iluminadas si tienes ese acabado, apagadas si no),
precio y, si hay datos, la revalorización. Solo aparecen las píldoras de los
acabados que existen de verdad en el catálogo de esa impresión. Debajo, `×N` y
**− Quitar** (quita una copia). Al pulsarla se abre la ficha con todas las
acciones.

### Faltantes
Una **tarjeta por impresión** que tenga al menos un acabado por debajo del
objetivo. Las píldoras **NF**/**F** marcan lo que tienes (iluminado) y lo que te
falta (apagado). Muestra rareza y **No me interesa**, que ignora todos los
acabados que te faltan de esa impresión. Sin idioma en la tarjeta: si tienes una
copia en **cualquier idioma**, ese acabado ya no falta.

### Listas
Listas libres (Vender, Repetidas, Imposibles…). Se crean con un nombre, se
abren, se renombran y se borran con confirmación. Cada elemento es una tarjeta
compacta; al pulsarla se abre la ficha con la sección de lista: **stepper** de
cantidad (entre 1 y las copias que hay en la lista), añadir a colección
manteniendo en la lista, mover a colección quitándola, mover a otra lista, quitar
de la lista y nota.

El detalle de la lista seleccionada tiene su propia barra con **Filtros ▾**
(búsqueda por nombre, set, rareza, acabado, idioma, color y tipo — se aplican en
cliente sobre los elementos ya cargados), chips activos, contador y
**Opciones ▾** con *Exportar lista*, *Importar en esta lista*, *Renombrar lista*
y *Borrar lista*.
Los filtros se recuerdan por pestaña y se reaplican al cambiar de lista. En la
cabecera de la sección quedan los chips de listas, *Nueva lista* e *Importar
lista* (sin duplicar acciones).

> Mover cartas entre listas **no cambia** lo que tienes ni los faltantes.
> Borrar una lista **no borra** cartas de tu colección.

### No me interesa
Lista aparte con las cartas que has apartado, con buscador y filtros. Una
tarjeta por impresión, con los acabados ignorados marcados y un único botón
**Restaurar** que devuelve **todos** los acabados ignorados de esa impresión a
Faltantes. No borra nada del catálogo.

### Alertas
Pestaña propia con las alertas de precio («avísame si baja de X €»). Cada
alerta es de una **impresión + acabado**; se crea desde la ficha de la carta,
en la sección **Alertas de precio**, escribiendo el precio objetivo por acabado.
Estados:

- **Esperando**: aún no se ha alcanzado el objetivo.
- **¡Saltada!**: el precio actual ya es ≤ el objetivo (se evalúa tras cada
  sincronización de precios y al crear la alerta). La pestaña lleva un badge con
  el número de saltadas.
- **Vista**: marcada como vista con **Marcar vista**; deja de vigilarse y sale
  del badge, pero se conserva en la lista.

Cada fila muestra miniatura, nombre, set, número, acabado, precio actual, precio
objetivo y botón **Quitar**.

### Artes
Ya no hay pestaña propia: las artes son una **categoría** dentro de Colección y
Faltantes (filtro **Categoría → Artes / Artes doradas**). Misma tarjeta compacta,
con píldora **Normal/Dorada**, botón **Quitar** o **Añadir a colección** y visor
propio al pulsar (con botón contextual y nota de imagen sin firma en las AFIN
normales). Exportar/Importar artes y *Cargar todas* están en **Avanzado →
Importar y exportar**; *Cargar todas* solo aparece si quedan candidatas y muestra
su número. Las imágenes se sirven bajo demanda desde `/api/artcards/<id>/image` y
se cachean localmente (hash de URL en el nombre), incluidas las doradas. Son una
colección aparte: no cuentan como cartas jugables ni afectan a sus faltantes.

Cada arte muestra su **precio** (Cardmarket EUR vía Scryfall) en la tarjeta y en
el visor. Las artes normales resuelven el precio por su Scryfall ID; las
**doradas**, que no tienen ID propio, lo comparten con la normal del mismo
set + número. Si no hay precio se muestra **N/D**.

### Barra de herramientas unificada
Colección, Faltantes, No me interesa y Listas comparten la misma barra
compacta (`.tab-bar`):

```
[Filtros ▾ (contador)] [chips de filtros activos]      [contador de cartas] [Opciones ▾ / Exportar]
```

- **Filtros ▾** y **Opciones ▾** son el mismo componente reutilizable `.menu`:
  botón con `aria-expanded`, panel que se abre/cierra, se cierra con **Escape**
  (devolviendo el foco al botón) y con un clic fuera; un botón o enlace dentro
  del panel también lo cierra. Los paneles no se salen de la pantalla en móvil.
- Los **filtros arrancan cerrados siempre** (escritorio y móvil); no se guarda
  el estado abierto/cerrado. Solo se recuerdan los filtros activos por pestaña
  en `localStorage` (`ffmtg.filters.<pestana>`).
- **Colección**: todo lo de la pestaña va en **Opciones ▾** (selector de formato
  de exportación + *Exportar colección*, *Importar colección* y *Resetear
  colección* en tono de peligro). El panel de confirmación del reset sigue
  apareciendo al pulsar *Resetear*.
- **Faltantes**: a la derecha, contador + *Opciones ▾* (formato de exportación,
  *Exportar CSV* y *Tarjetas por fila*).
- **No me interesa**: a la derecha, contador + *Opciones ▾* (*Exportar CSV* y
  *Tarjetas por fila*; sin banner).
- **Listas**: a la derecha, contador + *Opciones ▾* (*Exportar lista*, *Importar
  en esta lista*, *Renombrar lista*, *Borrar lista*). La rejilla de listas es la
  misma que Colección/Faltantes (sin variante ancha).
- Los cuatro menús **Opciones ▾** incluyen **Tarjetas por fila** (Auto, 2, 3, 4,
  5, 6). Es un ajuste global: se guarda en `localStorage` (`ffmtg.gridCols`) y
  cambia la rejilla al instante en todas las pestañas. En móvil el ajuste también
  manda tal cual; con **Auto** se ven 2 columnas.
- En móvil la barra es **una sola fila**: `[Filtros ▾]` a la izquierda y
  `[contador] [Opciones ▾]` a la derecha (con `margin-left: auto`); los chips de
  filtros activos, si existen, caen en una segunda fila completa debajo. A
  ≤420 px se reducen gaps y tamaño de los botones para que no se parta.

Los selects llevan etiquetas cortas (Set, Rareza, Acabado, Color, Tipo, Coste,
Orden) y el de idioma se llama **«Idioma de tu copia»** en Colección (filtra por
el idioma de las copias poseídas) y **«Idioma de la carta»** en Faltantes y No me
interesa (idioma en que existe la impresión), con `title`/`aria-label` que lo
explican. Los filtros activos se ven como **chips con ×**; **Limpiar** quita
todos.

Filtros disponibles:

- **Color** (identidad de color): blanco, azul, negro, rojo, verde,
  **multicolor** e **incoloro**.
- **Tipo**: criatura, instantáneo, conjuro, encantamiento, artefacto, tierra,
  planeswalker y batalla (busca en `type_line`).
- **Coste**: mínimo y máximo de valor de maná (`cmc`).
- **Repetidas** (solo Colección): grupos con más de una copia.
- Los de siempre: buscador, set, rareza, acabado, idioma, tipo de carta y orden.

### Interfaz y móvil
- Controles (input, select, botón) con **altura uniforme de 36 px** y escala de
  espaciado coherente (`--sp-1`…`--sp-5`).
- **Esqueletos** con brillo (*shimmer*) mientras carga una pestaña si la
  petición tarda, y **fade-in** de las imágenes al aparecer.
- **Estados vacíos** con icono y acción sugerida (p. ej. «Limpiar filtros»).
- Foco visible en teclado y texto secundario con más contraste.
- **Móvil (360–430 px)**: cabecera que envuelve sin romper, pestañas con scroll
  horizontal pegadas arriba, barra en dos filas con menús contenidos en la
  pantalla, filtros a ancho completo, rejilla de **2 columnas por defecto en
  todas las pestañas** (incluidas Listas y Artes), modales a pantalla completa y
  gráfica adaptable. Si eliges 2–6 en **Tarjetas por fila**, se aplica ese valor
  exacto también en móvil; a 360 px los textos se recortan con elipsis y precios
  y píldoras no desbordan.

### Usar desde el móvil (PWA y red local)

La app se puede abrir desde el móvil en la misma Wi‑Fi y añadir a la pantalla de
inicio como **PWA** (atajo web mientras no exista una app Capacitor).

**1. Activar el acceso desde la red local.** Por defecto el servidor escucha solo
en `127.0.0.1` (este equipo). Ve a **Avanzado → Móvil, PWA y acceso desde la red
local**, marca *Permitir acceso desde la red local (LAN)*, pulsa **Guardar** y
luego **Reiniciar servidor** (o reinícialo tú: el socket no se puede reabrir en
caliente). El ajuste es `allow_lan` en `config/settings.json` (por defecto
`false`); con él activo el servidor escucha en `0.0.0.0:8765` y la URL LAN
(`http://<IP-del-PC>:8765/`) aparece en ese mismo panel.

> **Seguridad:** la app **no tiene autenticación**. Activa `allow_lan` solo en
> una red Wi‑Fi de confianza; cualquiera en esa red podría ver y modificar tu
> colección.

**2. Abrirla en el móvil.** Con el móvil en la misma Wi‑Fi, abre
`http://<IP-del-PC>:8765/` en el navegador.

**3. Añadirla a la pantalla de inicio.**
- **Android (Chrome)**: si el navegador lo permite aparece el botón **Instalar
  app** (en la cabecera y en Avanzado). Si no, menú ⋮ → *Añadir a pantalla de
  inicio*.
- **iPhone / iPad (Safari)**: botón *Compartir* → *«Añadir a pantalla de inicio»*
  (en Avanzado hay un recordatorio visible solo en iOS).
- Se abre en modo `standalone` con la barra de estado oscura, sin barra de
  direcciones.

**Limitación HTTPS / service worker.** Los service workers (y el prompt de
instalación completa con precache) solo funcionan en *contextos seguros*:
`https://` o `http://localhost`. En LAN por `http://192.168.x.x` el navegador no
registra el service worker (la app lo intenta y lo ignora en silencio); todo
funciona igual, solo que sin caché offline. Para offline real hará falta HTTPS o
empaquetar con Capacitor más adelante.

**Piezas PWA:**
- `web/manifest.webmanifest`: nombre, `short_name`, `display: standalone`,
  `orientation: portrait-primary`, colores `#08080a` e iconos 192/512 (y 512
  `maskable`).
- `web/icons/`: PNG generados con `tools/make_icons.py` (solo stdlib de Python:
  `zlib` + `struct`, sin Pillow): `icon-192.png`, `icon-512.png`,
  `icon-512-maskable.png` y `apple-touch-icon.png`.
- `web/sw.js`: precachea el shell (`/`, CSS, JS, manifest e iconos); navegación
  **network-first** con fallback a caché, estáticos **cache-first** con
  revalidación en segundo plano y **`/api/*` siempre a la red** (nunca se
  cachea). Versión de caché `ffmtg-shell-vN` y limpieza de las antiguas al
  activar.
- El servidor sirve `/manifest.webmanifest` como `application/manifest+json`,
  `/sw.js` como `application/javascript` (con `Service-Worker-Allowed: /` y
  `no-cache`) y `/icons/*.png` como `image/png` con caché de un día.
- **Ajustes móviles**: `viewport-fit=cover` y *safe areas* (`env(safe-area-inset-*)`)
  en cabecera, pie y contenido; inputs a 16 px en móvil para evitar el zoom de
  iOS; objetivos táctiles de al menos 40 px; scroll horizontal de pestañas
  suave; menús desplegables contenidos en pantalla.
- **Pestañas en móvil**: a ≤760 px *Alertas* y *Compartir* se ocultan de la barra
  y aparecen dentro del menú **Más ▾** (mismo componente `.menu`, `aria-expanded`
  y `aria-controls`, se cierra con Escape y clic fuera, panel `position: fixed`
  para que no lo recorte el scroll horizontal). Al abrir una pestaña del menú se
  marca **Más** como activo y el badge de alertas se muestra también en **Más** y
  en la entrada *Alertas* del menú. En escritorio no cambia nada.

### Deshacer (historial)
Cada acción manual reversible queda en el historial: añadir/quitar/editar/borrar
ejemplares de colección, ignorar/restaurar un grupo, crear/renombrar/borrar
listas, añadir/quitar/mover/editar elementos de lista (incluida la nota y mover a
colección), marcar/desmarcar artes en colección y **borrar alertas de precio**
(`price_alerts` es restaurable; al deshacer vuelve la alerta con su objetivo).
Renombrar lista se hace desde **Listas → Opciones ▾ → Renombrar lista**. Tras
cada operación el aviso (toast) trae un botón **Deshacer**, y en **Avanzado →
Historial de acciones** están las últimas 50 con **Deshacer** y **Rehacer**.

No se registran por diseño: importaciones, reset de colección (van con copia de
seguridad previa), marcar una alerta como vista (`ack`; es un cambio de estado
informativo) y las acciones automáticas de sincronización/precios.

### Exportar para otras apps
En Colección y en Acciones rápidas hay un selector de **formato**:

| Formato | Notas |
| --- | --- |
| Propio (ff-mtg) | `scryfall_id,finish,language,quantity,condition,purchase_price,currency,notes` |
| ManaBox | `Name,Set code,Set name,Collector number,Foil,Rarity,Quantity,ManaBox ID,Scryfall ID,…` (`Foil` = `normal`/`foil`) |
| Moxfield | `Count,Tradelist Count,Name,Edition,Condition,Language,Foil,Tags,Last Modified,Collector Number,Alter,Proxy,Purchase Price` |
| Archidekt | `Quantity,Name,Finish,Condition,Date Added,Language,Purchase Price,Tags,Edition Name,Edition Code,Multiverse Id,Scryfall ID,Collector Number` |
| Deckbox | `Count,Tradelist Count,Name,Edition,Edition Code,Card Number,Condition,Language,Foil,Signed,Artist Proof,Altered Art,Misprint,Promo,Textless,Printing Id,Printing Note,Tags,My Price,Cost,Rarity,Price,TcgPlayer ID,Scryfall ID` |
| Cardmarket API | `idProduct;amount;price;idLanguage;condition;isFoil;isSigned;isAltered;isPlayset;isReverseHolo;isFirstEd;comments` (punto y coma) |
| Cardmarket listado | `Name,Set,Language,Condition,Quantity,Price,Comment,IsFoil,IsSigned` |

- Si el filtro **Repetidas** está activo, la exportación de colección incluye
  solo cartas de grupos con más de una copia (`repeated=1`).
- Faltantes tiene su propio selector de formato (`/api/missing/export.csv?format=`).
- En Cardmarket API el `idProduct` sale del `cardmarket_id` de Scryfall; si
  falta se exporta `0` y la respuesta avisa en la cabecera `X-Export-Warnings`.
- El importador acepta todos estos formatos: alias `Edition Code`, `Card Number`,
  `Finish`, `Count`/`Quantity`, `IsFoil` Y/N; `Foil` vacío = nonfoil; condiciones
  `NM/LP/MP/HP/D/Mint/EX/GD/…` y nombres en inglés; idiomas en inglés (`English`,
  `Japanese`…); `idProduct` resuelto por `cardmarket_id`.
- **Límite conocido**: el listado de Cardmarket no trae número de coleccionista;
  si un set tiene varias impresiones con el mismo nombre, la fila es ambigua y
  se omite con error (el resto se importa). ManaBox, Moxfield, Archidekt,
  Deckbox, Cardmarket API y el formato propio hacen ida y vuelta exacta.

### Compartir y comparar
Pestaña **Compartir**:
- **Exportar ficha para compartir**: genera un HTML autocontenido (CSS inline,
  sin JavaScript ni recursos externos) con el resumen y la lista de cartas de
  tu colección, los faltantes o las repetidas. Se descarga y se abre en
  cualquier móvil sin conexión.
- **Comparar con un amigo**: sube su CSV (cualquiera de los formatos aceptados).
  Se resuelve contra el catálogo sin tocar tu colección y se muestran las cartas
  que él tiene y tú no, las que tú tienes y él no y cuántas coinciden (por
  impresión + acabado). Opcionalmente guarda lo que él tiene y tú no como lista
  personalizada; su CSV no se guarda.

### Copia extra de backups
En **Avanzado → Copias de seguridad** se puede indicar una carpeta extra (por
ejemplo de OneDrive). Tras cada copia local (también las automáticas previas a
escribir) se copia el `.db` con el mismo nombre; si esa carpeta falla, el backup
local sigue haciéndose y se avisa. Botones **Guardar** y **Probar**; ajuste
`backup_extra_dir` en `config/settings.json` (vacío = desactivado).

### Aviso de cartas nuevas
Al arrancar (como mucho una vez cada `new_sets_check_hours`, 24 h por defecto;
se puede desactivar con `new_sets_check: false`) se consulta `/sets` de Scryfall
y se detectan sets de Final Fantasy que no estén en la base de datos: nombre con
«Final Fantasy» o `parent_set_code` `fin`/`fic`/`fca`. Si hay alguno, sale un
banner en **Resumen** con el número y un botón para sincronizarlos. También hay
un botón manual en **Avanzado → Precios → Sets nuevos**. Sin red no se muestra
nada ni se interrumpe nada.

### Resumen: histórico de valor
Gráfica SVG propia (sin librerías externas) con la evolución del valor de la
colección y selector **7d / 30d / 90d / todo**. Se guarda una foto diaria
(`value_history`) al terminar una sincronización de precios y cada vez que
cambia la colección (añadir, quitar, resetear, importar). Si solo hay un día,
la UI lo dice: **el histórico empieza hoy** (Scryfall no da precios
retroactivos).

### Ficha de carta
Arte ampliado (con las dos caras si las tiene), datos, precio y tabla de
variantes. Desde ahí puedes elegir **acabado**, **idioma** (solo los que existen
de verdad para ese acabado) y **cantidad**, y:

- Añadir a colección / Quitar de colección
- No me interesa / Restaurar en faltantes
- Añadir a lista
- Si vienes de una lista: stepper, añadir manteniendo en lista, mover a
  colección, mover a otra lista, quitar de la lista y nota

Se cierra con el botón, con un clic fuera o con **Escape**.

### Revalorización
Cada ejemplar guarda `price_at_add`: el precio de la variante en el momento de
añadirla (si no se conoce, se usa `purchase_price` como respaldo). Por tarjeta:

```
baseline = SUM(price_at_add × cantidad)   (respaldo: purchase_price)
actual   = SUM(price_eur   × cantidad)
delta_abs = actual − baseline
delta_pct = delta_abs / baseline × 100
```

Solo se muestra si `baseline > 0`. Verde con ▲ si sube, rojo con ▼ si baja, y la
etiqueta «desde que la añadiste». Si no hay baseline no se inventa un 0 %.

### Reglas que no cambian
- Colección, faltantes y no me interesa muestran **una tarjeta por impresión**
  (`set + número + oracle_id`). Las traducciones del mismo print van juntas;
  impresiones distintas del mismo nombre, no.
- Los acabados se guardan por **impresión + acabado** (`ignored_groups`), pero la
  UI los presenta juntos en una sola tarjeta.
- En FF solo existen `nonfoil` y `foil`: `etched` sigue soportado en backend y
  base de datos, pero no se ofrece en la interfaz.
- La imagen y el `scryfall_id` de la ficha prefieren **siempre la impresión en
  inglés**; si no existe, se usa el idioma disponible.
- Las art cards son una colección aparte.

---

## 15. Formatos de importación y exportación

Todos los CSV van en **UTF-8 con BOM** (para que Excel no rompa tildes) y se
validan fila a fila: una fila mala se anota y se salta, sin corromper la base de
datos. Antes de importar se crea una **copia de seguridad** automática.

### `coleccion.csv`

```csv
scryfall_id,finish,language,quantity,condition,purchase_price,currency,notes
11111111-1111-4111-8111-111111111111,nonfoil,en,1,near_mint,7.27,EUR,
```

- `finish`: `nonfoil`, `foil` o `etched`.
- `language`: código ISO (`en`, `ja`, `es`…).
- `quantity`: entero mayor que 0.
- `condition`: texto libre (`near_mint`, `excellent`, `played`…).

### `lista.csv` (una lista) y `lista_elementos.csv` (todas)

```csv
list_name,scryfall_id,finish,language,quantity,notes
Vender,11111111-1111-4111-8111-111111111111,foil,en,2,repetida
```

### `listas.csv`

```csv
name,description
Vender,Cartas para vender
```

### `ignoradas.csv`

```csv
scryfall_id,finish,language,reason
11111111-1111-4111-8111-111111111111,foil,en,no me interesa
```

### Copia completa (`ZIP`)

`GET /api/export/zip` (o **Copia completa** en Resumen) genera un ZIP con:

| Fichero | Contenido |
| --- | --- |
| `coleccion.csv` | toda la colección |
| `listas.csv` | nombres y descripciones de listas |
| `lista_elementos.csv` | elementos de todas las listas |
| `ignoradas.csv` | variantes ignoradas en faltantes |
| `artcards.csv` | lista de revisión de art cards |
| `metadatos.json` | versión, fecha y recuentos |

### Importar y exportar (contextual)

Cada pestaña tiene sus propias acciones. No hay un importador genérico que
pueda confundir destinos.

| Pestaña | Exportar | Importar |
| --- | --- | --- |
| **Colección** | `coleccion.csv` | solo colección |
| **Listas** | la lista abierta | lista nueva o lista existente |
| **Faltantes** | `faltantes.csv` | — (no aplica) |
| **No me interesa** | `ignoradas.csv` | — (no aplica) |
| **Artes** | `artcards.csv` | solo artes |
| **Avanzado** | copia completa ZIP | restaurar copia ZIP |

- **Colección**: `scryfall_id + finish + language`. Importar solo toca
  `collection_items`.
- **Listas**: `override_list` fuerza que todas las filas vayan a la lista
  elegida. **Importar en una lista NO modifica tu colección.**
- **Artes**: `POST /api/import/artcards`. Merge idempotente por
  `set + número + variante + idioma`; replace restaura solo `artcard_review`.
  Preserva `owned`, variante, cantidad y notas; `status=confirmed` antiguo se
  mapea a `owned=1`.
- **ZIP**: copia completa (colección, listas, ignoradas y artes). No usa el
  selector de lista.
- Todos los importadores piden **fichero + modo**, deshabilitan el botón
  mientras procesan y piden confirmación adicional para **Reemplazar**.
- El resultado muestra destino, importados, duplicados, omitidos, errores y
  backup.

### Formatos aceptados

El importador detecta **BOM**, delimitador **coma, punto y coma o tabulador** y
normaliza cabeceras (mayúsculas, espacios, guiones). Acepta el CSV propio y
exports habituales de gestores de colecciones:

| Concepto | Alias aceptados |
| --- | --- |
| Nombre | `Name`, `Card Name`, `Card`, `Nombre` |
| Set | `Set`, `Set Code`, `Edition` |
| Número | `Collector Number`, `Collector #`, `Collector's Number`, `Card Number`, `Number`, `Num` |
| Acabado | `Foil`, `Finish`, `Printing`, `Is Foil` |

**Acabados aceptados** (se normalizan antes de validar):

| Valor en el CSV | Se guarda como |
| --- | --- |
| `normal`, `nonfoil`, `non foil`, `non-foil`, `regular`, `NF`, `false`, `0`, `no` | `nonfoil` |
| `foil`, `true`, `1`, `yes`, `si`, `sí` | `foil` |
| `etched`, `etched foil`, `foil etched` | `etched` |

Cualquier otro valor da error de fila `acabado no válido` (con el valor
original), sin importar esa fila.
| Idioma | `Language`, `Lang`, `Idioma` |
| Cantidad | `Quantity`, `Qty`, `Count`, `Amount`, `Cantidad` |
| Condición | `Condition`, `Cond`, `Estado` |
| Precio | `Price`, `Purchase Price`, `Value`, `Precio` |
| Moneda | `Currency`, `Moneda` |
| Notas | `Notes`, `Note`, `Tags`, `Comments`, `Notas` |
| Scryfall | `Scryfall ID`, `Scryfall`, `ID` (solo si es un UUID) |
| Lista | `List Name` |

Probado con exports tipo **ManaBox**, **Moxfield**, **Archidekt**, **Deckbox** y
**Cardmarket/TCGplayer** (coma o punto y coma, precio con coma decimal).

**Límites honestos**: no se garantiza cualquier CSV del mundo. Si el gestor usa
columnas con nombres muy distintos, exporta desde la app o usa el CSV de
colección. Si falta `Scryfall ID`, se resuelve por **set + número + idioma** y,
si hay varias impresiones, por **nombre**; si sigue ambiguo, la fila se omite
con un error que pide el ID.

### Filtro Final Fantasy

Solo se importan cartas que pertenezcan al **catálogo FF** (mismo alcance que
colección y faltantes: sets incluidos, reglas curadas, `promo_types` ff o
inclusión manual). Las cartas de otras franquicias o ediciones ajenas se
**omiten** con la categoría `rejected_not_ff` ("no FF"), no como error de
formato y sin añadirse a ninguna lista.

- Lista mixta: se importan solo las FF y se informa de cuántas se rechazaron.
- Lista solo no FF: `No se importó nada: no hay cartas Final Fantasy admitidas`.
- Carta que podría ser FF pero no consta en el catálogo actual:
  `no consta en el catálogo FF actual; sincroniza/revisa catálogo`, sin añadirla.

### Resetear colección

En la pestaña **Colección** hay un botón rojo **Resetear colección**. No borra
con un clic: abre una confirmación donde hay que escribir **RESET**.

- Vacía **solo `collection_items`** (items, unidades y valor a 0).
- **Conserva** listas y sus elementos, artes y su `owned`, ignoradas, catálogo,
  precios y ajustes.
- Las variantes vuelven a faltantes según las reglas actuales, **salvo las
  ignoradas**, que siguen ocultas.
- Antes de borrar se crea un **backup** con la API de SQLite en `data/backups/`.
  El resultado muestra ejemplares eliminados y la ruta del backup.
- Endpoint: `POST /api/collection/reset` con `{"confirm": "RESET"}`. Cualquier
  otra frase devuelve 400 sin tocar nada.

**Recuperación**: si te arrepientes, restaura el `.db` del backup (o su
`collection_items`) sobre `data/ffmtg.db` con la app parada.

### Modos de importación

- **Combinar** (`merge`): añade **solo los registros que no existan**. La clave
  natural es:
  - colección: `variant_id + condition` (con `counts_as_owned = 1`);
  - elementos de lista: `list_id + variant_id`;
  - art cards: `set_code + collector_number + variant + language`.

  Si el registro ya existe, **se conserva tal cual y se cuenta como duplicado**.
  No se suman cantidades: reimportar el mismo fichero no cambia nada.
- **Reemplazar** (`replace`): sustituye la colección (o las listas, o las
  art cards) por el contenido del fichero y **restaura las cantidades exactas**
  exportadas. Se hace en una transacción y con copia previa.

> El ZIP completo no es atómico entre ficheros: cada bloque (colección, listas,
> ignoradas, art cards) se importa en su propia transacción. Si un bloque falla,
> los anteriores ya están aplicados. La copia de seguridad previa permite
> volver atrás.

### Errores habituales

| Mensaje | Qué significa |
| --- | --- |
| `scryfall_id desconocido` | el ID no está en el catálogo; sincroniza primero |
| `acabado no válido` | usa `nonfoil`, `foil` o `etched` |
| `El acabado 'etched' no está disponible` | esa impresión no se imprimió en ese acabado |
| `El idioma 'ja' no corresponde a esa impresión` | el Scryfall ID ya fija el idioma |
| `cantidad no válida` | debe ser un entero mayor que 0 |
| `El ZIP no contiene coleccion.csv` | no es una copia de esta app |

La importación de ManaBox (CSV original) sigue funcionando desde **Avanzado →
Sincronización → Reimportar CSV**.

---

## 16. Rendimiento

Medido sobre copia de la BD real (6019 impresiones, 11503 variantes, 1776
ejemplares, 1195 tarjetas en colección), petición HTTP local en caliente:

| Endpoint | Antes | Después |
| --- | ---: | ---: |
| `/api/summary` | ~450 ms | ~31 ms |
| `/api/collection?per_page=60` | ~1170 ms | ~15 ms |
| `/api/missing?per_page=60` | ~1240 ms | ~38 ms |
| `/api/filters` | ~33 ms | ~17 ms |

### Qué se hizo

- **N+1 fuera**: `groups._finish_data_bulk(conn, keys)` resuelve los acabados
  (owned / price / ignored) de toda la página en **una** consulta
  (`WHERE (group_key) IN (?, ?, ...)`). Mismo payload que `_finish_data` por
  grupo (hay pruebas de equivalencia).
- **Faltantes sin doble CTE**: la base agrupada se materializa una vez en una
  tabla temporal de la conexión (`_missing_base`) y de ahí salen el total y la
  página, en lugar de ejecutar dos veces la misma consulta.
- **Conteo ligero**: `count_missing_groups` ya no construye el payload por fila;
  `count_missing_groups_by_language` devuelve total + inglés en una sola pasada.
- **Caché de cobertura**: `coverage.build_coverage` guarda el informe en memoria
  por BD y lo valida con una **huella** barata (`data_fingerprint`: solo índices
  y tablas pequeñas) que cambia al importar, resetear, ignorar, sincronizar o
  tocar `meta`. Si la huella no coincide, recalcula. Devuelve siempre una copia.
- **Estadísticas de imágenes**: `images.cache_stats` usa TTL de 10 s con recuento
  por `os.scandir` (antes recorría 1000+ ficheros en cada `/api/summary`).
- **Índices nuevos** (idempotentes, en `schema.sql`):
  - `idx_printings_group_key` sobre la expresión `set_code || '|' ||
    collector_number || '|' || COALESCE(oracle_id, '')`: convierte los
    `GROUP_KEY_SQL = ?` / `IN (...)` en búsquedas por índice.
  - `idx_printings_flags` cubriente `(is_stub, is_art_series, is_token,
    is_emblem, inclusion_source)`: conteos de catálogo sin leer la tabla ancha.
- **PRAGMAs por conexión**: `temp_store=MEMORY`, `cache_size=-16000`,
  `mmap_size=256 MB`; `journal_mode=WAL` solo se escribe si la base aún no está
  en WAL.
- **Estáticos**: `Cache-Control: no-cache` + `ETag` + `Last-Modified`; el
  navegador revalida y recibe **304** sin cuerpo si no cambió (antes era
  `no-store` y re-descargaba HTML/JS/CSS en cada refresco).
- **Imágenes**: `loading="lazy" decoding="async"` en las rejillas y endpoint
  opcional `POST /api/images/prefetch` (`{"scryfall_ids": [...], "size":
  "normal"}`) que calienta en segundo plano (pool de 5 hilos, tope de 120 IDs,
  solo la página visible, nunca el catálogo). Respeta `allow_image_download` y
  no bloquea la respuesta. La UI lo llama en Colección, Faltantes y No me
  interesa como "fire and forget".

---

## 17. Open source

### License

MIT. Copyright (c) 2026 Materia Vault contributors. El texto completo está en
[`LICENSE`](../LICENSE). Cada fichero `.py` lleva `# SPDX-License-Identifier: MIT`
al principio.

### Contributing

Lee [`CONTRIBUTING.md`](../CONTRIBUTING.md). En resumen: Python 3.10+, sin
dependencias externas, tests con `python -m unittest discover -s tests -t .`,
cambios pequeños, responsive móvil cuidado y nada de datos personales en el
repositorio. El código de conducta está en
[`CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md).

### Data sources & attribution

Datos de cartas, sets, imágenes e iconos: **Scryfall** (API pública y sus
[términos de uso](https://scryfall.com/docs/api)). Precios: estimaciones de
**Cardmarket** en EUR obtenidas vía Scryfall, no en tiempo real. **Magic: The
Gathering** es propiedad de Wizards of the Coast y este proyecto se acoge a su
[Fan Content Policy](https://company.wizards.com/en/legal/fancontentpolicy).
Sin afiliación ni respaldo. Detalle en [`ATTRIBUTION.md`](../ATTRIBUTION.md).

### Requirements

- Python 3.10 o superior (probado con 3.13/3.14).
- Windows para los lanzadores `.bat`/`.ps1`; el resto es portable.
- Sin dependencias de terceros: solo biblioteca estándar.
- Opcional: `runtime/python.exe` embebido para el ZIP portable.

### Run

```powershell
python -m app.cli init
python -m app.cli serve --open
```

La app escucha en `http://127.0.0.1:8765`. Los datos viven en `data/` y no se
versionan.

### Tests

```powershell
python -m unittest discover -s tests -t .
```

Suite sin red y con bases de datos temporales; no toca `data/ffmtg.db`.

### Architecture

- `app/server.py`: HTTP local y API JSON; `Api.handle` se prueba sin sockets.
- `app/db.py` + `app/schema.sql`: SQLite, migraciones idempotentes y PRAGMAs.
- `app/catalog.py`, `app/prices.py`, `app/coverage.py`: catálogo Scryfall,
  precios Cardmarket y fiabilidad.
- `app/collection.py`, `app/groups.py`, `app/collection_ops.py`: resumen,
  galería, faltantes y operaciones por variante.
- `app/lists.py`, `app/activity.py`: listas personalizadas e historial
  deshacer/rehacer.
- `app/artcards.py`: artes, imágenes sin firma y caché.
- `app/importer.py`, `app/exports.py`, `app/transfer.py`: importación,
  exportación y ZIP.
- `web/`: interfaz vanilla (HTML/CSS/JS) sin build; `web/sw.js` para PWA.

### Nota fan content

Este es un proyecto **fan content no oficial**, hecho por y para la comunidad.
No está afiliado, patrocinado ni respaldado por Wizards of the Coast, Hasbro,
Scryfall ni Cardmarket. Magic: The Gathering y sus marcas pertenecen a sus
respectivos titulares.
