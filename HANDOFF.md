<!-- SPDX-License-Identifier: MIT -->
# Traspaso de Materia Vault

> **Lee esto entero antes de tocar nada.** Está escrito para que una sesión nueva
> (en WSL, con otro ecosistema) pueda continuar el proyecto sin preguntar nada.
> Última actualización: **29/12/2026**.

---

## 0. Resumen en diez líneas

- **Qué es:** gestor local de una colección de **Magic: The Gathering — Final
  Fantasy**. Python estándar + SQLite + web vanilla. Cero dependencias.
- **Dónde vive:** `C:\Claptrap\proyectos\ff-mtg` (Windows) =
  `/mnt/c/Claptrap/proyectos/ff-mtg` (WSL).
- **Estado:** versión **0.1.0** publicada en GitHub con `.exe` y portable.
- **Tests:** **701 OK** (1 skipped), en Windows y en WSL.
- **Datos reales del usuario:** en `data/` (no versionado). 1.931 cartas.
- **Lo que falta:** versión móvil (APK), histórico de precios real, y pulir arte.
- **Regla de oro:** el repo **no lleva imágenes ni datos**; el portable las
  descarga al montarse.
- **Lo que NO se puede hacer desde WSL:** compilar el `.exe` (necesita `csc.exe`
  y WebView2 de Windows).

---

## 1. Dónde está todo

| Qué | Windows | WSL |
| --- | --- | --- |
| Proyecto | `C:\Claptrap\proyectos\ff-mtg` | `/mnt/c/Claptrap/proyectos/ff-mtg` |
| Base de datos | `data\ffmtg.db` (53,8 MB) | `data/ffmtg.db` |
| Caché de imágenes | `data\cache\images` (4.910 ficheros, 338 MB) | igual |
| Iconos de set | `data\cache\icons` (18 SVG) | igual |
| Copias de seguridad | `data\backups` | igual |
| Ajustes personales | `config\settings.json` (no versionado) | igual |
| Distribuibles | `dist\` (no versionado) | igual |

Repositorio: **https://github.com/TxClaptrap/materia-vault** (público, MIT).
Release: **https://github.com/TxClaptrap/materia-vault/releases/tag/v0.1.0**

---

## 2. Estado actual (29/12/2026)

### Código

- 111 ficheros versionados, ~5 MB. Sin binarios pesados.
- Árbol de trabajo limpio; `main` sincronizado con `origin/main`.
- Último commit de código/CI: `8743385 CI: actualiza checkout y setup-python a v7` (29/12/2026).
- CI de GitHub Actions en verde en Ubuntu y Windows (`.github/workflows/tests.yml`).
- Versión única en `VERSION` (`0.1.0`); `CHANGELOG.md` con `[Unreleased]` y `VERSIONING.md`.
- `AGENTS.md` y `.opencode/memoria/` son locales (ignorados en git), como en el resto del ecosistema.

### Datos reales del usuario (en `data/`, NO en git)

| Métrica | Valor |
| --- | ---: |
| Impresiones en catálogo | 6.019 |
| Variantes (acabado × idioma) | 11.503 |
| Ejemplares en colección | 1.776 filas / 1.931 unidades |
| Artes registradas | 130 |
| Grupos descartados | 53 |
| Listas propias | 1 |
| Candidatas sin curar | **0** (catálogo fiable) |
| Días de histórico de valor | 3 |

> El histórico de valor solo tiene 3 días porque **empieza el día que se usa la
> app**. Scryfall no publica series históricas (ver §9.2).

### Release publicada

| Asset | Tamaño | Notas |
| --- | ---: | --- |
| `MateriaVault.exe` | 333 MB | Lanzador WinForms + WebView2, payload embebido |
| `materia-vault-portable-20261226-074807.zip` | 332 MB | Mismo payload, sin lanzador |

Los dos llevan **4.419 imágenes** dentro y una base **solo de catálogo** (sin la
colección del usuario).

### Construcción local (29/12/2026)

| Asset | Tamaño | Notas |
| --- | ---: | --- |
| `dist\MateriaVault.exe` | 333,6 MB | Reconstruido con el payload nuevo; aún no subido a GitHub |
| `dist\materia-vault-portable-20261229-031837.zip` | 332,7 MB | 4.422 imágenes, `VERSION` 0.1.0, **sin** `config\settings.json` |
| `dist\ff-mtg-payload.zip` | 332,7 MB | Copia idéntica al portable anterior |

Verificado: el payload embebido en el `.exe` coincide por SHA-256 con el
portable; el portable extraído arranca con `runtime\python.exe`, responde
`0.1.0` y `stats` funciona. El ZIP conserva las barras invertidas de
`.NET Framework` en los nombres internos (igual que las builds anteriores).

---

## 3. Arrancar en 30 segundos

### En WSL (recomendado ahora)

```bash
cd /mnt/c/Claptrap/proyectos/ff-mtg
python3 -m app.cli serve --open      # http://127.0.0.1:8765
```

Comprobado: Python 3.14.4 de Ubuntu, arranca y responde `HTTP 200`.
Desde el navegador de Windows funciona `http://127.0.0.1:8765` (WSL2 reenvía
localhost).

