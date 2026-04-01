# setup.ps1 - Crea el entorno virtual e instala todas las dependencias
# Uso: .\setup.ps1

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

Write-Host ""
Write-Host "============================================================"
Write-Host "  Audio/Video Transcriber - Configuracion del entorno"
Write-Host "============================================================"
Write-Host ""

# 1. Verificar Python
$python = $null
foreach ($cmd in @("python", "python3")) {
    try {
        $ver = & $cmd --version 2>&1
        if ($ver -match "Python 3\.(\d+)") {
            $minor = [int]$Matches[1]
            if ($minor -ge 9) {
                $python = $cmd
                Write-Host "  OK $ver encontrado ($cmd)"
                break
            }
        }
    } catch { }
}

if (-not $python) {
    Write-Host "  ERROR: No se encontro Python 3.9+. Descargalo de https://www.python.org"
    exit 1
}

# 2. Crear entorno virtual
$venvPath   = Join-Path $ScriptDir "venv"
$venvPython = Join-Path $venvPath "Scripts\python.exe"
$venvPip    = Join-Path $venvPath "Scripts\pip.exe"

if (Test-Path $venvPath) {
    Write-Host ""
    Write-Host "  El entorno virtual ya existe en: $venvPath"
    $resp = Read-Host "  Recrearlo desde cero? (s/N)"
    if ($resp -match "^[sS]$") {
        Write-Host "  Eliminando entorno anterior..."
        Remove-Item -Recurse -Force $venvPath
    } else {
        Write-Host "  Usando entorno existente."
    }
}

if (-not (Test-Path $venvPath)) {
    Write-Host ""
    Write-Host "  Creando entorno virtual en: $venvPath"
    & $python -m venv $venvPath
    Write-Host "  OK Entorno virtual creado."
}

# 3. Actualizar pip
Write-Host ""
Write-Host "  Actualizando pip..."
& $venvPython -m pip install --upgrade pip --quiet

# 4. Detectar GPU e instalar PyTorch
Write-Host ""
Write-Host "  Detectando GPU..."
$hasCuda = $false
try {
    & nvidia-smi 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $hasCuda = $true
        Write-Host "  OK GPU NVIDIA detectada - instalando PyTorch con CUDA 12.1"
    }
} catch { }

if ($hasCuda) {
    Write-Host "  Instalando PyTorch (CUDA)..."
    & $venvPip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121 --quiet
} else {
    Write-Host "  Sin GPU - instalando PyTorch (CPU)..."
    & $venvPip install torch torchaudio --quiet
}

# 5. Instalar resto de dependencias
Write-Host ""
Write-Host "  Instalando dependencias del proyecto..."
& $venvPip install -r (Join-Path $ScriptDir "requirements.txt") --quiet

# 6. Verificar instalacion
Write-Host ""
Write-Host "  Verificando instalacion..."
$check = & $venvPython -c "import whisperx; print('OK')" 2>&1
if ($check -match "OK") {
    Write-Host "  OK whisperx instalado correctamente."
} else {
    Write-Host "  ERROR al importar whisperx:"
    Write-Host "  $check"
    exit 1
}

# 7. Listo
Write-Host ""
Write-Host "============================================================"
Write-Host "  Instalacion completada."
Write-Host ""
Write-Host "  Para ejecutar el programa:"
Write-Host "    python transcriber.py"
Write-Host ""
Write-Host "  (Cualquier Python sirve - el script usara el venv solo)"
Write-Host "============================================================"
Write-Host ""
