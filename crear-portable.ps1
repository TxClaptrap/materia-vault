<#
    crear-portable.ps1
    Genera un ZIP portable de Materia Vault en .\dist\ con:
      app, web, config, fixtures, docs, runtime (Python embeddable),
      lanzadores, README y la base de datos.

    Dos modos:
      (por defecto)  Usa TU data\ffmtg.db y tu config\settings.json.
                     Es tu copia personal con tu coleccion.
      -Limpio        Crea una base NUEVA solo con el catalogo (sin coleccion,
                     sin listas, sin descartes) y descarga las imagenes.
                     Es la version que se publica en GitHub.

    Uso:
      .\crear-portable.ps1
      .\crear-portable.ps1 -Limpio
      .\crear-portable.ps1 -Limpio -SinCacheImagenes   (ZIP ligero, ~20 MB)
      .\crear-portable.ps1 -Destino D:\copias
#>
param(
    [switch]$Limpio,
    [switch]$SinCacheImagenes,
    [string]$Destino = "dist"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$build = Join-Path $root "tmp\portable-build-$stamp"
# Destino puede ser relativo al proyecto o una ruta absoluta.
$outDir = if ([System.IO.Path]::IsPathRooted($Destino)) { $Destino } else { Join-Path $root $Destino }
$zip = Join-Path $outDir "materia-vault-portable-$stamp.zip"

function Write-Step($text) { Write-Host "  $text" -ForegroundColor Cyan }

# --- comprobaciones previas -------------------------------------------------
$py = Join-Path $root "runtime\python.exe"
if (-not (Test-Path $py)) {
    throw "Falta runtime\python.exe. Descarga el Python embeddable en .\runtime (ver docs/build.md)."
}
if (-not $Limpio -and -not (Test-Path (Join-Path $root "data\ffmtg.db"))) {
    throw "Falta data\ffmtg.db. Arranca la app e importa tu CSV, o usa -Limpio para una version publica."
}

Write-Host ""
Write-Host "  Materia Vault · creando portable" -ForegroundColor Cyan
Write-Host ""

# --- copia base -------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $build | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $build "data\cache\images") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $build "data\logs") | Out-Null

$items = @("app", "web", "config", "fixtures", "docs", "runtime",
           "iniciar.bat", "iniciar.ps1", "README.md", "LICENSE",
           "ATTRIBUTION.md", "CHANGELOG.md", "VERSION", ".gitignore")
foreach ($item in $items) {
    $source = Join-Path $root $item
    if (Test-Path $source) {
        Write-Step "copiando $item"
        Copy-Item -Path $source -Destination $build -Recurse -Force
    }
}

if ($Limpio) {
    # Los ajustes personales nunca viajan en la version publica.
    $personalSettings = Join-Path $build "config\settings.json"
    if (Test-Path $personalSettings) { Remove-Item $personalSettings -Force }
}

# --- limpieza de basura de Python ------------------------------------------
Get-ChildItem -Path $build -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path $build -Recurse -File -Include "*.pyc", "*.pyo" -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue

# --- base de datos ----------------------------------------------------------
$dbDst = Join-Path $build "data\ffmtg.db"
if ($Limpio) {
    Write-Step "creando base limpia (catalogo, sin coleccion)"
    $env:FFMTG_DB = $dbDst
    $env:FFMTG_DATA_DIR = (Join-Path $build "data")
    & $py -m app.cli init | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Fallo 'init'" }
    Write-Step "sincronizando catalogo de Scryfall (tarda unos minutos)"
    & $py -m app.cli sync-catalog
    if ($LASTEXITCODE -ne 0) { throw "Fallo 'sync-catalog'" }
    Write-Step "curando candidatas (sets genericos)"
    & $py -m app.cli curate
    if ($LASTEXITCODE -ne 0) { throw "Fallo 'curate'" }
    Write-Step "auditando el catalogo contra all_cards (descarga el bulk)"
    & $py -m app.cli audit-bulk
    if ($LASTEXITCODE -ne 0) { throw "Fallo 'audit-bulk'" }
} else {
    Write-Step "copiando la base de datos (backup API de SQLite)"
    $dbSrc = Join-Path $root "data\ffmtg.db"
    & $py -c "import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()" $dbSrc $dbDst
    if ($LASTEXITCODE -ne 0) { throw "No se pudo copiar la base de datos" }
}

# --- imagenes ---------------------------------------------------------------
if (-not $SinCacheImagenes) {
    if ($Limpio) {
        Write-Step "descargando todas las imagenes (unos minutos, ~340 MB)"
        $env:FFMTG_DB = $dbDst
        $env:FFMTG_DATA_DIR = (Join-Path $build "data")
        & $py -m app.cli download-images
        if ($LASTEXITCODE -ne 0) { throw "Fallo 'download-images'" }
    } else {
        foreach ($sub in @("images", "icons")) {
            $src = Join-Path $root "data\cache\$sub"
            if (-not (Test-Path $src)) { continue }
            $dst = Join-Path $build "data\cache\$sub"
            New-Item -ItemType Directory -Force -Path $dst | Out-Null
            Write-Step "incluyendo cache de $sub"
            Copy-Item -Path (Join-Path $src "*") -Destination $dst -Force -ErrorAction SilentlyContinue
        }
    }
}

# --- settings ---------------------------------------------------------------
$settings = Join-Path $root "config\settings.json"
if (-not $Limpio -and (Test-Path $settings)) {
    Copy-Item $settings (Join-Path $build "config\settings.json") -Force
}

# --- limpieza antes de comprimir -------------------------------------------
# El bulk de Scryfall (~200 MB), las copias y los logs no van en el paquete.
foreach ($sub in @("cache\bulk", "backups", "logs")) {
    $path = Join-Path $build "data\$sub"
    if (Test-Path $path) {
        Write-Step "excluyendo data\$sub"
        Remove-Item $path -Recurse -Force -ErrorAction SilentlyContinue
    }
}
New-Item -ItemType Directory -Force -Path (Join-Path $build "data\logs") | Out-Null

# --- comprimir --------------------------------------------------------------
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
if (Test-Path $zip) {
    $backup = "$zip.old"
    Move-Item $zip $backup -Force
    Write-Step "ZIP previo conservado como $(Split-Path $backup -Leaf)"
}
Write-Step "comprimiendo en $Destino"
# Compress-Archive falla a veces con ficheros en uso (antivirus, python314.zip).
# System.IO.Compression.ZipFile es mas robusto y rapido.
Add-Type -AssemblyName System.IO.Compression.FileSystem
$attempts = 0
while ($true) {
    try {
        [System.IO.Compression.ZipFile]::CreateFromDirectory(
            $build, $zip,
            [System.IO.Compression.CompressionLevel]::Optimal,
            $false)
        break
    } catch {
        $attempts++
        if ($attempts -ge 3) { throw }
        Write-Step "reintento de compresion ($attempts)..."
        Start-Sleep -Seconds 2
    }
}

Remove-Item -Recurse -Force $build -ErrorAction SilentlyContinue
Remove-Item Env:\FFMTG_DB -ErrorAction SilentlyContinue
Remove-Item Env:\FFMTG_DATA_DIR -ErrorAction SilentlyContinue

$size = [math]::Round((Get-Item $zip).Length / 1MB, 1)
Write-Host ""
Write-Host "  Portable creado: $zip" -ForegroundColor Green
Write-Host "  Tamano: $size MB" -ForegroundColor Green
Write-Host ""
Write-Host "  Contenido: app, web, config, fixtures, docs, runtime, lanzadores, README,"
Write-Host "             data/ffmtg.db y (opcional) la cache de imagenes."
Write-Host "  Excluido:  data/cache/bulk, data/backups y data/logs"
Write-Host ""
