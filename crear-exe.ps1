<#
    crear-exe.ps1
    Genera un UNICO ejecutable (dist\MateriaVault.exe) que lleva la app dentro:

      - Al abrirlo la primera vez, extrae todo en una carpeta "MateriaVault"
        junto al .exe.
      - Despues arranca el servidor local y abre la ventana.
      - Las siguientes veces solo arranca (no vuelve a extraer).

    El .exe es un lanzador pequeno con el ZIP portable pegado al final.

    El ZIP se guarda tambien como dist\ff-mtg-payload.zip: es el MISMO paquete
    que usara la version Android (se mete en assets/ y se extrae al arrancar),
    asi que lo que se empaqueta aqui sirve para las dos.

    Uso:
      .\crear-exe.ps1                       (tu coleccion personal)
      .\crear-exe.ps1 -Limpio               (version publica: catalogo + imagenes)
      .\crear-exe.ps1 -Payload <ruta.zip>   (reutiliza un portable ya montado)
      .\crear-exe.ps1 -SinCacheImagenes     (exe pequeno, sin imagenes)
#>
param(
    [switch]$Limpio,
    [switch]$SinCacheImagenes,
    [string]$Payload = "",
    [string]$Destino = "dist"
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$csc = 'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path $csc)) {
    $csc = 'C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe'
}
if (-not (Test-Path $csc)) {
    throw "No encuentro csc.exe (compilador de C# de .NET Framework)."
}

$tmp = Join-Path $root 'tmp'
$payloadDir = Join-Path $tmp 'exe-payload'
$stub = Join-Path $tmp 'FFMTG-stub.exe'
$src = Join-Path $root 'tools\launcher\FFMTG.cs'
$lib = Join-Path $root 'tools\launcher\lib'
$icon = Join-Path $root 'tools\launcher\app.ico'

New-Item -ItemType Directory -Force -Path $tmp | Out-Null
Remove-Item $payloadDir -Recurse -Force -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "  Materia Vault - creando ejecutable" -ForegroundColor Cyan
Write-Host ""

# 1) ZIP portable: se reutiliza uno ya montado o se genera ahora
if ($Payload -ne "") {
    if (-not (Test-Path $Payload)) { throw "No existe el payload: $Payload" }
    $zip = Get-Item $Payload
    Write-Host "  reutilizando payload: $($zip.Name)" -ForegroundColor Cyan
} else {
    $portableArgs = @{ Destino = $payloadDir }
    if ($SinCacheImagenes) { $portableArgs['SinCacheImagenes'] = $true }
    if ($Limpio) { $portableArgs['Limpio'] = $true }
    & (Join-Path $root 'crear-portable.ps1') @portableArgs | Out-Null

    $zip = Get-ChildItem $payloadDir -Filter '*-portable-*.zip' |
        Sort-Object LastWriteTime | Select-Object -Last 1
}
if (-not $zip) { throw "No se genero el ZIP portable." }

# El mismo paquete sirve para el APK: se guarda en dist con nombre fijo.
$payload = Join-Path $root "$Destino\ff-mtg-payload.zip"
New-Item -ItemType Directory -Force -Path (Join-Path $root $Destino) | Out-Null
Copy-Item $zip.FullName $payload -Force
Write-Host "  payload reutilizable: $payload" -ForegroundColor Cyan

# 2) Compila el lanzador (WinForms + WebView2, sin consola)
Write-Host "  compilando lanzador" -ForegroundColor Cyan
$refs = @(
    '/r:System.Windows.Forms.dll',
    '/r:System.Drawing.dll',
    '/r:System.IO.Compression.FileSystem.dll',
    "/r:$(Join-Path $lib 'Microsoft.Web.WebView2.Core.dll')",
    "/r:$(Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll')"
)
$resources = @(
    "/resource:$(Join-Path $lib 'Microsoft.Web.WebView2.Core.dll'),Microsoft.Web.WebView2.Core.dll",
    "/resource:$(Join-Path $lib 'Microsoft.Web.WebView2.WinForms.dll'),Microsoft.Web.WebView2.WinForms.dll",
    "/resource:$(Join-Path $lib 'WebView2Loader.dll'),WebView2Loader.dll"
)
Remove-Item $stub -Force -ErrorAction SilentlyContinue
$cscArgs = @('/nologo', '/target:winexe', '/platform:x64', "/out:$stub") + $refs + $resources
$manifest = Join-Path $root 'tools\launcher\app.manifest'
if (Test-Path $manifest) { $cscArgs += "/win32manifest:$manifest" }
if (Test-Path $icon) { $cscArgs += "/win32icon:$icon" }
$cscArgs += $src
& $csc @cscArgs
if ($LASTEXITCODE -ne 0) { throw "Fallo al compilar el lanzador." }
if (-not (Test-Path $stub)) { throw "No se pudo compilar el lanzador." }

# 3) Une lanzador + ZIP + tamano
$outDir = Join-Path $root $Destino
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$out = Join-Path $outDir 'MateriaVault.exe'
Remove-Item $out -Force -ErrorAction SilentlyContinue

Copy-Item $stub $out -Force
$bytes = [System.IO.File]::ReadAllBytes($zip.FullName)
$stream = [System.IO.File]::Open($out, [System.IO.FileMode]::Append)
try {
    $stream.Write($bytes, 0, $bytes.Length)
    $len = [System.BitConverter]::GetBytes([int64]$bytes.Length)
    $stream.Write($len, 0, 8)
} finally {
    $stream.Close()
}

Remove-Item $payloadDir -Recurse -Force -ErrorAction SilentlyContinue

$size = [math]::Round((Get-Item $out).Length / 1MB, 1)
Write-Host ""
Write-Host "  Ejecutable creado: $out" -ForegroundColor Green
Write-Host "  Tamano: $size MB" -ForegroundColor Green
Write-Host ""
Write-Host "  Al abrirlo se instala en una carpeta 'MateriaVault' junto al .exe"
Write-Host "  y arranca el servidor local con el navegador."
Write-Host ""
