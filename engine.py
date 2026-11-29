#!/usr/bin/env python3
"""
Motor de transcripción + identificación de hablantes
----------------------------------------------------
Lógica reutilizable (sin menús ni interfaz). La usan:
  - transcriber.py : interfaz de consola
  - app.py         : interfaz gráfica (pywebview)

Los imports pesados (whisperx, torch) son perezosos: importar este módulo es rápido.
"""

import os
import sys
import json
import time
import gc
import inspect
import threading
import subprocess
from pathlib import Path

# En Windows, sin esto cada subprocess (ffmpeg, nvidia-smi, where…) abre un CMD un instante
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _hidden(**kwargs):
    """kwargs para subprocess sin ventana de consola en Windows."""
    if os.name == "nt":
        kwargs = dict(kwargs)
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | _CREATE_NO_WINDOW
    return kwargs


# ─────────────────────────────────────────────────────────────────────────────
# Rutas
# ─────────────────────────────────────────────────────────────────────────────

APP_DIR = Path(__file__).resolve().parent

# Versión de la app (única fuente de verdad; el instalador la lee de aquí)
APP_VERSION = "0.6.0"

# Releases en GitHub: la app consulta la última y se actualiza sola
GITHUB_OWNER = "diegovergarabustamante-boop"
GITHUB_REPO = "Transcript"
GITHUB_RELEASES_API = (
    f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
)
GITHUB_RELEASES_PAGE = f"https://github.com/{GITHUB_OWNER}/{GITHUB_REPO}/releases"
SETUP_ASSET_PREFIX = "Transcriptor-Setup-"

# Instalación con el instalador (.exe):  <raíz>\python\python.exe  y  <raíz>\app\engine.py
INSTALL_ROOT = APP_DIR.parent
IS_INSTALLED = (INSTALL_ROOT / "python" / "python.exe").exists()

if os.environ.get("TRANSCRIBER_DATA_DIR"):
    DATA_DIR = Path(os.environ["TRANSCRIBER_DATA_DIR"])
elif IS_INSTALLED:
    # Config y token fuera de la carpeta del programa (sobreviven a actualizaciones)
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Transcriptor"
else:
    DATA_DIR = APP_DIR
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

TOKEN_FILE = DATA_DIR / ".hf_token"
CONFIG_FILE = DATA_DIR / ".transcriber_config.json"
TIMING_FILE = DATA_DIR / ".timing_stats.json"
THUMBS_DIR = DATA_DIR / "thumbs"
try:
    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass

# Fracción del tiempo total por etapa (audio → ASR → alinear → hablantes)
STAGE_FRAC_SPK = (0.05, 0.48, 0.12, 0.35)
STAGE_FRAC_NO_SPK = (0.06, 0.78, 0.16)
STAGE_LABELS = ("Audio", "Transcribir", "Alinear", "Hablantes")

# Segundos de proceso por segundo de audio (RTF) — arranque sin historial
# CUDA ≈ tiempo real × factor; CPU mucho más lento
_DEFAULT_RTF_CUDA = {
    "tiny": 0.06, "base": 0.10, "small": 0.18, "medium": 0.40,
    "large-v2": 0.70, "large-v3": 0.75,
}
_DEFAULT_RTF_CPU = {
    "tiny": 0.45, "base": 0.80, "small": 1.6, "medium": 4.0,
    "large-v2": 8.0, "large-v3": 9.0,
}

# FFmpeg descargado por la propia app (instalada) o puesto junto al proyecto (desarrollo)
FFMPEG_DIR = (INSTALL_ROOT if IS_INSTALLED else APP_DIR) / "ffmpeg"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
TORCH_VERSION = "2.8.0"
TORCH_INDEX_CUDA = "https://download.pytorch.org/whl/cu128"
TORCH_INDEX_CPU = "https://download.pytorch.org/whl/cpu"

# ─────────────────────────────────────────────────────────────────────────────
# Constantes
# ─────────────────────────────────────────────────────────────────────────────

AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}

MODELS = [
    ("tiny",     "Muy rápido  | Precisión básica    | ~1 GB RAM"),
    ("base",     "Rápido      | Precisión buena     | ~1 GB RAM"),
    ("small",    "Moderado    | Precisión muy buena | ~2 GB RAM  ← recomendado"),
    ("medium",   "Lento       | Precisión excelente | ~5 GB RAM"),
    ("large-v2", "Muy lento   | Precisión máxima    | ~10 GB RAM"),
    ("large-v3", "Muy lento   | Precisión máxima+   | ~10 GB RAM"),
]

LANGUAGES = [
    ("auto", "Detectar automáticamente"),
    ("es",   "Español"),
    ("en",   "Inglés"),
    ("pt",   "Portugués"),
    ("fr",   "Francés"),
    ("de",   "Alemán"),
    ("it",   "Italiano"),
    ("ja",   "Japonés"),
    ("zh",   "Chino"),
    ("ar",   "Árabe"),
    ("ru",   "Ruso"),
    ("otro", "Otro idioma (ingresar código manualmente)"),
]

FORMATS = [
    ("txt",  "TXT  — Texto legible agrupado por hablante"),
    ("json", "JSON — Datos estructurados con tiempos exactos"),
    ("srt",  "SRT  — Subtítulos estándar"),
]

EXT_MAP = {"txt": ".txt", "json": ".json", "srt": ".srt"}

# Modelos de HuggingFace cuyos términos hay que aceptar para identificar hablantes
GATED_MODELS = [
    "pyannote/speaker-diarization-community-1",
    "pyannote/speaker-diarization-3.1",
    "pyannote/segmentation-3.0",
]

TORCH_CUDA_CMD = (
    "pip install torch==2.8.0 torchaudio==2.8.0 "
    "--index-url https://download.pytorch.org/whl/cu128"
)


class CancelledError(Exception):
    """El usuario canceló la transcripción."""


# ─────────────────────────────────────────────────────────────────────────────
# Arranque: buscar un Python que tenga whisperx y ajustar el PATH
# ─────────────────────────────────────────────────────────────────────────────

def _candidate_pythons() -> list:
    """
    Devuelve ejecutables Python candidatos donde whisperx podría estar
    instalado (.venv del proyecto, conda, miniconda, anaconda, PATH...).
    """
    user = Path.home()
    candidates = []

    # 0. Entorno virtual del proyecto (creado por setup.ps1): tiene prioridad
    for venv_name in (".venv", "venv"):
        candidates.append(APP_DIR / venv_name / "Scripts" / "python.exe")  # Windows
        candidates.append(APP_DIR / venv_name / "bin" / "python")          # Linux/macOS

    # Bases de conda/miniconda/anaconda más comunes en Windows
    for base_name in ("miniconda3", "anaconda3", "miniforge3", "mambaforge"):
        base = user / base_name
        candidates.append(base / "python.exe")
        candidates.append(base / "envs" / "base" / "python.exe")
        envs_dir = base / "envs"
        if envs_dir.is_dir():
            for env in envs_dir.iterdir():
                candidates.append(env / "python.exe")

    # Python en AppData (instalaciones de usuario desde python.org)
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    for p in sorted((local / "Programs" / "Python").glob("Python3*/python.exe")):
        candidates.append(p)

    # Pythons en el PATH del sistema
    for cmd in ("python", "python3"):
        try:
            found = subprocess.run(
                ["where", cmd] if os.name == "nt" else ["which", cmd],
                capture_output=True, text=True, **_hidden()
            ).stdout.strip().splitlines()
            for f in found:
                candidates.append(Path(f.strip()))
        except Exception:
            pass

    # Eliminar duplicados manteniendo orden y quitar el actual
    seen, result = set(), []
    current = Path(sys.executable).resolve()
    for c in candidates:
        try:
            r = c.resolve()
        except Exception:
            continue
        if r in seen or r == current or not c.exists():
            continue
        seen.add(r)
        result.append(c)
    return result


def _has_whisperx(python_exe: Path) -> bool:
    """Devuelve True si ese Python puede importar whisperx."""
    try:
        result = subprocess.run(
            [str(python_exe), "-c", "import whisperx"],
            capture_output=True, timeout=30, **_hidden()
        )
        return result.returncode == 0
    except Exception:
        return False