### Tests

```bash
python3 -m unittest discover -s tests -t .     # 701 OK, ~17 s en WSL
```

### En Windows (para el .exe)

```powershell
cd C:\Claptrap\proyectos\ff-mtg
.\iniciar.bat
```

---

## 4. Mapa del código

```
app/
  cli.py            Comandos de consola (init, sync-catalog, serve, demo-data…)
  server.py         HTTP + API JSON (88 rutas). Api.handle se prueba sin sockets.
  schema.sql        Esquema SQLite completo (todo IF NOT EXISTS)
  db.py             Conexión, PRAGMAs, migraciones idempotentes
  config.py         Rutas, ajustes, instance_id() de la instalación
  catalog.py        Sincronización con Scryfall, inclusión de sets, precios
  collection.py     Resumen, valor, estadísticas
  groups.py         Agrupación por impresión + acabado (colección y faltantes)
  collection_ops.py Añadir/quitar/editar ejemplares
  lists.py          Listas propias
  alerts.py         Alertas de precio
  artcards.py       Art cards (AFIN/AFIC), imágenes sin firma de CardTrader
  prices.py         Precios Cardmarket EUR vía Scryfall
  history.py        Histórico de valor (una foto al día)
  images.py         Caché de imágenes, descarga masiva, iconos de set
  importer.py       Importación del CSV de ManaBox
  transfer.py       Import/export CSV y ZIP (formatos de otras apps)
  exports.py        Exportadores por formato
  share.py          Ficha HTML autocontenida
  backup.py         Copias de seguridad antes de escribir
  activity.py       Deshacer/rehacer
  coverage.py       Informe de fiabilidad del catálogo
  curation.py       Reglas y curación de sets genéricos
  bulk.py           Auditoría contra all_cards de Scryfall
  demo.py           Datos de prueba (colección de ejemplo)
  variants.py       Normalización de acabados/idiomas y precios
web/
  index.html        Una sola página con pestañas
  app.js            Todo el frontend (sin build, sin módulos)
  styles.css        Tema oscuro, variables CSS, container queries
  sw.js             Service worker (PWA)
  fonts/            Cinzel (OFL), 2 woff2
  icons/            Iconos PWA (los genera tools/make_icons.py)
tools/
  launcher/FFMTG.cs Lanzador WinForms + WebView2 (el .exe)
  launcher/app.ico  Icono multi-tamaño
  make_icons.py     Regenera iconos PNG + .ico (sin Pillow)
tests/              701 pruebas, sin red, con BD temporales
docs/               manual.md, api.md, architecture.md, build.md
crear-portable.ps1  ZIP portable (con -Limpio para la versión pública)
crear-exe.ps1       .exe (con -Limpio y -Payload para reutilizar un portable)
```

---

## 5. Las seis ideas que explican el diseño

1. **La unidad es la impresión + acabado, no el nombre.** Un *grupo* es
   `set_code|collector_number|oracle_id`. Tener la normal no oculta que falta la
   foil, y dos impresiones del mismo nombre no se mezclan.
2. **El catálogo es la fuente de verdad.** `printings` (todas las impresiones, en
   todos los idiomas) + `variants` (impresión × acabado × idioma). La colección
   solo guarda propiedad. **Los faltantes se calculan, no se guardan.**
3. **Todo dentro del proyecto.** `data/` y `config/` junto al código. Nada de
   AppData ni registro. Eso es lo que hace la carpeta portable.
