# Compilar y publicar

Todo se hace con PowerShell desde la raíz del proyecto. No hay Node, ni
bundler, ni dependencias de Python: solo el intérprete.

## Requisitos

- **Python 3.10+** para desarrollo (`python -m app.cli …`).
- **Python embeddable** en `runtime\` para el portable y el `.exe`
  ([descarga](https://www.python.org/downloads/windows/) → *Windows embeddable
  package*, descomprimido en `runtime\`).
- **.NET Framework 4.x** (`csc.exe`) para el lanzador. Viene con Windows.
- **WebView2 Runtime** en el equipo destino (Windows 11 ya lo trae).

## WSL y Linux

La app en sí es **multiplataforma**: solo usa la biblioteca estándar. En WSL se
desarrolla y se prueba igual:

```bash
cd /mnt/c/Claptrap/proyectos/ff-mtg
python3 -m unittest discover -s tests -t .   # 701 OK
python3 -m app.cli serve --open              # http://127.0.0.1:8765
```

El `.exe` y el portable necesitan herramientas de Windows (`csc.exe`, el Python
embebido y las DLL de WebView2), pero **WSL2 puede invocarlas** por interop:

```bash
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile \
  -ExecutionPolicy Bypass -File 'C:\Claptrap\proyectos\ff-mtg\crear-portable.ps1' -Limpio
./runtime/python.exe -m unittest discover -s tests -t .
```

No hay `pwsh` de Linux, así que se usa el `powershell.exe` de Windows con rutas
de Windows (`C:\...`).

> **Aviso con SQLite:** `/mnt/c` es DrvFs (lento y con bloqueos raros en WAL).
> Para trabajo pesado (importar, sincronizar, auditar) copia el proyecto a ext4
> (`cp -a /mnt/c/Claptrap/proyectos/ff-mtg ~/ff-mtg`) y sincroniza el código de
> vuelta al terminar. No copies `data/` de un lado a otro con la app abierta.

## Desarrollo

```powershell
python -m app.cli init
python -m app.cli sync-catalog
python -m app.cli serve --open
```

Pruebas (sin red, con bases temporales):

```powershell
python -m unittest discover -s tests -t .
```

## Portable

```powershell
# Tu copia personal: usa tu data\ffmtg.db y tu config\settings.json
.\crear-portable.ps1

# Versión pública: base nueva solo con catálogo + todas las imágenes
.\crear-portable.ps1 -Limpio

# Versión ligera: sin caché de imágenes (la app las descarga al usarla)
.\crear-portable.ps1 -Limpio -SinCacheImagenes
```

Salida: `dist\materia-vault-portable-AAAAMMDD-HHMMSS.zip`.

El ZIP contiene `app/`, `web/`, `config/`, `fixtures/`, `docs/`, `runtime/`,
los lanzadores (`iniciar.bat`, `iniciar.ps1`), `README.md`, `LICENSE`,
`ATTRIBUTION.md`, `CHANGELOG.md`, `VERSION` y `data/ffmtg.db`.
Nunca incluye `data/cache/bulk`, `data/backups` ni `data/logs`.

`config/settings.json` solo se copia en la **copia personal**; la versión
pública (`-Limpio`) lo excluye siempre para no filtrar ajustes del usuario.

## .exe de escritorio

```powershell
.\crear-exe.ps1
```

Salida: `dist\MateriaVault.exe` (~350 MB) y `dist\ff-mtg-payload.zip`.

Cómo funciona:

1. `csc.exe` compila `tools\launcher\FFMTG.cs` con el icono `app.ico` y el
   manifiesto DPI.
2. El payload (código + web + runtime + imágenes) se comprime y se **pega al
   final del `.exe`** con 8 bytes de longitud al final.
3. Al arrancar, el lanzador comprueba la fecha del payload: si es más nueva
   que la instalada, actualiza el código **sin tocar `data/` ni
   `config/settings.json`**. También refresca `VERSION`, `LICENSE`,
   `ATTRIBUTION.md` y `CHANGELOG.md`.
4. Busca un puerto libre, arranca `python -m app.cli serve --port N` y abre la
   ventana WebView2.

Si el puerto 8765 ya está ocupado por **otra** instalación (otro `.exe`, un
portable, o cualquier otro programa), el lanzador no se engancha: arranca su
propio servidor en el siguiente puerto libre. Lo decide comparando el
identificador de `data/.instance` con el que publica `/api/health`.

## Iconos y tipografía

- Iconos PWA: `web/icons/icon-192.png`, `icon-512.png`,
  `icon-512-maskable.png`, `apple-touch-icon.png`.
- Icono del `.exe`: `tools\launcher\app.ico` (16, 24, 32, 48, 64, 128 y 256 px).
- Tipografía de títulos: **Cinzel** (SIL OFL), incluida en
  `web/fonts/cinzel-600.woff2` y `cinzel-700.woff2`. Se sirve desde el propio
  proyecto, sin CDN.

## Publicar una release

Sigue `VERSIONING.md`: SemVer `X.Y.Z`, `VERSION` con una línea sin `v` y
`CHANGELOG.md` en Keep a Changelog.

1. Pasar `## [Unreleased]` a `## [X.Y.Z] - AAAA-MM-DD` en `CHANGELOG.md`.
2. Actualizar `VERSION` y hacer el commit de release (`Release vX.Y.Z`).
3. Crear el tag anotado y empujar rama y tag.
4. Crear la GitHub Release y subir el `.exe` y el portable.

```powershell
git tag -a vX.Y.Z -m "vX.Y.Z"
git push origin main --tags
gh release create vX.Y.Z dist\MateriaVault.exe dist\materia-vault-portable-*.zip --title "vX.Y.Z" --notes-file docs\releases\vX.Y.Z.md
```

El repositorio **no contiene imágenes ni datos**: el `.exe` y el portable se
generan y se suben como assets de la release.