def ensure_whisperx():
    """
    Si whisperx no está disponible en el Python actual busca otro que sí lo
    tenga y relanza el script con él.
    (En una instalación con el instalador no se busca: la app usa su propio Python.)
    """
    if IS_INSTALLED:
        return
    try:
        import whisperx  # noqa: F401
        return
    except ImportError:
        pass

    for candidate in _candidate_pythons():
        if _has_whisperx(candidate):
            os.execv(str(candidate), [str(candidate)] + sys.argv)

    if sys.version_info >= (3, 13):
        print(
            f"\n  AVISO: estás usando Python {sys.version_info.major}.{sys.version_info.minor}, "
            "que todavía no es compatible con whisperx/ctranslate2.\n"
            "  Instala Python 3.12 y ejecuta .\\setup.ps1 (crea el entorno .venv).\n"
        )


def refresh_windows_path():
    """
    Lee el PATH del registro de Windows e inyecta entradas nuevas (por ejemplo
    ffmpeg instalado con winget en la misma sesión). También añade un ffmpeg
    incluido junto a la aplicación (carpeta ffmpeg/bin o ffmpeg/).
    """
    if os.name == "nt":
        try:
            import winreg
            paths = set(os.environ.get("PATH", "").split(os.pathsep))
            for hive, subkey in [
                (winreg.HKEY_LOCAL_MACHINE,
                 r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                (winreg.HKEY_CURRENT_USER, r"Environment"),
            ]:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        value, _ = winreg.QueryValueEx(key, "PATH")
                        for p in value.split(os.pathsep):
                            paths.add(os.path.expandvars(p))
                except FileNotFoundError:
                    pass
            os.environ["PATH"] = os.pathsep.join(filter(None, paths))
        except Exception:
            pass

    # FFmpeg empaquetado/descargado por la aplicación tiene prioridad
    for sub in (FFMPEG_DIR / "bin", FFMPEG_DIR):
        if (sub / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")).exists():
            os.environ["PATH"] = str(sub) + os.pathsep + os.environ.get("PATH", "")
            break


def bootstrap():
    """Llamar una vez al inicio de cada programa (consola o GUI)."""
    ensure_whisperx()
    refresh_windows_path()


# ─────────────────────────────────────────────────────────────────────────────
# Configuración y token
# ─────────────────────────────────────────────────────────────────────────────

def default_media_folder() -> str:
    """Carpeta inicial donde buscar videos/audios: Videos del usuario."""
    videos = Path.home() / "Videos"
    return str(videos if videos.is_dir() else Path.home())


def default_output_folder() -> str:
    """Carpeta por defecto donde se guardan las transcripciones."""
    return str(Path.home() / "Documents" / "Transcripciones")


DEFAULT_CONFIG = {
    "model": "small",
    "language": None,
    "format": "txt",
    "min_speakers": None,
    "max_speakers": None,
    "input_folder": default_media_folder(),
    # "" o None = guardar junto al archivo original
    "output_folder": default_output_folder(),
}


def load_saved_token() -> str:
    if TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        return token if token.startswith("hf_") else ""
    return ""


def save_token(token: str):
    TOKEN_FILE.write_text(token.strip(), encoding="utf-8")
    if os.name != "nt":
        TOKEN_FILE.chmod(0o600)


def delete_token():
    if TOKEN_FILE.exists():
        TOKEN_FILE.unlink()


def mask_token(token) -> str:
    return (token[:6] + "..." + token[-4:]) if token else ""


def load_config() -> dict:
    """Carga la configuración guardada; usa defaults si no existe."""
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_FILE.exists():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            for key in DEFAULT_CONFIG:
                if key in saved:
                    cfg[key] = saved[key]
        except Exception:
            pass
    folder = Path(cfg["input_folder"] or "").expanduser() if cfg.get("input_folder") else None
    cfg["input_folder"] = str(folder.resolve()) if folder and folder.is_dir() else default_media_folder()
    cfg["output_folder"] = str(Path(cfg["output_folder"]).expanduser()) if cfg.get("output_folder") else ""
    cfg["hf_token"] = load_saved_token() or None
    return cfg


def output_dir_for(input_path: Path, config: dict) -> Path:
    """Carpeta donde se guarda la transcripción de `input_path`."""
    out = config.get("output_folder")
    return Path(out).expanduser() if out else input_path.parent


def unique_path(path: Path) -> Path:
    """Si `path` ya existe, devuelve 'nombre (2).ext', 'nombre (3).ext'... para no pisar trabajos anteriores."""
    if not path.exists():
        return path
    n = 2
    while True:
        cand = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not cand.exists():
            return cand
        n += 1


def list_media(folder, config: dict, limit: int = 400) -> list:
    """
    Lista los audios/videos de `folder` (sin subcarpetas), del más nuevo al más viejo.
    Cada item indica si ya existe una transcripción en la carpeta de salida.
    """
    folder = Path(folder)
    items = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return items
    for f in entries:
        try:
            if not f.is_file() or f.suffix.lower() not in AUDIO_EXTENSIONS | VIDEO_EXTENSIONS:
                continue
            st = f.stat()
        except OSError:
            continue
        out_dir = output_dir_for(f, config)
        transcript = find_transcript_path(f, config)
        items.append({
            "path": str(f),
            "name": f.name,
            "size_mb": round(st.st_size / 1_048_576, 1),
            "kind": "video" if f.suffix.lower() in VIDEO_EXTENSIONS else "audio",
            "mtime": st.st_mtime,
            "done": transcript is not None,
            "transcript_path": str(transcript) if transcript else None,
        })
    items.sort(key=lambda i: i["mtime"], reverse=True)
    return items[:limit]


def save_config(config: dict):
    """Persiste la configuración (sin el token, que tiene su propio archivo)."""
    to_save = {k: config.get(k, DEFAULT_CONFIG[k]) for k in DEFAULT_CONFIG}
    CONFIG_FILE.write_text(json.dumps(to_save, ensure_ascii=False, indent=2), encoding="utf-8")


# ─────────────────────────────────────────────────────────────────────────────
# Información del sistema
# ─────────────────────────────────────────────────────────────────────────────

_ffmpeg_ok_cache = None
_gpu_name_cache = None


def check_ffmpeg() -> bool:
    global _ffmpeg_ok_cache
    if _ffmpeg_ok_cache is not None:
        return _ffmpeg_ok_cache
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True, **_hidden())
        _ffmpeg_ok_cache = True
    except (subprocess.CalledProcessError, FileNotFoundError):
        _ffmpeg_ok_cache = False
    except Exception:
        _ffmpeg_ok_cache = False
    return _ffmpeg_ok_cache


def nvidia_gpu_name() -> str:
    """Nombre de la GPU NVIDIA (vía nvidia-smi) o '' si no hay."""
    global _gpu_name_cache
    if _gpu_name_cache is not None:
        return _gpu_name_cache
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=10, **_hidden(),
        )
        if r.returncode == 0:
            _gpu_name_cache = r.stdout.strip().splitlines()[0].strip()
            return _gpu_name_cache
    except Exception:
        pass
    _gpu_name_cache = ""
    return _gpu_name_cache


def nvidia_gpu_present() -> bool:
    return bool(nvidia_gpu_name())


def get_system_info() -> dict:
    """Resumen del entorno (importa torch: puede tardar unos segundos)."""
    info = {
        "python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "ffmpeg": check_ffmpeg(),
        "gpu_name": nvidia_gpu_name(),
        "whisperx": False,
        "torch": None,
        "cuda": False,
        "cuda_fix_cmd": None,
    }
    try:
        import whisperx  # noqa: F401
        info["whisperx"] = True
    except ImportError:
        pass
    try:
        import torch
        info["torch"] = torch.__version__
        info["cuda"] = bool(torch.cuda.is_available())
    except ImportError:
        pass
    if info["gpu_name"] and not info["cuda"]:
        info["cuda_fix_cmd"] = TORCH_CUDA_CMD
    return info


