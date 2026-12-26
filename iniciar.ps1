<#
    Lanzador de Materia Vault para Windows.
    - Busca Python (primero un runtime portable dentro del proyecto, luego el del sistema).
    - Arranca la interfaz web local en 127.0.0.1 y abre el navegador.
    - No instala nada, no escribe fuera de la carpeta del proyecto.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Resolve-Python {
    $local = @(
        (Join-Path $root 'runtime\python.exe'),
        (Join-Path $root 'python\python.exe'),
        (Join-Path $root '.venv\Scripts\python.exe')
    )
    foreach ($candidate in $local) {
        if (Test-Path $candidate) {
            return @{ Exe = $candidate; Args = @() }
        }
    }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) { return @{ Exe = $py.Source; Args = @('-3') } }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { return @{ Exe = $python.Source; Args = @() } }
    return $null
}

$python = Resolve-Python
if (-not $python) {
    Write-Host ""
    Write-Host "  No he encontrado Python." -ForegroundColor Yellow
    Write-Host "  Opciones:"
    Write-Host "    1) Instala Python 3.10 o superior (python.org) y vuelve a lanzar."
    Write-Host "    2) Copia un Python embeddable en .\runtime\python.exe (portable de verdad)."
    Write-Host ""
    exit 1
}

$version = & $python.Exe @($python.Args) -c "import sys; print('%d.%d' % sys.version_info[:2])"
$parts = $version.Trim().Split('.')
if ([int]$parts[0] -lt 3 -or ([int]$parts[0] -eq 3 -and [int]$parts[1] -lt 10)) {
    Write-Host "  Python $version detectado. Hace falta 3.10 o superior." -ForegroundColor Yellow
    exit 1
}

# Si el puerto por defecto esta ocupado (otra copia de la app u otro programa),
# se usa el siguiente libre para no mezclar colecciones ni fallar al arrancar.
function Test-PortBusy([int]$port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect('127.0.0.1', $port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(400)
        $busy = $ok -and $client.Connected
        $client.Close()
        return $busy
    } catch {
        return $false
    }
}

$port = 8765
while ((Test-PortBusy $port) -and $port -lt 8805) { $port++ }
$url = "http://127.0.0.1:$port/"

Write-Host ""
Write-Host "  Materia Vault · gestor local de la coleccion Final Fantasy" -ForegroundColor Cyan
Write-Host "  Python $version · datos en .\data" -ForegroundColor DarkGray
if ($port -ne 8765) {
    Write-Host "  El puerto 8765 estaba ocupado: usando el $port." -ForegroundColor Yellow
}
Write-Host "  Abriendo $url" -ForegroundColor DarkGray
Write-Host "  Pulsa Ctrl+C para parar." -ForegroundColor DarkGray
Write-Host ""

& $python.Exe @($python.Args) -m app.cli serve --open --port $port
exit $LASTEXITCODE
