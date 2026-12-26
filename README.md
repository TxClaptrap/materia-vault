# Materia Vault

Gestor **local y portable** de tu colección de **Magic: The Gathering — Final
Fantasy**. Sin cuentas, sin nube y sin dependencias: Python estándar, SQLite y
una interfaz web que corre en tu propio PC (o en tu móvil, por la red local).

- Colección, faltantes y artes agrupados por **impresión + acabado**, no por
  nombre suelto.
- Catálogo completo de los sets de Final Fantasy en **todos los idiomas**.
- Precios de **Cardmarket en EUR** (vía Scryfall) e histórico de valor.
- Listas propias, alertas de precio, deshacer/rehacer y copias de seguridad.
- Exportación a ManaBox, Moxfield, Archidekt, Deckbox y Cardmarket.
- Funciona **sin conexión** una vez descargadas las imágenes.

> Proyecto **fan content no oficial**. No está afiliado a Wizards of the Coast,
> Hasbro, Scryfall ni Cardmarket. Ver [`ATTRIBUTION.md`](ATTRIBUTION.md).

## Capturas

| Resumen | Colección |
| --- | --- |
| ![Resumen](docs/screenshots/resumen.png) | ![Colección](docs/screenshots/coleccion.png) |

| Faltantes | Ficha de carta |
| --- | --- |
| ![Faltantes](docs/screenshots/faltantes.png) | ![Ficha](docs/screenshots/ficha.png) |

## Qué hace

**Colección.** Importa el CSV de ManaBox (o de Moxfield, Archidekt, Deckbox y
Cardmarket) y la app agrupa por impresión: una tarjeta por *printing*, con
pastillas **NF** y **F** para ver qué acabados tienes. Cantidades, estado,
precio de compra, notas y revalorización desde el día en que la añadiste.

**Faltantes.** Todo lo que te falta del catálogo, con filtros por set, rareza,
color, tipo, coste, idioma y acabado. Incluye el filtro **«Sin ninguna copia»**
(no tienes esa carta en ningún acabado ni idioma) y la opción de descartar lo
que no te interesa sin borrar nada del catálogo.

**Artes.** Las art cards de `AFIN` y `AFIC` van aparte: revisión propia, imagen
sin firma para las normales y dorada para las firmadas.

**Listas.** Listas de la compra o mazos en construcción, con importación y
exportación CSV, y paso de una lista a la colección en un clic.

**Alertas.** Aviso cuando una carta baja de un precio objetivo; se comprueban
cada vez que se actualizan precios.

**Resumen.** Valor total, reparto por set, rareza y color, gráfica del valor de
la colección en el tiempo y estado de la sincronización.

## Arranque rápido

Requisitos: **Python 3.10+** (probado con 3.13/3.14). Nada más: cero
dependencias externas.

```powershell
python -m app.cli init
python -m app.cli sync-catalog      # catálogo de Scryfall (tarda unos minutos)
python -m app.cli serve --open      # http://127.0.0.1:8765
```

¿Sin colección todavía? Carga una de ejemplo:

```powershell
python -m app.cli demo-data
```

o usa el botón **Avanzado → Datos de prueba** dentro de la app.

### Imágenes

Las imágenes se descargan **bajo demanda** y se guardan en
`data/cache/images/`. Para dejarlas todas descargadas y poder usar la app sin
conexión:

```powershell
python -m app.cli download-images
```

o **Avanzado → Imágenes offline → Descargar todas las imágenes** (unas 4.900
imágenes, ~340 MB).

### Versión portable y .exe

```powershell
powershell -ExecutionPolicy Bypass -File crear-portable.ps1   # ZIP autocontenido
powershell -ExecutionPolicy Bypass -File crear-exe.ps1        # MateriaVault.exe
```

El `.exe` es un lanzador WinForms + WebView2: arranca el servidor local en un
puerto libre, abre la ventana y actualiza el código sin tocar `data/`.

## Documentación

- [`docs/manual.md`](docs/manual.md) — manual completo: modelo de datos,
  catálogo, precios, imágenes, API local, CLI, pruebas y guía de uso.
- [`docs/api.md`](docs/api.md) — endpoints de la API local.
- [`docs/architecture.md`](docs/architecture.md) — cómo está montado por dentro.
- [`docs/build.md`](docs/build.md) — portable, `.exe` y release.
- [`CHANGELOG.md`](CHANGELOG.md) — cambios por versión.

## Datos y privacidad

- Todo vive en `data/` dentro de la carpeta del proyecto: base SQLite, caché de
  imágenes y copias de seguridad. Nada de AppData ni registro de Windows.
- El servidor escucha **solo en `127.0.0.1`** por defecto. Se puede abrir a la
  red local desde Avanzado (útil para el móvil como PWA).
- No hay telemetría. Las únicas conexiones salientes son a Scryfall (catálogo,
  precios e imágenes) y a CardTrader (imágenes de artes sin firma).

## Licencia

MIT. Ver [`LICENSE`](LICENSE). Cada fichero `.py` lleva
`# SPDX-License-Identifier: MIT`.

Datos e imágenes: Scryfall y Cardmarket (vía Scryfall), CardTrader para las
artes sin firma. Magic: The Gathering es propiedad de Wizards of the Coast;
este proyecto se acoge a su
[Fan Content Policy](https://company.wizards.com/en/legal/fancontentpolicy).