def verify_hf_token(token: str) -> dict:
    """
    Comprueba que el token sea válido y que la cuenta tenga acceso a los
    modelos de pyannote. Devuelve:
      {"valid": bool, "user": str|None, "models": {repo: bool}, "error": str|None}
    """
    out = {"valid": False, "user": None, "models": {}, "error": None}
    try:
        from huggingface_hub import HfApi
    except ImportError:
        out["error"] = "huggingface_hub no está instalado."
        return out

    api = HfApi()
    try:
        out["user"] = api.whoami(token=token).get("name")
        out["valid"] = True
    except Exception as exc:
        out["error"] = f"Token inválido o sin conexión ({type(exc).__name__})."
        return out

    for repo in GATED_MODELS:
        try:
            api.auth_check(repo_id=repo, token=token)
            out["models"][repo] = True
        except AttributeError:  # huggingface_hub antiguo sin auth_check
            try:
                from huggingface_hub import hf_hub_download
                hf_hub_download(repo, "config.yaml", token=token)
                out["models"][repo] = True
            except Exception:
                out["models"][repo] = False
        except Exception:
            out["models"][repo] = False
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Instalación del entorno (primer uso de la versión instalada)
# ─────────────────────────────────────────────────────────────────────────────

_NO_WINDOW = _CREATE_NO_WINDOW


def runtime_status() -> dict:
    """¿Están instaladas las piezas pesadas? (no las importa: es instantáneo)."""
    import importlib.util as iu
    st = {
        "whisperx": iu.find_spec("whisperx") is not None,
        "torch": iu.find_spec("torch") is not None,
        "ffmpeg": check_ffmpeg(),
    }
    st["ready"] = all(st.values())
    return st


def _python_console_exe() -> str:
    """python.exe (con consola) junto al intérprete actual: pythonw no sirve para capturar pip."""
    exe = Path(sys.executable)
    cand = exe.with_name("python.exe")
    return str(cand if cand.exists() else exe)


def _run_pip(args: list, info: dict, emit, cancel_event) -> None:
    """Ejecuta `pip install ...` y transmite su salida. Lanza RuntimeError si falla."""
    import re

    cmd = [_python_console_exe(), "-m", "pip", "install", "--no-input",
           "--disable-pip-version-check", "--progress-bar", "raw"] + args
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", creationflags=_NO_WINDOW,
    )
    tail, current, last_emit, last_pct = [], "", 0.0, -1.0
    try:
        for raw in proc.stdout:
            if cancel_event is not None and cancel_event.is_set():
                proc.terminate()
                raise CancelledError()
            line = raw.strip()
            if not line:
                continue
            m = re.match(r"Progress (\d+) of (\d+)", line)
            if m:
                done, total = int(m.group(1)), int(m.group(2))
                pct = done / total * 100 if total else None
                now = time.time()
                if pct is not None and (pct - last_pct >= 1.0 or now - last_emit >= 1.0 or pct >= 100):
                    last_pct, last_emit = pct, now
                    emit({**info, "pct": pct, "detail": current, "line": None})
                continue
            tail.append(line)
            tail[:] = tail[-25:]
            if line.startswith("Downloading "):
                current = line[len("Downloading "):]
                last_pct = -1.0
            emit({**info, "pct": None, "detail": current, "line": line})
        code = proc.wait()
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        raise
    if code != 0:
        raise RuntimeError("La instalación de componentes falló:\n" + "\n".join(tail[-12:]))


def _download_ffmpeg(info: dict, emit, cancel_event) -> None:
    """Descarga FFmpeg (build 'essentials') y extrae solo ffmpeg.exe a FFMPEG_DIR/bin."""
    import urllib.request
    import tempfile
    import zipfile

    req = urllib.request.Request(FFMPEG_URL, headers={"User-Agent": "Transcriptor/1.0"})
    fd, tmp_zip = tempfile.mkstemp(prefix="ffmpeg_", suffix=".zip")
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp_zip, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, last_emit = 0, 0.0
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last_emit >= 0.5:
                    last_emit = now
                    emit({**info, "pct": (done / total * 100) if total else None,
                          "detail": f"ffmpeg ({done / 1_048_576:.0f}"
                                    f"{' de ' + format(total / 1_048_576, '.0f') if total else ''} MB)",
                          "line": None})
        emit({**info, "pct": 100.0, "detail": "Extrayendo ffmpeg.exe…", "line": "Extrayendo ffmpeg.exe…"})
        dest = FFMPEG_DIR / "bin"
        dest.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(tmp_zip) as z:
            member = next((n for n in z.namelist() if n.lower().endswith("/bin/ffmpeg.exe")), None)
            if member is None:
                raise RuntimeError("El archivo descargado de FFmpeg no contiene ffmpeg.exe.")
            with z.open(member) as src, open(dest / "ffmpeg.exe", "wb") as dst:
                while True:
                    block = src.read(1024 * 1024)
                    if not block:
                        break
                    dst.write(block)
    finally:
        try:
            os.remove(tmp_zip)
        except OSError:
            pass
    refresh_windows_path()


def install_runtime(emit, cancel_event=None) -> dict:
    """
    Instala lo necesario para transcribir: PyTorch (CUDA o CPU según el equipo),
    whisperx y FFmpeg. `emit(info)` recibe:
      {step, steps_total, label, pct (None|0-100), detail, line (None|texto para el registro)}
    Devuelve {"cuda": bool}. Lanza RuntimeError / CancelledError.
    """
    st = runtime_status()
    steps = [
        ("Revisando tu equipo", True),
        ("Descargando PyTorch (el motor de inteligencia artificial)", not st["torch"]),
        ("Instalando el motor de transcripción", not st["whisperx"]),
        ("Descargando FFmpeg (lectura de audio y video)", not st["ffmpeg"]),
        ("Comprobando que todo funciona", True),
    ]
    total = len(steps)

    def info(i):
        return {"step": i, "steps_total": total, "label": steps[i][0]}

    def say(i, line, pct=None, detail=""):
        emit({**info(i), "pct": pct, "detail": detail, "line": line})

    # 0. Revisar el equipo
    gpu = nvidia_gpu_name()
    use_cuda = bool(gpu)
    say(0, f"GPU NVIDIA detectada: {gpu}. Se instalará PyTorch con CUDA." if gpu
        else "No se detectó GPU NVIDIA. Se instalará PyTorch para CPU (más lento).")

    # 1. PyTorch
    if steps[1][1]:
        index = TORCH_INDEX_CUDA if use_cuda else TORCH_INDEX_CPU
        say(1, f"Instalando PyTorch {TORCH_VERSION} ({'CUDA' if use_cuda else 'CPU'}). "
               "Es la descarga más grande (varios GB): puede tardar.")
        _run_pip([f"torch=={TORCH_VERSION}", f"torchaudio=={TORCH_VERSION}", "--index-url", index],
                 info(1), emit, cancel_event)
    else:
        say(1, "PyTorch ya está instalado.")

    # 2. whisperx y dependencias
    #    Importante: NO reinstalar torch/torchaudio desde PyPI (pisaría la build CUDA).
    if steps[2][1]:
        say(2, "Instalando whisperx, pyannote y dependencias…")
        req = APP_DIR / "requirements.txt"
        filtered = []
        for line in req.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            name = s.split("==")[0].split(">=")[0].split("<=")[0].split("<")[0].split(">")[0].split("[")[0].strip().lower()
            if name in ("torch", "torchaudio", "torchvision"):
                continue
            filtered.append(s)
        if not filtered:
            filtered = ["whisperx>=3.3,<4", "huggingface_hub"]
        import tempfile
        fd, tmp_req = tempfile.mkstemp(prefix="tr_req_", suffix=".txt")
        os.close(fd)
        try:
            Path(tmp_req).write_text("\n".join(filtered) + "\n", encoding="utf-8")
            _run_pip(["-r", tmp_req], info(2), emit, cancel_event)
        finally:
            try:
                os.remove(tmp_req)
            except OSError:
                pass
    else:
        say(2, "El motor de transcripción ya está instalado.")

    # 3. FFmpeg
    if steps[3][1]:
        say(3, "Descargando FFmpeg…")
        try:
            _download_ffmpeg(info(3), emit, cancel_event)
        except CancelledError:
            raise
        except RuntimeError:
            raise
        except Exception as exc:  # red caída, sin permisos, etc.
            raise RuntimeError(
                f"No se pudo descargar FFmpeg ({type(exc).__name__}: {exc}).\n"
                "Revisa tu conexión a internet, o instálalo manualmente con:  "
                "winget install --id Gyan.FFmpeg -e"
            ) from exc
    else:
        say(3, "FFmpeg ya está disponible.")

    # 4. Comprobación en un proceso nuevo (importa de verdad los paquetes recién instalados)
    say(4, "Comprobando la instalación (la primera vez puede tardar un minuto)…")
    r = subprocess.run(
        [_python_console_exe(), "-c",
         "import whisperx, torch; print('CUDA' if torch.cuda.is_available() else 'CPU')"],
        capture_output=True, text=True, creationflags=_NO_WINDOW, timeout=600,
    )
    if r.returncode != 0:
        raise RuntimeError("La instalación terminó pero no se pudo cargar whisperx:\n"
                           + (r.stderr or r.stdout)[-800:])
    cuda = "CUDA" in r.stdout
    say(4, "Todo listo. Aceleración por GPU: " + ("activada ✓" if cuda else "no disponible (se usará CPU)."),
        pct=100.0)
    return {"cuda": cuda}


