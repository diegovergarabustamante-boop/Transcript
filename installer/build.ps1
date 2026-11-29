<#
  Construye el instalador:  dist\Transcriptor-Setup-<versión>.exe

  Qué hace:
    1. Descarga Python 3.12 "embeddable" (sin instalar nada en el sistema) y le añade pip + pywebview.
    2. Copia el código de la app (app.py, engine.py, ui\ ...) a una carpeta temporal (installer\build\stage).
    3. Compila el instalador con Inno Setup (ISCC.exe).

  Requisitos para QUIEN CONSTRUYE (los usuarios finales no necesitan nada):
    - Inno Setup 6   ->  winget install JRSoftware.InnoSetup
    - Internet (primera vez; luego se usa installer\cache)

  Uso:   powershell -ExecutionPolicy Bypass -File installer\build.ps1
          (añade -Clean para reconstruir todo desde cero)
#>
param([switch]$Clean)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Root     = Split-Path -Parent $PSScriptRoot
$Here     = $PSScriptRoot
$Cache    = Join-Path $Here "cache"
$Stage    = Join-Path $Here "build\stage"
$Dist     = Join-Path $Root "dist"
$PyVer    = "3.12.10"
$PyEmbed  = "https://www.python.org/ftp/python/$PyVer/python-$PyVer-embed-amd64.zip"
$GetPip   = "https://bootstrap.pypa.io/get-pip.py"

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

# ── Versión (se lee de engine.py — fuente única) ─────────────────────────────
$verLine = Select-String -Path (Join-Path $Root "engine.py") -Pattern '^APP_VERSION\s*=\s*"([^"]+)"' | Select-Object -First 1
if (-not $verLine) { throw "No se encontró APP_VERSION en engine.py" }
$Version = $verLine.Matches[0].Groups[1].Value
Write-Host "Versión: $Version"

# ── Inno Setup ───────────────────────────────────────────────────────────────
$iscc = $null
$cmd = Get-Command iscc -ErrorAction SilentlyContinue
if ($cmd) { $iscc = $cmd.Source }
foreach ($p in @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe")) {
    if (-not $iscc -and (Test-Path $p)) { $iscc = $p }
}
if (-not $iscc) { throw "No se encontró Inno Setup 6. Instálalo con:  winget install JRSoftware.InnoSetup" }

# ── Limpieza ─────────────────────────────────────────────────────────────────
if ($Clean -and (Test-Path (Join-Path $Here "build"))) { Remove-Item (Join-Path $Here "build") -Recurse -Force }
New-Item -ItemType Directory -Force $Cache, $Dist | Out-Null
if (Test-Path $Stage) { Remove-Item $Stage -Recurse -Force }
New-Item -ItemType Directory -Force $Stage | Out-Null

# ── 1. Python embebido ───────────────────────────────────────────────────────
Step "Python $PyVer (embeddable)"
$zip = Join-Path $Cache "python-$PyVer-embed-amd64.zip"
if (-not (Test-Path $zip)) { Invoke-WebRequest $PyEmbed -OutFile $zip }
$PyDir = Join-Path $Stage "python"
Expand-Archive $zip -DestinationPath $PyDir -Force

# Activar site-packages (pip) y encontrar el código de la app (..\app)
$pth = Get-ChildItem $PyDir -Filter "python*._pth" | Select-Object -First 1
$stem = [IO.Path]::GetFileNameWithoutExtension($pth.Name)   # p. ej. python312._pth -> python312._pth
$zipName = ($pth.BaseName) + ".zip"
Set-Content -Path $pth.FullName -Encoding ASCII -Value @(
    $zipName, ".", "..\app", "Lib\site-packages", "import site"
)

Step "pip"
$gp = Join-Path $Cache "get-pip.py"
if (-not (Test-Path $gp)) { Invoke-WebRequest $GetPip -OutFile $gp }
& "$PyDir\python.exe" $gp --no-warn-script-location --disable-pip-version-check
if ($LASTEXITCODE -ne 0) { throw "get-pip falló" }

Step "pywebview (interfaz)"
& "$PyDir\python.exe" -m pip install --no-warn-script-location --disable-pip-version-check pywebview
if ($LASTEXITCODE -ne 0) { throw "pip install pywebview falló" }

# Recortar lo que no hace falta para que el instalador pese menos
Get-ChildItem $PyDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem $PyDir -Recurse -Directory -Filter "tests" -ErrorAction SilentlyContinue | Where-Object { $_.FullName -like "*site-packages*" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# ── 2. Código de la app ──────────────────────────────────────────────────────
Step "Código de la aplicación"
$AppDir = Join-Path $Stage "app"
New-Item -ItemType Directory -Force $AppDir, (Join-Path $AppDir "assets") | Out-Null
foreach ($f in "app.py", "engine.py", "transcriber.py", "requirements.txt", "README.md", "Transcriptor.bat") {
    $src = Join-Path $Root $f
    if (Test-Path $src) { Copy-Item $src $AppDir }
}
Copy-Item (Join-Path $Root "ui") (Join-Path $AppDir "ui") -Recurse
Copy-Item (Join-Path $Here "assets\icon.ico") (Join-Path $AppDir "assets")

# ── 3. Compilar el instalador ────────────────────────────────────────────────
Step "Compilando instalador con Inno Setup"
& $iscc "/DAppVersion=$Version" "/DStageDir=$Stage" "/DOutDir=$Dist" (Join-Path $Here "Transcriptor.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC falló (código $LASTEXITCODE)" }

$exe = Join-Path $Dist "Transcriptor-Setup-$Version.exe"
$mb = [math]::Round((Get-Item $exe).Length / 1MB, 1)
Write-Host "`nListo: $exe  ($mb MB)" -ForegroundColor Green