4. **Escrituras con copia previa.** `backup.backup_before_write()` antes de
   importar, resetear o cargar datos de prueba.
5. **Migraciones idempotentes.** `db.init_db()` ejecuta `schema.sql` y añade
   columnas que falten. Abrir una base vieja nunca rompe.
6. **Una instalación = un servidor.** Cada copia guarda un id en
   `data/.instance` y lo publica en `/api/health`. Si el 8765 está ocupado por
   otra copia, el lanzador arranca en el siguiente puerto libre.

---

## 6. Modelo de datos

```
printings (scryfall_id PK)
  └── variants (scryfall_id, finish, language)  UNIQUE
        ├── collection_items (variant_id, quantity, condition, purchase_price,
        │                     price_at_add, added_at, signed, altered…)
        ├── custom_list_items (list_id, variant_id, quantity)
        ├── ignored_missing   (variant_id)          -- legado
        └── price_history     (variant_id, day, price_eur)
```

Tablas sueltas:

| Tabla | Para qué |
| --- | --- |
| `sets` | Caché de `/sets` de Scryfall |
| `catalog_inclusion` | Qué sets entran, cuáles están pendientes y por qué |
| `catalog_candidate` | Cartas de sets genéricos candidatas a entrar |
| `curation_decision` | Decisión tomada sobre cada candidata, con evidencia |
| `ignored_groups` | Grupos + acabado descartados (no borran nada) |
| `artcard_catalog` / `artcard_review` | Artes del catálogo y su revisión |
| `value_history` | Una fila por día: valor total de la colección |
| `price_alerts` | Avisos "si baja de X €" |
| `activity_log` | Historial para deshacer/rehacer |
| `sync_log` | Historial de sincronizaciones |
| `meta` | Clave/valor: versiones, fechas, huellas |

---

## 7. Decisiones cerradas (no las revientes sin motivo)

| Decisión | Por qué |
| --- | --- |
| **Nombre "Materia Vault"**, identificador interno `ff-mtg` | Renombrar rutas y formatos rompería exports y bases existentes |
| **Sin `backdrop-filter` en CSS** | Medido: 6 % de un núcleo constante con él, 0,5 % sin él. Causaba parpadeo |
| **Glow del icono con `box-shadow`**, no `filter: drop-shadow` | El filtro se re-rasteriza en cada frame |
| **Diálogo de confirmación propio** (`askConfirm`) | El `confirm()` nativo muestra "127.0.0.1:8765 dice" |
| **Job Object en el lanzador** | Si se mata el `.exe`, el servidor Python muere con él y no deja la carpeta bloqueada |
| **Precios del ejemplo desde `raw_json`** | Son los reales de Scryfall; antes se inventaban por rareza |
| **El paginador se recoloca solo** | Si los datos cambian y tu página ya no existe, antes salía vacía |
| **Idioma de la interfaz: español** | Es una app personal; los textos son locales a propósito |
| **Imágenes siempre dentro del proyecto** | Funciona sin conexión; el repo no las lleva |
| **`scrollbar-gutter: stable`** | Sin él, el gráfico cambiaba de alto y entraba en bucle |

---

## 8. Trampas y cosas que duelen

### 8.1 SQLite sobre `/mnt/c` (WSL)

`/mnt/c` es DrvFs: **lento** y con bloqueos raros para SQLite en modo WAL. La app
funciona (probado: arranca y responde), pero si vas a hacer trabajo pesado
(importar, sincronizar, auditar) **copia el proyecto a ext4**:

```bash
cp -a /mnt/c/Claptrap/proyectos/ff-mtg ~/ff-mtg
cd ~/ff-mtg && python3 -m app.cli serve --open
```

Y cuando termines, sincroniza el código de vuelta (no `data/`).

### 8.2 El `.exe` solo se compila con herramientas de Windows (también desde WSL)

`crear-exe.ps1` usa `csc.exe` (.NET Framework) y las DLL de WebView2. No hay
PowerShell de Linux, pero WSL2 puede invocar los ejecutables de Windows:

```bash
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile \
  -ExecutionPolicy Bypass -File 'C:\Claptrap\proyectos\ff-mtg\crear-portable.ps1' -Limpio
./runtime/python.exe -m unittest discover -s tests -t .   # Python embebido Windows
```