# ─────────────────────────────────────────────────────────────────────────────
# Actualizaciones (GitHub Releases)
# ─────────────────────────────────────────────────────────────────────────────

def parse_version(v) -> tuple:
    """'0.2.0' / 'v0.2.0' → (0, 2, 0). Partes no numéricas cuentan como 0."""
    s = str(v or "").strip().lstrip("vV")
    parts = []
    for chunk in s.split("."):
        digits = "".join(c for c in chunk if c.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _pick_setup_asset(assets: list):
    """Elige el .exe del instalador en los assets del release."""
    cands = []
    for a in assets or []:
        name = (a.get("name") or "")
        url = a.get("browser_download_url") or ""
        if not name.lower().endswith(".exe") or not url:
            continue
        if "setup" in name.lower() or name.startswith(SETUP_ASSET_PREFIX):
            cands.append(a)
    if not cands:
        cands = [a for a in (assets or [])
                 if (a.get("name") or "").lower().endswith(".exe") and a.get("browser_download_url")]
    if not cands:
        return None
    for a in cands:
        if (a.get("name") or "").startswith(SETUP_ASSET_PREFIX):
            return a
    return cands[0]


def check_for_update(current: str = None) -> dict:
    """
    Consulta la última release en GitHub.
    Devuelve:
      {available, current, latest, notes, download_url, asset_name, html_url, size, error}
    """
    import urllib.request
    import urllib.error

    current = current or APP_VERSION
    out = {
        "available": False,
        "current": current,
        "latest": current,
        "notes": "",
        "download_url": None,
        "asset_name": None,
        "html_url": GITHUB_RELEASES_PAGE,
        "size": 0,
        "error": None,
    }
    req = urllib.request.Request(
        GITHUB_RELEASES_API,
        headers={
            "User-Agent": f"Transcriptor/{current}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            out["error"] = "Aún no hay releases publicadas en GitHub."
        else:
            out["error"] = f"GitHub respondió {exc.code}. Inténtalo más tarde."
        return out
    except Exception as exc:  # noqa: BLE001
        out["error"] = f"Sin conexión o GitHub no responde ({type(exc).__name__})."
        return out

    tag = (data.get("tag_name") or data.get("name") or "").strip()
    latest = tag.lstrip("vV") or current
    out["latest"] = latest
    out["notes"] = (data.get("body") or "").strip()[:4000]
    out["html_url"] = data.get("html_url") or GITHUB_RELEASES_PAGE

    if parse_version(latest) <= parse_version(current):
        return out

    asset = _pick_setup_asset(data.get("assets") or [])
    if not asset:
        out["error"] = (
            f"Hay una versión nueva ({latest}), pero el release no incluye el instalador .exe. "
            f"Descárgalo en {out['html_url']}"
        )
        out["available"] = True  # hay versión nueva, aunque sin asset automático
        return out

    out["available"] = True
    out["download_url"] = asset.get("browser_download_url")
    out["asset_name"] = asset.get("name")
    out["size"] = int(asset.get("size") or 0)
    return out


def download_update(url: str, dest: Path, emit=None, cancel_event=None) -> Path:
    """
    Descarga el instalador a `dest`. `emit` recibe
      {pct (None|0-100), detail, downloaded, total}.
    """
    import urllib.request

    def _emit(info):
        if emit:
            try:
                emit(info)
            except Exception:
                pass

    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": f"Transcriptor/{APP_VERSION}", "Accept": "application/octet-stream"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(partial, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done, last_emit = 0, 0.0
            _emit({"pct": 0.0 if total else None, "detail": "Descargando actualizador…",
                   "downloaded": 0, "total": total})
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise CancelledError()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                now = time.time()
                if now - last_emit >= 0.4 or (total and done >= total):
                    last_emit = now
                    pct = (done / total * 100) if total else None
                    mb = done / 1_048_576
                    detail = (f"{mb:.0f} de {total / 1_048_576:.0f} MB" if total
                              else f"{mb:.0f} MB")
                    _emit({"pct": pct, "detail": detail, "downloaded": done, "total": total})
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        partial.replace(dest)
        _emit({"pct": 100.0, "detail": "Descarga completa", "downloaded": dest.stat().st_size,
               "total": dest.stat().st_size})
        return dest
    except BaseException:
        try:
            if partial.exists():
                partial.unlink()
        except OSError:
            pass
        raise


def launch_updater(setup_path: Path, install_dir: Path = None) -> None:
    """
    Lanza el instalador. En una instalación real lo hace en silencio sobre la
    misma carpeta; en desarrollo abre el asistente normal. El llamador debe
    cerrar la app justo después.
    """
    setup_path = Path(setup_path)
    if not setup_path.is_file():
        raise RuntimeError(f"No se encontró el actualizador: {setup_path}")
    if IS_INSTALLED:
        dest = Path(install_dir or INSTALL_ROOT)
        # /SILENT = progreso mínimo; /CLOSEAPPLICATIONS cierra esta app si hace falta;
        # /DIR fija la misma carpeta; /NORESTART evita reinicios de Windows.
        args = [
            str(setup_path),
            "/SILENT",
            "/CLOSEAPPLICATIONS",
            "/NORESTART",
            f"/DIR={dest}",
            "/TASKS=",
        ]
    else:
        args = [str(setup_path)]
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, cwd=str(setup_path.parent), close_fds=True, **kwargs)


def apply_update(download_url: str, emit=None, cancel_event=None) -> dict:
    """
    Descarga el instalador a una carpeta temporal y lo lanza.
    Devuelve {"setup_path": str}. El llamador debe cerrar la ventana.
    """
    import tempfile

    if not download_url:
        raise RuntimeError("No hay URL de descarga para la actualización.")
    name = download_url.rstrip("/").split("/")[-1] or "Transcriptor-Setup.exe"
    if not name.lower().endswith(".exe"):
        name = SETUP_ASSET_PREFIX + APP_VERSION + ".exe"
    tmp_dir = Path(tempfile.gettempdir()) / "TranscriptorUpdate"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    dest = tmp_dir / name
    download_update(download_url, dest, emit=emit, cancel_event=cancel_event)
    if cancel_event is not None and cancel_event.is_set():
        raise CancelledError()
    launch_updater(dest, INSTALL_ROOT if IS_INSTALLED else None)
    return {"setup_path": str(dest)}


# ─────────────────────────────────────────────────────────────────────────────
# FFmpeg — extracción de audio
# ─────────────────────────────────────────────────────────────────────────────

def extract_audio(input_path: str, output_path: str) -> str:
    cmd = ["ffmpeg", "-i", input_path, "-ar", "16000", "-ac", "1", "-vn", "-y", output_path]
    result = subprocess.run(cmd, capture_output=True, text=True, **_hidden())
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg no pudo procesar '{input_path}'.\n{result.stderr}")
    return output_path


# ─────────────────────────────────────────────────────────────────────────────
# Progreso
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _cache_dirs() -> list:
    """Carpetas donde se descargan los modelos (HuggingFace y torch hub)."""
    dirs = []
    try:
        from huggingface_hub import constants
        dirs.append(Path(constants.HF_HUB_CACHE))
    except Exception:
        dirs.append(Path.home() / ".cache" / "huggingface" / "hub")
    dirs.append(Path(os.environ.get("TORCH_HOME") or (Path.home() / ".cache" / "torch")) / "hub")
    return dirs


def _dir_size(path: Path) -> int:
    total = 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        total += _dir_size(Path(e.path))
                    elif e.is_file(follow_symlinks=False):
                        total += e.stat(follow_symlinks=False).st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _models_cache_bytes() -> int:
    return sum(_dir_size(d) for d in _cache_dirs())


def fmt_eta(seconds) -> str:
    if seconds is None:
        return ""
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60:02d} s"
    return f"{seconds // 3600} h {(seconds % 3600) // 60:02d} min"


def probe_duration_seconds(path) -> float | None:
    """Duración del medio en segundos (ffprobe o ffmpeg). None si no se pudo."""
    path = str(path)
    kwargs = _hidden(capture_output=True, text=True, timeout=60)
    # 1) ffprobe
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            **kwargs,
        )
        if r.returncode == 0:
            val = float((r.stdout or "").strip().splitlines()[0])
            if val > 0:
                return val
    except Exception:
        pass
    # 2) ffmpeg -i (la duración sale por stderr)
    try:
        import re
        r = subprocess.run(["ffmpeg", "-i", path], **kwargs)
        m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", r.stderr or "")
        if m:
            return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    except Exception:
        pass
    return None


