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
# Se requiere Python 3.10 - 3.12 (whisperx/ctranslate2 no soportan 3.13+ todavia)
$python = $null
$pythonArgs = @()
foreach ($minor in @(12, 11, 10)) {
    try {
        $ver = & py "-3.$minor" --version 2>&1
        if ($LASTEXITCODE -eq 0 -and $ver -match "Python 3\.$minor") {
            $python = "py"
            $pythonArgs = @("-3.$minor")
            Write-Host "  OK $ver encontrado (py -3.$minor)"
            break
        }
    } catch { }
}

if (-not $python) {
    foreach ($cmd in @("python", "python3")) {
        try {
            $ver = & $cmd --version 2>&1
            if ($ver -match "Python 3\.(\d+)") {
                $minor = [int]$Matches[1]
                if ($minor -ge 10 -and $minor -le 12) {
                    $python = $cmd
                    Write-Host "  OK $ver encontrado ($cmd)"
                    break
                }
            }
        } catch { }
    }
}

if (-not $python) {
    Write-Host "  ERROR: No se encontro Python 3.10, 3.11 o 3.12."
    Write-Host "  Las versiones 3.13+ aun no son compatibles con whisperx/ctranslate2."
    Write-Host "  Descarga Python 3.12 de https://www.python.org/downloads/"
    exit 1
}

# 2. Crear entorno virtual
$venvPath   = Join-Path $ScriptDir ".venv"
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
    & $python @pythonArgs -m venv $venvPath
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
        Write-Host "  OK GPU NVIDIA detectada - instalando PyTorch con CUDA 12.8"
    }
} catch { }

if ($hasCuda) {
    Write-Host "  Instalando PyTorch (CUDA)..."
    & $venvPip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128 --quiet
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
Write-Host "    Interfaz grafica : doble clic en Transcriptor.bat  (o: python app.py)"
Write-Host "    Consola          : .\.venv\Scripts\Activate.ps1  y luego  python transcriber.py"
Write-Host "============================================================"
Write-Host ""