Comprobado el 29/12/2026: parser de PowerShell 5.1, `csc.exe` compila
`FFMTG.cs` y la suite pasa con `runtime/python.exe`. Si algo falla en el
empaquetado, el diagnóstico está en la salida de PowerShell.

### 8.3 `gh` y el push desde WSL

- `gh` está instalado en **`C:\Claptrap\tools\gh\gh.exe`** (Windows), autenticado
  como `TxClaptrap` con token en el llavero de Windows.
- Desde WSL ese llavero no existe: hay que instalar `gh` en Ubuntu
  (`sudo apt install gh` y `gh auth login`) o empujar con un token.
- En Windows, el helper de credenciales daba **401** al hacer push; el remedio
  fue empujar con el token en la URL:
  ```powershell
  $t = (& 'C:\Claptrap\tools\gh\gh.exe' auth token).Trim()
  git -c credential.helper= push "https://x-access-token:$t@github.com/TxClaptrap/materia-vault.git" main:main
  ```

### 8.4 `data/` no está en git

La colección real del usuario vive solo en esta máquina. **No la borres.** Si
hace falta un respaldo: `python3 -m app.cli backups --create --reason manual`.

### 8.5 Primer arranque = 80 segundos de sincronización

`prices_auto_update` lanza una sincronización completa (81 lotes, 6.018 cartas)
si han pasado 24 h. En el primer arranque coincide con Defender escaneando
330 MB y con WebView2 creando su perfil: la CPU sube y parece que va mal. Es
normal y solo pasa una vez. Se puede desactivar en Avanzado.

### 8.6 El chocobo de 50.000 € es real

`fin #551f` (Traveling Chocobo, foil, serializada) vale **50.000 €** según
Scryfall. No es un bug. Igual que `ppro #2025-1` (Cloud): normal 885 €, foil
7.182 €.

### 8.7 Artes AFIN normales

En el build limpio, `import_cardtrader_images` devolvió **0** actualizaciones
(las imágenes ya venían resueltas del `art_crop`). Si las artes normales se ven
recortadas en vez de con el blueprint completo, revisar
`artcards.import_cardtrader_images` y el endpoint público de CardTrader.

---

## 9. Pendientes, por orden

### 9.1 Versión móvil (APK) — siguiente hito

El payload ya está preparado: `dist/ff-mtg-payload.zip` es el mismo ZIP que usa
el `.exe`. La idea original era meterlo en `assets/` de un APK y extraerlo al
arrancar, con un WebView apuntando a `127.0.0.1`.

Puntos a resolver:
- Extraer 330 MB en el primer arranque en Android (lento; valorar versión sin
  imágenes y descargarlas bajo demanda).
- El servidor Python no corre en Android: haría falta **Chaquopy** o reescribir
  la capa de datos en Kotlin. Es la decisión grande que hay que tomar.
- Alternativa barata: PWA instalable (ya funciona) + acceso por LAN.

### 9.2 Histórico real de precios (opcional)

Hoy `value_history` empieza el día que se usa la app. Para tener pasado:
**MTGJSON** publica `AllPrices.json` (~146 MB comprimido) con precios diarios de
Cardmarket en EUR por UUID de Scryfall desde 2020. Plan: descargar una vez,
filtrar solo Final Fantasy y rellenar `price_history`. No está implementado.

### 9.3 Token de CardTrader (opcional)

Las artes sin firma salen del endpoint público de blueprints (sin clave). Si
algún día lo cierran, el token se saca gratis en la cuenta de CardTrader
(Developers area) y se enchufa en `config/settings.json`.

### 9.4 Detalles de interfaz

- Valorar un `parar.bat` de doble clic para el portable.
- Revisar el aviso de "faltantes incompletos" en instalaciones donde el usuario
  no quiera auditar (hoy es honesto, pero asusta).
- El selector de páginas ya tiene números y salto de 10 (§7).

---

## 10. Publicar una versión

### Portable público (Windows)

```powershell
.\crear-portable.ps1 -Limpio          # base nueva + catálogo + curación + auditoría + imágenes
```

Tarda ~10 minutos: sincroniza catálogo, cura candidatas, audita contra
`all_cards`, descarga 4.400 imágenes y comprime.

### .exe

```powershell
.\crear-exe.ps1 -Payload dist\materia-vault-portable-XXXX.zip
```

Reutilizar un portable ya montado evita repetir la sincronización.

### Subir la release