def _torch_cuda_available() -> bool:
    try:
        import torch
        return bool(torch.cuda.is_available())
    except Exception:
        return False


def _load_timing_stats() -> dict:
    if not TIMING_FILE.exists():
        return {}
    try:
        return json.loads(TIMING_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_timing_stats(stats: dict):
    try:
        TIMING_FILE.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    except OSError:
        pass


def _timing_key(model: str, cuda: bool, has_speakers: bool) -> str:
    return f"{'cuda' if cuda else 'cpu'}|{model}|{'spk' if has_speakers else 'nospk'}"


def _default_rtf(model: str, cuda: bool) -> float:
    table = _DEFAULT_RTF_CUDA if cuda else _DEFAULT_RTF_CPU
    return table.get(model, table.get("small", 0.2 if cuda else 1.6))


def estimate_job(path, config: dict, cuda: bool = None) -> dict:
    """
    Estimación previa de tiempos por etapa y total.
    Devuelve:
      {audio_seconds, total_seconds, stages:[{index,label,seconds}], device,
       has_speakers, from_history, path, name}
    """
    path = Path(path)
    if cuda is None:
        cuda = _torch_cuda_available() or bool(nvidia_gpu_name())
        # Si hay GPU pero torch solo CPU, nvidia_gpu_name es True y cuda torch False:
        # preferir la realidad de torch si ya está instalado
        try:
            import torch
            cuda = bool(torch.cuda.is_available())
        except Exception:
            pass

    has_spk = bool(config.get("hf_token"))
    model = config.get("model") or "small"
    fracs = STAGE_FRAC_SPK if has_spk else STAGE_FRAC_NO_SPK
    labels = STAGE_LABELS if has_spk else STAGE_LABELS[:3]

    audio_s = probe_duration_seconds(path)
    if audio_s is None or audio_s <= 0:
        # Fallback grosero por tamaño (vídeo ~3 MB/min, audio ~1 MB/min)
        try:
            mb = path.stat().st_size / 1_048_576
        except OSError:
            mb = 50
        audio_s = max(30.0, mb * (20 if path.suffix.lower() in VIDEO_EXTENSIONS else 60))

    key = _timing_key(model, cuda, has_spk)
    stats = _load_timing_stats().get(key) or {}
    from_history = bool(stats.get("n"))
    rtf = float(stats["rtf"]) if from_history else _default_rtf(model, cuda)
    # Overhead fijo: cargar modelos la 1.ª vez / entre archivos
    overhead = 25.0 if cuda else 40.0
    if from_history and stats.get("n", 0) >= 2:
        overhead = 12.0 if cuda else 20.0

    total = overhead + audio_s * rtf
    stages = []
    for i, (lab, frac) in enumerate(zip(labels, fracs)):
        stages.append({"index": i, "label": lab, "seconds": max(3.0, total * frac)})
    # Renormalizar por si el redondeo se desvía
    ssum = sum(s["seconds"] for s in stages) or 1.0
    for s in stages:
        s["seconds"] = s["seconds"] / ssum * total

    return {
        "path": str(path),
        "name": path.name,
        "audio_seconds": round(audio_s, 1),
        "total_seconds": round(total, 1),
        "stages": stages,
        "device": "cuda" if cuda else "cpu",
        "has_speakers": has_spk,
        "from_history": from_history,
        "model": model,
    }


def estimate_batch(paths: list, config: dict, cuda: bool = None) -> dict:
    """Suma estimaciones de varios archivos (cola secuencial)."""
    if cuda is None:
        try:
            import torch
            cuda = bool(torch.cuda.is_available())
        except Exception:
            cuda = bool(nvidia_gpu_name())
    items = [estimate_job(p, config, cuda=cuda) for p in paths]
    return {
        "items": items,
        "total_seconds": round(sum(i["total_seconds"] for i in items), 1),
        "count": len(items),
        "device": "cuda" if cuda else "cpu",
    }


def record_job_timing(config: dict, cuda: bool, audio_seconds: float, elapsed: float):
    """Actualiza el RTF medio observado para mejorar próximas estimaciones."""
    if not audio_seconds or audio_seconds < 5 or elapsed < 5:
        return
    # Quitar ~overhead del RTF para no sesgar
    overhead = 15.0
    work = max(elapsed - overhead, elapsed * 0.7)
    rtf = work / audio_seconds
    # Acotar valores absurdos
    lo, hi = (0.02, 3.0) if cuda else (0.1, 20.0)
    rtf = max(lo, min(hi, rtf))
    key = _timing_key(config.get("model") or "small", cuda, bool(config.get("hf_token")))
    stats = _load_timing_stats()
    prev = stats.get(key) or {"rtf": rtf, "n": 0}
    n = int(prev.get("n") or 0)
    blended = (float(prev.get("rtf") or rtf) * n + rtf) / (n + 1)
    stats[key] = {"rtf": round(blended, 4), "n": n + 1, "last_elapsed": round(elapsed, 1),
                  "last_audio": round(audio_seconds, 1)}
    _save_timing_stats(stats)


def describe_progress(info: dict) -> str:
    """Frase descriptiva del estado actual (la usan la consola y la interfaz)."""
    parts = [info["stage"]]
    if info["pct"] is not None:
        parts.append(f"{info['pct']:.0f}%")
    else:
        parts.append("trabajando…")
    eta = info.get("eta_stage") if info.get("eta_stage") is not None else info.get("eta")
    if eta is not None:
        parts.append(f"faltan ~{fmt_eta(eta)}")
    if info.get("eta_job") is not None:
        parts.append(f"archivo ~{fmt_eta(info['eta_job'])}")
    if info.get("download_mb"):
        parts.append(f"descargados {info['download_mb']:.0f} MB de modelos")
    parts.append(f"{_fmt_clock(info['stage_elapsed'])} en esta etapa")
    return " · ".join(parts)


def console_emit(info: dict):
    """Emisor por defecto: una línea de texto por evento."""
    print(f"         [{_fmt_clock(info['elapsed'])}] {describe_progress(info)}", flush=True)


class ProgressReporter:
    """
    Informa el avance mediante `emit(info)` cada `interval` segundos y cada vez
    que cambia de etapa. Corre en un hilo aparte, así sigue avisando aunque la
    etapa sea larga (sirve para comprobar que el proceso no está colgado).

    `info` incluye eta_stage / eta_job si hay un plan de estimación.

    También permite cancelar: si `cancel_event` se activa, el siguiente
    `update()` / `stage()` lanza CancelledError y detiene el trabajo.
    """

    def __init__(self, emit=console_emit, interval: float = 15.0, cancel_event=None, plan: dict = None):
        self.emit = emit
        self.interval = interval
        self.cancel_event = cancel_event
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._t0 = time.time()
        self._stage = ""
        self._stage_index = 0
        self._stage_total = 3
        self._stage_t0 = self._t0
        self._pct = None
        self._cache0 = 0          # tamaño de la caché de modelos al empezar la etapa
        self._plan = plan or {}
        self._stage_budgets = {
            int(s["index"]): float(s["seconds"])
            for s in (self._plan.get("stages") or [])
        }
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def set_plan(self, plan: dict):
        with self._lock:
            self._plan = plan or {}
            self._stage_budgets = {
                int(s["index"]): float(s["seconds"])
                for s in (self._plan.get("stages") or [])
            }

    def _check_cancel(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise CancelledError()

    def stage(self, name: str, index: int = 0, total: int = 3):
        self._check_cancel()
        base = _models_cache_bytes() if name.startswith("Cargando") else 0
        with self._lock:
            self._stage, self._stage_index, self._stage_total = name, index, total
            self._stage_t0 = time.time()
            self._pct = None
            self._cache0 = base
        self._emit()

    def update(self, pct: float):
        """Callback de progreso de whisperx (0-100)."""
        self._check_cancel()
        with self._lock:
            self._pct = max(0.0, min(100.0, float(pct)))

    def finish_stage(self):
        with self._lock:
            self._pct = 100.0
        self._emit()

    def _etas(self, stage_index: int, stage_elapsed: float, pct) -> tuple:
        """(eta_stage, eta_job) en segundos."""
        budget = self._stage_budgets.get(stage_index)
        eta_from_pct = None
        if pct is not None and 3.0 <= pct < 100.0:
            eta_from_pct = stage_elapsed * (100.0 - pct) / pct

        if eta_from_pct is not None and budget is not None:
            # Mezcla: el % manda cuando hay avance claro
            w = min(1.0, (pct - 3.0) / 40.0)
            eta_stage = (1 - w) * max(0.0, budget - stage_elapsed) + w * eta_from_pct
        elif eta_from_pct is not None:
            eta_stage = eta_from_pct
        elif budget is not None:
            eta_stage = max(0.0, budget - stage_elapsed)
            # Si ya nos pasamos del presupuesto, no fingir 0: dar un colchón
            if stage_elapsed > budget:
                eta_stage = max(8.0, stage_elapsed * 0.15)
        else:
            eta_stage = None

        future = sum(
            sec for idx, sec in self._stage_budgets.items() if idx > stage_index
        )
        eta_job = (eta_stage if eta_stage is not None else 0.0) + future
        if eta_stage is None and not self._stage_budgets:
            eta_job = None
        return eta_stage, eta_job

    def snapshot(self) -> dict:
        with self._lock:
            now = time.time()
            stage_elapsed = now - self._stage_t0
            pct = self._pct
            stage, cache0 = self._stage, self._cache0
            idx = self._stage_index
            eta_stage, eta_job = self._etas(idx, stage_elapsed, pct)
            plan_total = self._plan.get("total_seconds")
            info = {
                "stage": stage,
                "stage_index": idx,
                "stage_total": self._stage_total,
                "pct": pct,
                "elapsed": now - self._t0,
                "stage_elapsed": stage_elapsed,
                "eta": eta_stage,           # compat
                "eta_stage": eta_stage,
                "eta_job": eta_job,
                "plan_total": plan_total,
                "audio_seconds": self._plan.get("audio_seconds"),
                "stage_budget": self._stage_budgets.get(idx),
                "download_mb": None,
            }
        # Mientras se cargan modelos, mostrar cuánto se ha descargado (fuera del lock)
        if stage.startswith("Cargando") and cache0 is not None:
            grown = _models_cache_bytes() - cache0
            if grown > 512 * 1024:
                info["download_mb"] = grown / 1_048_576
        return info

    def _emit(self):
        if not self._stage:  # todavía no empezó ninguna etapa
            return
        try:
            self.emit(self.snapshot())
        except Exception:
            pass

    def _run(self):
        while not self._stop.wait(self.interval):
            self._emit()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=1)


def _with_progress(func, reporter: ProgressReporter) -> dict:
    """kwargs con progress_callback si la función de whisperx lo soporta."""
    try:
        if "progress_callback" in inspect.signature(func).parameters:
            return {"progress_callback": reporter.update}
    except (TypeError, ValueError):
        pass
    return {}


# ─────────────────────────────────────────────────────────────────────────────
# Transcripción + diarización
# ─────────────────────────────────────────────────────────────────────────────

def explain_diarization_error(exc: Exception) -> str:
    """Mensaje claro cuando falla la identificación de hablantes."""
    msg = str(exc)
    if "gated" in msg.lower() or "403" in msg or "401" in msg:
        return (
            "La identificación de hablantes falló: HuggingFace rechazó el acceso al modelo.\n"
            "Tu token parece válido, pero tu cuenta aún no aceptó los términos de uso.\n"
            "Inicia sesión en HuggingFace y pulsa 'Agree and access repository' en:\n"
            + "\n".join(f"  • https://huggingface.co/{m}" for m in GATED_MODELS)
            + "\nSi usas un token 'fine-grained', activa 'Read access to contents of all "
            "public gated repos you can access'. Luego vuelve a ejecutar."
        )
    return f"La identificación de hablantes falló: {type(exc).__name__}: {msg[:300]}"


def _free_memory(torch):
    gc.collect()
    try:
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def transcribe_and_diarize(audio_path: str, config: dict,
                           reporter: ProgressReporter, log=print) -> dict:
    """Transcribe, alinea y (si hay token) identifica hablantes. Devuelve el resultado de whisperx."""
    try:
        import whisperx
        import torch
    except ImportError as exc:
        raise RuntimeError(
            "whisperx no está instalado en este entorno Python.\n"
            f"Python en uso: {sys.executable}\n"
            f"Solución: {sys.executable} -m pip install -r requirements.txt"
        ) from exc

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    model_size = config["model"]
    language = config.get("language")
    hf_token = config.get("hf_token")

    if device == "cpu" and nvidia_gpu_present():
        log("⚠ Se detectó una GPU NVIDIA, pero PyTorch está instalado SOLO para CPU "
            f"(versión {torch.__version__}). Será mucho más lento.")
        log(f"  Para usar la GPU: {TORCH_CUDA_CMD}")

    log(f"Dispositivo: {device.upper()}  |  Modelo Whisper: {model_size}  |  "
        f"Idioma: {language or 'auto-detección'}")

    # ── 1. Transcripción ────────────────────────────────────────────────────
    def run_asr(asr_device, asr_compute):
        reporter.stage("Cargando modelo Whisper (la primera vez se descarga)", 1)
        log(f"Cargando el modelo Whisper '{model_size}' en {asr_device.upper()}…")
        t = time.time()
        model = whisperx.load_model(model_size, asr_device, compute_type=asr_compute,
                                    language=language)
        log(f"Modelo Whisper listo ({time.time() - t:.0f} s).")
        reporter.stage("Leyendo audio", 1)
        audio = whisperx.load_audio(audio_path)
        minutes = len(audio) / 16000 / 60
        log(f"Audio listo: {minutes:.1f} min de duración. Empezando a transcribir…")
        reporter.stage("Transcribiendo", 1)
        t = time.time()
        res = model.transcribe(audio, batch_size=8,
                               **_with_progress(model.transcribe, reporter))
        log(f"Transcripción terminada en {fmt_eta(time.time() - t)}.")
        del model
        return audio, res

    try:
        audio, result = run_asr(device, compute_type)
    except CancelledError:
        raise
    except Exception as exc:
        if device != "cuda":
            raise
        log(f"⚠ Whisper no pudo usar la GPU ({type(exc).__name__}: {str(exc)[:150]}). "
            "Reintentando en CPU...")
        _free_memory(torch)
        audio, result = run_asr("cpu", "int8")
    reporter.finish_stage()
    _free_memory(torch)

    detected_lang = result.get("language", "desconocido")
    n_words = sum(len(s.get("text", "").split()) for s in result.get("segments", []))
    log(f"Idioma detectado: {detected_lang}  |  {len(result.get('segments', []))} segmentos, "
        f"~{n_words} palabras.")

    # ── 2. Alineación de timestamps ──────────────────────────────────────────
    try:
        reporter.stage("Cargando modelo de alineación (la primera vez se descarga)", 2)
        log(f"Cargando el modelo de alineación para '{detected_lang}'…")
        model_a, metadata = whisperx.load_align_model(language_code=detected_lang, device=device)
        reporter.stage("Alineando timestamps por palabra", 2)
        log("Ajustando el tiempo exacto de cada palabra…")
        try:  # whisperx.align es un wrapper sin firma; la función real está en .alignment
            from whisperx.alignment import align as align_fn
        except ImportError:
            align_fn = whisperx.align
        result = align_fn(
            result["segments"], model_a, metadata, audio, device,
            return_char_alignments=False,
            **_with_progress(align_fn, reporter),
        )
        del model_a
        reporter.finish_stage()
    except CancelledError:
        raise
    except Exception as exc:
        log(f"Advertencia: alineación omitida ({exc})")
    _free_memory(torch)

    # ── 3. Identificación de hablantes ───────────────────────────────────────
    if hf_token:
        try:
            diarize_kwargs = {}
            if config.get("min_speakers"):
                diarize_kwargs["min_speakers"] = config["min_speakers"]
            if config.get("max_speakers"):
                diarize_kwargs["max_speakers"] = config["max_speakers"]

            reporter.stage("Cargando modelo de hablantes (la primera vez se descarga)", 3)
            log("Cargando el modelo de identificación de hablantes (pyannote)…")
            # whisperx recientes: whisperx.diarize.DiarizationPipeline(token=...)
            # whisperx antiguos: whisperx.DiarizationPipeline(use_auth_token=...)
            try:
                from whisperx.diarize import DiarizationPipeline
            except ImportError:
                DiarizationPipeline = whisperx.DiarizationPipeline
            try:
                diarize_model = DiarizationPipeline(token=hf_token, device=device)
            except TypeError:
                diarize_model = DiarizationPipeline(use_auth_token=hf_token, device=device)

            reporter.stage("Identificando hablantes", 3)
            log("Analizando las voces para separar a los hablantes…")
            diarize_segments = diarize_model(
                audio, **diarize_kwargs, **_with_progress(diarize_model.__call__, reporter)
            )
            reporter.finish_stage()
            result = whisperx.assign_word_speakers(diarize_segments, result)

            speakers = {s.get("speaker") for s in result.get("segments", []) if s.get("speaker")}
            if speakers:
                talk = {}
                for s in result.get("segments", []):
                    if s.get("speaker"):
                        talk[s["speaker"]] = talk.get(s["speaker"], 0.0) + max(
                            0.0, s.get("end", 0.0) - s.get("start", 0.0))
                total_talk = sum(talk.values()) or 1.0
                resumen = ", ".join(f"{k} {v / total_talk * 100:.0f}%" for k, v in sorted(talk.items()))
                log(f"Hablantes detectados: {len(speakers)} — tiempo de habla: {resumen}")
            else:
                log("Advertencia: no se asignó ningún hablante a los segmentos.")
        except CancelledError:
            raise
        except Exception as exc:
            log("✗ " + explain_diarization_error(exc))
            log("(La transcripción se guardará igualmente, con un único hablante.)")
    else:
        log("Sin token → identificación de hablantes omitida.")

    return result


# ─────────────────────────────────────────────────────────────────────────────
# Formateo de salida
# ─────────────────────────────────────────────────────────────────────────────

def _fmt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def _srt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def group_segments(segments: list) -> list:
    """Une segmentos consecutivos del mismo hablante: [{speaker, start, text}]."""
    groups = []
    for seg in segments:
        txt = seg.get("text", "").strip()
        if not txt:
            continue
        spk = seg.get("speaker")
        if groups and groups[-1]["speaker"] == spk:
            groups[-1]["text"] += " " + txt
        else:
            groups.append({"speaker": spk, "start": seg.get("start", 0.0), "text": txt})
    return groups


def format_txt(segments: list) -> str:
    lines = [
        f"[{_fmt_time(g['start'])}] {g['speaker'] or 'HABLANTE'}: {g['text']}"
        for g in group_segments(segments)
    ]
    return "\n\n".join(lines) if lines else "(sin transcripción)"


def format_json(segments: list) -> str:
    out = [
        {
            "speaker": seg.get("speaker", "DESCONOCIDO"),
            "start": round(seg.get("start", 0.0), 2),
            "end": round(seg.get("end", 0.0), 2),
            "text": seg.get("text", "").strip(),
        }
        for seg in segments
    ]
    return json.dumps(out, ensure_ascii=False, indent=2)


def format_srt(segments: list) -> str:
    lines = []
    for i, seg in enumerate(segments, start=1):
        txt = seg.get("text", "").strip()
        if not txt:
            continue
        spk = seg.get("speaker")
        label = f"[{spk}] " if spk else ""
        lines.append(
            f"{i}\n{_srt_time(seg.get('start', 0))}"
            f" --> {_srt_time(seg.get('end', 0))}\n{label}{txt}\n"
        )
    return "\n".join(lines)


def format_output(segments: list, fmt: str) -> str:
    if fmt == "json":
        return format_json(segments)
    if fmt == "srt":
        return format_srt(segments)
    return format_txt(segments)


def find_transcript_path(media_path, config: dict):
    """Ruta del archivo de transcripción más reciente para este medio, o None."""
    media_path = Path(media_path)
    out_dir = output_dir_for(media_path, config)
    cands = []
    for ext in EXT_MAP.values():
        p = out_dir / (media_path.stem + ext)
        if p.is_file():
            cands.append(p)
        # También versiones "nombre (2).ext" etc.
        for extra in out_dir.glob(media_path.stem + " (*)" + ext):
            if extra.is_file():
                cands.append(extra)
    if not cands:
        return None
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0]


def format_of_path(path) -> str:
    ext = Path(path).suffix.lower()
    for fmt, e in EXT_MAP.items():
        if e == ext:
            return fmt
    return "txt"


def file_url(path) -> str:
    """file:///… usable en <video>/<audio> dentro de pywebview."""
    return Path(path).resolve().as_uri()


def _preview_cache_key(path: Path) -> str:
    import hashlib
    st = path.stat()
    raw = f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8", errors="replace")
    return hashlib.sha1(raw).hexdigest()[:22]


def _load_preview_meta(key: str) -> dict:
    meta = THUMBS_DIR / f"{key}.json"
    if not meta.is_file():
        return {}
    try:
        return json.loads(meta.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_preview_meta(key: str, data: dict):
    try:
        THUMBS_DIR.mkdir(parents=True, exist_ok=True)
        (THUMBS_DIR / f"{key}.json").write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


def extract_video_thumbnail(path, dest: Path, seek_seconds: float = 1.0) -> bool:
    """Genera un JPG pequeño del fotograma. Devuelve True si salió bien."""
    path = Path(path)
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    seek = max(0.0, float(seek_seconds or 0))
    kwargs = _hidden(capture_output=True, timeout=45)
    # -ss antes de -i: más rápido; scale a ancho ~180px
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-ss", f"{seek:.2f}", "-i", str(path),
        "-frames:v", "1",
        "-vf", "scale=180:-2",
        "-q:v", "4",
        str(dest),
    ]
    try:
        r = subprocess.run(cmd, **kwargs)
        if r.returncode == 0 and dest.is_file() and dest.stat().st_size > 0:
            return True
    except Exception:
        pass
    # Reintento desde el inicio (videos muy cortos)
    if seek > 0:
        try:
            cmd[cmd.index("-ss") + 1] = "0"
            r = subprocess.run(cmd, **kwargs)
            return r.returncode == 0 and dest.is_file() and dest.stat().st_size > 0
        except Exception:
            pass
    return False