```powershell
$gh = 'C:\Claptrap\tools\gh\gh.exe'
& $gh release upload v0.1.0 dist\MateriaVault.exe dist\materia-vault-portable-*.zip --clobber
```

---

## 11. Qué se hizo en la última sesión (29/12/2026, pulido Windows)

1. **Versión única:** `VERSION` (`0.1.0`), `app/__init__.py` la lee y
   `/api/health` publica `app.__version__`.
2. **Ecosistema OpenCode:** `VERSIONING.md`, `CHANGELOG.md` con `[Unreleased]`
   y enlaces; `AGENTS.md` + `.opencode/memoria/` locales (ignorados en git).
3. **Portable público sin ajustes personales:** `crear-portable.ps1 -Limpio`
   elimina `config/settings.json` antes de construir e incluye `VERSION`.
4. **Lanzador `.exe`:** al actualizar no pisa `config/settings.json` y refresca
   `VERSION`, `LICENSE`, `ATTRIBUTION.md` y `CHANGELOG.md`.
5. **Docs:** `MateriaVault.exe`, carpeta `MateriaVault`, nombre real del
   portable; retirada la mención falsa a una regla de firewall.
6. **Tests:** 7 pruebas nuevas (701 OK, 1 skipped), también con
   `runtime\python.exe` de Windows.
7. **Build Windows desde WSL:** PowerShell 5.1 y `csc.exe` invocados por
   interop; portable `-Limpio` y `.exe` reconstruidos y verificados. El `.exe`
   abre bien en Windows (probado por el usuario).
8. **Repo GitHub:** README con sección de versionado y enlaces de contribución,
   CI en `.github/workflows/tests.yml` (Ubuntu + Windows, Python 3.12),
   metadatos de topics/descripción revisados y `main` empujado a `origin`.

## 12. Qué se hizo en la sesión anterior (26/12/2026)

Todo está en `git log`, pero el contexto importa:

1. **Publicación en GitHub.** Repo creado, 107 ficheros, topics, release con
   `.exe` y portable. Se limpiaron rutas personales y menciones a IA.
2. **Documentación.** README nuevo, manual de 1.400 líneas, `api.md`,
   `architecture.md`, `build.md`, `CHANGELOG.md`.
3. **Imágenes fuera del repo.** `python -m app.cli download-images` y el build
   `-Limpio` que las descarga al montar el portable.
4. **Datos de prueba.** `python -m app.cli demo-data` + botón en Avanzado.
5. **Catálogo curado al empaquetar.** `curate` + `audit-bulk` antes de comprimir
   (373 candidatas resueltas, 11 cartas que faltaban, veredicto FIABLE).
6. **Aislamiento por instalación.** `data/.instance` + `/api/health`.
7. **Arreglo del parpadeo.** Fuera `backdrop-filter`; la gráfica ya no se borra
   al refrescar; el sondeo de sincronización se para al salir de Avanzado.
8. **Job Object.** El servidor muere con el lanzador.
9. **Precios reales en el ejemplo.** Desde `raw_json`, no inventados.
10. **Paginador con números**, primera/última y salto de 10.

---

## 13. Chuleta de comandos

```bash
# Arrancar
python3 -m app.cli serve --open

# Tests
python3 -m unittest discover -s tests -t .

# Catálogo y precios
python3 -m app.cli sync-catalog
python3 -m app.cli sync-prices
python3 -m app.cli curate
python3 -m app.cli audit-bulk
python3 -m app.cli coverage

# Datos de prueba
python3 -m app.cli demo-data

# Imágenes offline
python3 -m app.cli download-images

# Copias
python3 -m app.cli backups --create --reason manual
python3 -m app.cli backups

# Resumen en JSON
python3 -m app.cli stats
```

```powershell
# Windows: distribuir
.\crear-portable.ps1 -Limpio
.\crear-exe.ps1 -Payload dist\materia-vault-portable-XXXX.zip
```

---

## 14. Si algo no cuadra

1. `python3 -m app.cli stats` → resumen real de la base.
2. `python3 -m app.cli coverage` → ¿el catálogo es fiable y por qué no?
3. `data/logs/` y la tabla `sync_log` → qué pasó en la última sincronización.
4. `python3 -m unittest discover -s tests -t .` → 701 pruebas en 17 s.
5. `docs/manual.md` → el detalle de cada función, escrito en su día.