def media_preview(path) -> dict:
    """
    Duración + miniatura (solo video). Usa caché en DATA_DIR/thumbs.
    {path, kind, duration, duration_label, thumb_url, error}
    """
    path = Path(path)
    out = {
        "path": str(path),
        "kind": "video" if path.suffix.lower() in VIDEO_EXTENSIONS else "audio",
        "duration": None,
        "duration_label": None,
        "thumb_url": None,
        "error": None,
    }
    if not path.is_file():
        out["error"] = "Archivo no encontrado"
        return out
    try:
        key = _preview_cache_key(path)
    except OSError as exc:
        out["error"] = str(exc)
        return out

    meta = _load_preview_meta(key)
    duration = meta.get("duration")
    if duration is None:
        duration = probe_duration_seconds(path)
        if duration is not None:
            meta["duration"] = round(float(duration), 2)
            _save_preview_meta(key, meta)
    if duration is not None:
        out["duration"] = float(duration)
        sec = int(round(float(duration)))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        out["duration_label"] = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    if out["kind"] == "video":
        thumb = THUMBS_DIR / f"{key}.jpg"
        if not thumb.is_file():
            seek = 1.0
            if duration and duration > 6:
                seek = min(duration * 0.12, 30.0)
            elif duration and duration < 2:
                seek = 0.0
            if not extract_video_thumbnail(path, thumb, seek):
                out["error"] = out["error"] or "No se pudo generar la miniatura"
        if thumb.is_file():
            # data: URL — WebView2 suele bloquear file:// para <img> desde la UI
            try:
                import base64
                raw = thumb.read_bytes()
                if raw:
                    out["thumb_url"] = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
            except OSError:
                out["error"] = out["error"] or "No se pudo leer la miniatura"
    return out


def apply_speaker_map(segments: list, mapping: dict) -> list:
    """Sustituye speaker según mapping {viejo: nuevo}. Vacío/igual se ignora."""
    if not mapping:
        return [dict(s) for s in segments]
    clean = {str(k): str(v).strip() for k, v in mapping.items() if str(v).strip()}
    out = []
    for seg in segments:
        s = dict(seg)
        spk = s.get("speaker")
        if spk is not None and str(spk) in clean:
            s["speaker"] = clean[str(spk)]
        out.append(s)
    return out


def _parse_clock(text: str) -> float:
    parts = [float(x) for x in text.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return float(parts[0]) if parts else 0.0


def parse_transcript_file(path) -> dict:
    """
    Lee un .txt / .json / .srt generado por la app.
    Devuelve {segments, groups, speakers, format, output_path}.
    """
    import re

    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"No se encontró la transcripción: {path}")
    fmt = format_of_path(path)
    text = path.read_text(encoding="utf-8")
    segments = []

    if fmt == "json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("JSON de transcripción inválido.")
        for item in data:
            segments.append({
                "speaker": item.get("speaker"),
                "start": float(item.get("start") or 0),
                "end": float(item.get("end") or item.get("start") or 0),
                "text": (item.get("text") or "").strip(),
            })
    elif fmt == "srt":
        blocks = re.split(r"\n\s*\n", text.strip())
        for block in blocks:
            lines = [ln for ln in block.splitlines() if ln.strip()]
            if len(lines) < 2:
                continue
            # Puede haber número de índice en la 1.ª línea
            if "-->" in lines[0]:
                timing, body = lines[0], lines[1:]
            elif len(lines) >= 3 and "-->" in lines[1]:
                timing, body = lines[1], lines[2:]
            else:
                continue
            m = re.match(
                r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})",
                timing.strip(),
            )
            if not m:
                continue
            start = _parse_clock(m.group(1).replace(",", "."))
            end = _parse_clock(m.group(2).replace(",", "."))
            body_txt = " ".join(body).strip()
            spk = None
            sm = re.match(r"^\[([^\]]+)\]\s*(.*)$", body_txt)
            if sm:
                spk, body_txt = sm.group(1), sm.group(2)
            segments.append({"speaker": spk, "start": start, "end": end, "text": body_txt})
    else:  # txt
        for m in re.finditer(
            r"\[(\d{1,2}:\d{2}(?::\d{2})?)\]\s*([^:\n]+?):\s*(.+?)(?=\n\s*\n|\Z)",
            text, re.DOTALL,
        ):
            start = _parse_clock(m.group(1))
            spk = m.group(2).strip()
            body = re.sub(r"\s+", " ", m.group(3)).strip()
            segments.append({
                "speaker": None if spk.upper() in ("HABLANTE", "DESCONOCIDO") else spk,
                "start": start,
                "end": start,
                "text": body,
            })

    groups = group_segments(segments)
    speakers = sorted({s.get("speaker") for s in segments if s.get("speaker")})
    return {
        "segments": segments,
        "groups": groups,
        "speakers": speakers,
        "format": fmt,
        "output_path": str(path),
    }


def save_transcript(path, segments: list, fmt: str = None) -> str:
    """Reescribe el archivo de salida con los segmentos (p. ej. tras renombrar)."""
    path = Path(path)
    fmt = fmt or format_of_path(path)
    content = format_output(segments, fmt)
    path.write_text(content, encoding="utf-8")
    return str(path)


def load_result_for_media(media_path, config: dict) -> dict:
    """
    Empaqueta media + transcripción para el visor de la app.
    Lanza FileNotFoundError / ValueError si no hay transcripción usable.
    """
    media_path = Path(media_path)
    if not media_path.is_file():
        raise FileNotFoundError(f"No se encontró el archivo: {media_path}")
    tpath = find_transcript_path(media_path, config)
    if not tpath:
        raise FileNotFoundError("Este archivo aún no tiene transcripción.")
    data = parse_transcript_file(tpath)
    kind = "video" if media_path.suffix.lower() in VIDEO_EXTENSIONS else "audio"
    return {
        "ok": True,
        "path": str(media_path),
        "name": media_path.name,
        "kind": kind,
        "media_url": file_url(media_path),
        "output_path": data["output_path"],
        "format": data["format"],
        "segments": data["segments"],
        "groups": data["groups"],
        "speakers": data["speakers"],
        "elapsed": None,
        "from_library": True,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Trabajo completo: archivo → texto
# ─────────────────────────────────────────────────────────────────────────────

def run_job(input_path, config: dict, reporter: ProgressReporter = None, log=print,
            plan: dict = None) -> dict:
    """
    Extrae el audio (si hace falta), transcribe, identifica hablantes y guarda el
    resultado en la carpeta de salida (`output_folder`; vacío = junto al original).
    Nunca pisa un archivo existente: agrega " (2)", " (3)"… al nombre.

    Devuelve {"output_path", "content", "segments", "groups", "speakers",
              "elapsed", "audio_seconds", "estimate"}.
    Lanza RuntimeError (error legible) o CancelledError.
    """
    import tempfile

    input_path = Path(input_path)
    plan = plan or estimate_job(input_path, config)
    own_reporter = reporter is None
    if own_reporter:
        reporter = ProgressReporter(plan=plan)
    else:
        reporter.set_plan(plan)

    out_dir = output_dir_for(input_path, config)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(f"No se puede usar la carpeta de salida '{out_dir}': {exc}") from exc
    output_path = unique_path(out_dir / (input_path.stem + EXT_MAP[config["format"]]))

    size_mb = input_path.stat().st_size / 1_048_576
    audio_s = plan.get("audio_seconds") or 0
    log(f"Archivo: {input_path.name} ({size_mb:.1f} MB"
        + (f", ~{fmt_eta(audio_s)} de audio" if audio_s else "") + ")")
    log(f"La transcripción se guardará en: {output_path}")
    hist = "basada en tus trabajos anteriores" if plan.get("from_history") else "estimación inicial"
    log(f"Tiempo estimado ({plan.get('device', '?').upper()}, {hist}): "
        f"~{fmt_eta(plan.get('total_seconds'))} total — "
        + ", ".join(f"{s['label']} ~{fmt_eta(s['seconds'])}" for s in plan.get("stages") or []))

    temp_audio = None
    t_job = time.time()
    cuda_used = False
    try:
        suffix = input_path.suffix.lower()
        if suffix != ".wav":  # todo lo que no sea WAV se convierte a WAV 16 kHz mono
            what = "Extrayendo audio de" if suffix in VIDEO_EXTENSIONS else "Convirtiendo a WAV"
            reporter.stage(f"{what} '{input_path.name}'", 0)
            log(f"{what} '{input_path.name}' con FFmpeg…")
            fd, temp_audio = tempfile.mkstemp(prefix="transcriptor_", suffix=".wav")
            os.close(fd)
            t = time.time()
            extract_audio(str(input_path), temp_audio)
            log(f"Audio listo en {time.time() - t:.0f} s.")
            audio_path = temp_audio
        else:
            audio_path = str(input_path)

        result = transcribe_and_diarize(audio_path, config, reporter, log)
        try:
            import torch
            cuda_used = bool(torch.cuda.is_available())
        except Exception:
            cuda_used = plan.get("device") == "cuda"
    finally:
        if temp_audio and os.path.exists(temp_audio):
            try:
                os.remove(temp_audio)
            except OSError:
                pass
        if own_reporter:
            reporter.stop()

    elapsed = time.time() - t_job
    segments = result.get("segments", [])
    content = format_output(segments, config["format"])
    output_path.write_text(content, encoding="utf-8")
    log(f"✓ Guardado en {output_path}  (total {fmt_eta(elapsed)})")
    record_job_timing(config, cuda_used, float(audio_s or 0), elapsed)

    return {
        "output_path": str(output_path),
        "content": content,
        "segments": segments,
        "groups": group_segments(segments),
        "speakers": sorted({s.get("speaker") for s in segments if s.get("speaker")}),
        "elapsed": elapsed,
        "audio_seconds": audio_s,
        "estimate": plan,
        "format": config.get("format") or "txt",
        "media_url": file_url(input_path),
        "kind": "video" if input_path.suffix.lower() in VIDEO_EXTENSIONS else "audio",
        "path": str(input_path),
        "name": input_path.name,
    }
