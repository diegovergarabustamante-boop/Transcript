#!/usr/bin/env python3
"""
Audio/Video Transcriber with Speaker Diarization
-------------------------------------------------
Menú interactivo para transcribir audio/video e identificar hablantes.

Uso:
    python transcriber.py
"""

import os
import sys
import subprocess
import json
import time
import inspect
import threading
from pathlib import Path

# ─────────────────────────────────────────────────────────────────────────────
# Auto-deteccion: busca un Python que tenga whisperx e instalado y relanza
# ─────────────────────────────────────────────────────────────────────────────

def _candidate_pythons() -> list:
    """
    Devuelve lista de ejecutables Python candidatos donde whisperx
    podria estar instalado (conda, miniconda, anaconda, PATH...).
    """
    user = Path.home()
    candidates = []

    # 0. Entorno virtual del proyecto (creado por setup.ps1): tiene prioridad
    project_dir = Path(__file__).resolve().parent
    for venv_name in (".venv", "venv"):
        candidates.append(project_dir / venv_name / "Scripts" / "python.exe")  # Windows
        candidates.append(project_dir / venv_name / "bin" / "python")          # Linux/macOS

    # Bases de conda/miniconda/anaconda mas comunes en Windows
    for base_name in ("miniconda3", "anaconda3", "miniforge3", "mambaforge"):
        base = user / base_name
        candidates.append(base / "python.exe")                   # env base
        candidates.append(base / "envs" / "base" / "python.exe")
        # Cualquier sub-entorno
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
                capture_output=True, text=True
            ).stdout.strip().splitlines()
            for f in found:
                candidates.append(Path(f.strip()))
        except Exception:
            pass

    # Eliminar duplicados manteniendo orden y quitar el actual
    seen = set()
    result = []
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
            capture_output=True, timeout=10
        )
        return result.returncode == 0
    except Exception:
        return False


def _ensure_whisperx():
    """
    Si whisperx no esta disponible en el Python actual busca otro
    que si lo tenga y relanza el script con el.
    """
    try:
        import whisperx  # noqa: F401
        return  # ya funciona
    except ImportError:
        pass

    for candidate in _candidate_pythons():
        if _has_whisperx(candidate):
            # Relanzar con ese Python (reemplazo de proceso, sin subproceso extra)
            os.execv(str(candidate), [str(candidate)] + sys.argv)

    # Ninguno encontrado: continuar y mostrar error mas tarde con instrucciones
    if sys.version_info >= (3, 13):
        print(
            f"\n  AVISO: estas usando Python {sys.version_info.major}.{sys.version_info.minor}, "
            "que todavia no es compatible con whisperx/ctranslate2.\n"
            "  Instala Python 3.12 y ejecuta .\\setup.ps1 (crea el entorno .venv).\n"
        )


_ensure_whisperx()


def _refresh_windows_path():
    """
    Lee el PATH del registro de Windows e inyecta entradas nuevas
    (por ejemplo ffmpeg instalado con winget en la misma sesion).
    """
    if os.name != "nt":
        return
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


_refresh_windows_path()


# ─────────────────────────────────────────────────────────────────────────────
# Constantes
# ─────────────────────────────────────────────────────────────────────────────

AUDIO_EXTENSIONS = {".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma", ".opus"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"}

TOKEN_FILE   = Path(__file__).parent / ".hf_token"
CONFIG_FILE  = Path(__file__).parent / ".transcriber_config.json"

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

# ─────────────────────────────────────────────────────────────────────────────
# Utilidades de consola
# ─────────────────────────────────────────────────────────────────────────────

def cls():
    os.system("cls" if os.name == "nt" else "clear")


def header(title: str = ""):
    cls()
    print("╔══════════════════════════════════════════════════════════╗")
    print("║      Audio/Video Transcriber  —  Speaker Diarization     ║")
    print("╚══════════════════════════════════════════════════════════╝")
    if title:
        print(f"\n  {title}\n")


def error(msg: str):
    print(f"\n  ✗  {msg}")


def ok(msg: str):
    print(f"\n  ✓  {msg}")


def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    value = input(f"  {prompt}{suffix}: ").strip()
    return value if value else default


def choose(options: list, prompt: str = "Elige una opción") -> int:
    """Muestra una lista numerada y retorna el índice elegido (0-based)."""
    for i, item in enumerate(options, start=1):
        if isinstance(item, tuple):
            label, desc = item
            print(f"  [{i}] {label:<12} {desc}")
        else:
            print(f"  [{i}] {item}")

    while True:
        raw = input(f"\n  {prompt} (1-{len(options)}): ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return int(raw) - 1
        error(f"Por favor ingresa un número entre 1 y {len(options)}.")


# ─────────────────────────────────────────────────────────────────────────────
# Gestión del token HuggingFace
# ─────────────────────────────────────────────────────────────────────────────

def load_saved_token() -> str:
    if TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        return token if token.startswith("hf_") else ""
    return ""


DEFAULT_CONFIG = {
    "model": "small",
    "language": None,
    "format": "txt",
    "min_speakers": None,
    "max_speakers": None,
    "input_folder": str(Path(__file__).parent.resolve()),
}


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
    if not cfg.get("input_folder"):
        cfg["input_folder"] = str(Path(__file__).parent.resolve())
    else:
        folder = Path(cfg["input_folder"]).expanduser()
        cfg["input_folder"] = str(folder.resolve()) if folder.is_dir() else str(Path(__file__).parent.resolve())
    cfg["hf_token"] = load_saved_token() or None
    return cfg


def save_config(config: dict):
    """Persiste la configuración (sin el token, que tiene su propio archivo)."""
    to_save = {k: config[k] for k in DEFAULT_CONFIG}
    CONFIG_FILE.write_text(json.dumps(to_save, ensure_ascii=False, indent=2), encoding="utf-8")


def save_token(token: str):
    TOKEN_FILE.write_text(token.strip(), encoding="utf-8")
    if os.name != "nt":
        TOKEN_FILE.chmod(0o600)


def delete_token():
    if TOKEN_FILE.exists():
        TOKEN_FILE.unlink()


def token_menu():
    """Sub-menú para gestionar el token de HuggingFace."""
    while True:
        header("Configuración del Token HuggingFace")
        saved = load_saved_token()

        if saved:
            masked = saved[:6] + "..." + saved[-4:]
            print(f"  Token actual : {masked}  (guardado en disco)\n")
            print("  [1] Usar token guardado")
            print("  [2] Ingresar nuevo token")
            print("  [3] Eliminar token guardado")
            print("  [4] Continuar SIN identificar hablantes")
            print("  [5] Volver al menú anterior")
            opt = input("\n  Elige una opción (1-5): ").strip()

            if opt == "1":
                ok(f"Token cargado: {masked}")
                input("  Presiona Enter para continuar...")
                return saved
            elif opt == "2":
                return _ingresar_token()
            elif opt == "3":
                delete_token()
                ok("Token eliminado.")
                input("  Presiona Enter para continuar...")
            elif opt == "4":
                return None
            elif opt == "5":
                return "__BACK__"
        else:
            print("  No hay token guardado.\n")
            print("  ¿Qué es el token? Es necesario para identificar hablantes.")
            print("  Obtén uno GRATIS en: https://huggingface.co/settings/tokens")
            print("  (Debes aceptar los términos de pyannote/speaker-diarization-3.1)\n")
            print("  [1] Ingresar token ahora")
            print("  [2] Continuar SIN identificar hablantes")
            print("  [3] Volver al menú anterior")
            opt = input("\n  Elige una opción (1-3): ").strip()

            if opt == "1":
                return _ingresar_token()
            elif opt == "2":
                return None
            elif opt == "3":
                return "__BACK__"


def _ingresar_token() -> str:
    header("Ingresar Token HuggingFace")
    print("  Pega tu Access Token de https://huggingface.co/settings/tokens\n")
    token = input("  Token (hf_...): ").strip()

    if not token.startswith("hf_") or len(token) < 10:
        error("Token inválido. Debe comenzar con 'hf_'.")
        input("  Presiona Enter para intentar de nuevo...")
        return _ingresar_token()

    guardar = input("\n  ¿Guardar token para próximas sesiones? (s/n) [s]: ").strip().lower()
    if guardar != "n":
        save_token(token)
        ok("Token guardado.")
    input("  Presiona Enter para continuar...")
    return token


# ─────────────────────────────────────────────────────────────────────────────
# Selección de archivo
# ─────────────────────────────────────────────────────────────────────────────

def _list_media(folder: Path) -> list:
    """Retorna lista ordenada de archivos multimedia en una carpeta."""
    try:
        return sorted(
            f for f in folder.iterdir()
            if f.is_file() and f.suffix.lower() in AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
        )
    except PermissionError:
        return []


def select_file(config: dict) -> Path:
    """Permite al usuario elegir un archivo multimedia."""
    current_folder = Path(config.get("input_folder") or Path(__file__).parent).expanduser().resolve()
    if not current_folder.is_dir():
        current_folder = Path(__file__).parent.resolve()
        config["input_folder"] = str(current_folder)

    while True:
        header("Seleccionar archivo de audio / video")
        media_files = _list_media(current_folder)

        print(f"  Carpeta actual: {current_folder}\n")

        if media_files:
            for i, f in enumerate(media_files, start=1):
                size_mb = f.stat().st_size / 1_048_576
                tag = "VIDEO" if f.suffix.lower() in VIDEO_EXTENSIONS else "AUDIO"
                print(f"  [{i:>2}] [{tag}]  {f.name:<50}  {size_mb:>7.1f} MB")
        else:
            print("  (no se encontraron archivos de audio/video en esta carpeta)")

        print()
        n = len(media_files)
        print(f"  [ C] Cambiar carpeta")
        print(f"  [ P] Ingresar ruta completa del archivo")
        print(f"  [ R] Volver al menú principal")
        print()

        raw = input("  Elige un número o una opción: ").strip()

        if raw.upper() == "R":
            return None

        if raw.upper() == "C":
            nueva = input("  Nueva carpeta: ").strip().strip('"')
            p = Path(nueva).resolve()
            if p.is_dir():
                current_folder = p
                config["input_folder"] = str(current_folder)
                save_config(config)
            else:
                error(f"Carpeta no encontrada: {p}")
                input("  Presiona Enter para continuar...")
            continue

        if raw.upper() == "P":
            ruta = input("  Ruta del archivo: ").strip().strip('"')
            path = Path(ruta).resolve() if ruta else None
        elif raw.isdigit() and 1 <= int(raw) <= n:
            path = media_files[int(raw) - 1]
        else:
            # Asumen que pegaron una ruta directamente
            path = Path(raw.strip('"')).resolve() if raw else None

        if path and path.exists():
            if path.is_file():
                config["input_folder"] = str(path.parent.resolve())
                save_config(config)
            return path
        elif path:
            error(f"Archivo no encontrado: {path}")
            input("  Presiona Enter para intentar de nuevo...")


# ─────────────────────────────────────────────────────────────────────────────
# Menú de configuración
# ─────────────────────────────────────────────────────────────────────────────

def config_menu(config: dict) -> dict:
    while True:
        header("Configuración de transcripción")

        lang_display = dict(LANGUAGES).get(config["language"] or "auto", config["language"] or "auto")
        token = config.get("hf_token")
        token_display = (token[:6] + "..." + token[-4:]) if token else "No configurado"
        fmt_display = dict(FORMATS).get(config["format"], config["format"])
        folder_display = config.get("input_folder") or str(Path(__file__).parent.resolve())

        print(f"  [1] Modelo Whisper   :  {config['model']}")
        print(f"  [2] Idioma           :  {lang_display}")
        print(f"  [3] Token HuggingFace:  {token_display}")
        print(f"  [4] Formato salida   :  {fmt_display}")
        print(f"  [5] Máx. hablantes   :  {config.get('max_speakers') or 'Auto'}")
        print(f"  [6] Mín. hablantes   :  {config.get('min_speakers') or 'Auto'}")
        print(f"  [7] Carpeta inicial  :  {folder_display}")
        print(f"\n  [8] ← Volver\n")

        opt = input("  Elige qué configurar (1-8): ").strip()

        if opt == "1":
            header("Seleccionar modelo Whisper")
            idx = choose(MODELS, "Elige el modelo")
            config["model"] = MODELS[idx][0]

        elif opt == "2":
            header("Seleccionar idioma")
            idx = choose(LANGUAGES, "Elige el idioma")
            code = LANGUAGES[idx][0]
            if code == "otro":
                code = ask("Ingresa el código ISO del idioma (ej: ko, hi, tr)")
            config["language"] = code if code != "auto" else None

        elif opt == "3":
            result = token_menu()
            if result != "__BACK__":
                config["hf_token"] = result

        elif opt == "4":
            header("Seleccionar formato de salida")
            idx = choose(FORMATS, "Elige el formato")
            config["format"] = FORMATS[idx][0]

        elif opt == "5":
            header("Número máximo de hablantes")
            print("  Ayuda a mejorar la precisión si sabes cuántas personas hablan.")
            print("  Deja vacío o escribe 'auto' para detección automática.\n")
            raw = ask("Máximo de hablantes", "auto")
            config["max_speakers"] = int(raw) if raw.isdigit() else None

        elif opt == "6":
            header("Número mínimo de hablantes")
            raw = ask("Mínimo de hablantes", "auto")
            config["min_speakers"] = int(raw) if raw.isdigit() else None

        elif opt == "7":
            header("Carpeta inicial")
            actual = config.get("input_folder") or str(Path(__file__).parent.resolve())
            print(f"  Carpeta actual: {actual}\n")
            nueva = ask("Nueva carpeta", actual)
            p = Path(nueva).expanduser().resolve()
            if p.is_dir():
                config["input_folder"] = str(p)
            else:
                error(f"Carpeta no encontrada: {p}")
                input("  Presiona Enter para continuar...")

        elif opt == "8":
            return config


# ─────────────────────────────────────────────────────────────────────────────
# FFmpeg — extracción de audio
# ─────────────────────────────────────────────────────────────────────────────

def check_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


def extract_audio(input_path: str, output_path: str) -> str:
    cmd = [
        "ffmpeg",
        "-i", input_path,
        "-ar", "16000",
        "-ac", "1",
        "-vn",
        "-y",
        output_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(
            f"FFmpeg no pudo procesar '{input_path}'.\n{result.stderr}"
        )
    return output_path


# ─────────────────────────────────────────────────────────────────────────────
# Transcripción + Diarización
# ─────────────────────────────────────────────────────────────────────────────

class ProgressReporter:
    """
    Imprime cada `interval` segundos qué etapa está en curso y su porcentaje,
    para poder comprobar que el proceso no está colgado.
    Corre en un hilo aparte, así sigue avisando aunque la etapa sea larga.
    """

    def __init__(self, interval: float = 15.0):
        self.interval = interval
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._t0 = time.time()
        self._stage = ""
        self._stage_t0 = self._t0
        self._pct = None          # None = la etapa no informa porcentaje
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    @staticmethod
    def _fmt(seconds: float) -> str:
        seconds = int(seconds)
        return f"{seconds // 60:02d}:{seconds % 60:02d}"

    def stage(self, name: str):
        """Empieza una etapa nueva (sin porcentaje hasta que llegue el primero)."""
        with self._lock:
            self._stage = name
            self._stage_t0 = time.time()
            self._pct = None
        self._print()

    def update(self, pct: float):
        """Callback de progreso: recibe 0-100."""
        with self._lock:
            self._pct = max(0.0, min(100.0, float(pct)))

    def _print(self):
        with self._lock:
            now = time.time()
            pct = f"{self._pct:5.1f}%" if self._pct is not None else "  ... (sin % disponible aún)"
            line = (f"         [{self._fmt(now - self._t0)}] {self._stage}: {pct}"
                    f"   (en esta etapa: {self._fmt(now - self._stage_t0)})")
        print(line, flush=True)

    def _run(self):
        while not self._stop.wait(self.interval):
            self._print()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=1)


def _with_progress(func, reporter: ProgressReporter):
    """Devuelve kwargs con progress_callback si la función de whisperx lo soporta."""
    try:
        if "progress_callback" in inspect.signature(func).parameters:
            return {"progress_callback": reporter.update}
    except (TypeError, ValueError):
        pass
    return {}


def _nvidia_gpu_present() -> bool:
    """True si hay una GPU NVIDIA con driver instalado (nvidia-smi responde)."""
    try:
        return subprocess.run(
            ["nvidia-smi"], capture_output=True, timeout=10
        ).returncode == 0
    except Exception:
        return False


def _explain_diarization_error(exc: Exception):
    """Muestra un mensaje claro cuando falla la identificación de hablantes."""
    msg = str(exc)
    if "gated" in msg.lower() or "403" in msg or "401" in msg:
        print("\n  ✗ La identificación de hablantes falló: HuggingFace rechazó el acceso al modelo.")
        print("    Tu token parece válido, pero tu cuenta aún no aceptó los términos de uso.")
        print("    Inicia sesión en HuggingFace y pulsa 'Agree and access repository' en:")
        print("      • https://huggingface.co/pyannote/speaker-diarization-community-1")
        print("      • https://huggingface.co/pyannote/speaker-diarization-3.1")
        print("      • https://huggingface.co/pyannote/segmentation-3.0")
        print("    Si usas un token 'fine-grained', activa 'Read access to contents of all")
        print("    public gated repos you can access'. Luego vuelve a ejecutar.")
    else:
        print(f"\n  ✗ La identificación de hablantes falló: {type(exc).__name__}: {msg[:300]}")
    print("    (La transcripción se guardará igualmente, con un único hablante.)")


def transcribe_and_diarize(audio_path: str, config: dict) -> dict:
    try:
        import whisperx
        import torch
    except ImportError:
        print("\n  [ERROR] whisperx no está instalado en este entorno Python.")
        print(f"  Python en uso: {sys.executable}")
        print("\n  Solución: instala las dependencias en el mismo Python que estás usando:")
        print(f"  {sys.executable} -m pip install -r requirements.txt")
        print("\n  O ejecuta el programa desde el entorno conda (base):")
        print("    conda activate base")
        print("    python transcriber.py\n")
        sys.exit(1)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    model_size = config["model"]
    language = config.get("language")
    hf_token = config.get("hf_token")

    if device == "cpu" and _nvidia_gpu_present():
        print("\n  ⚠ Se detectó una GPU NVIDIA, pero PyTorch está instalado SOLO para CPU")
        print(f"    (versión {torch.__version__}). La transcripción será mucho más lenta.")
        print("    Para usar la GPU, cierra el programa y ejecuta:")
        print("      pip install torch==2.8.0 torchaudio==2.8.0 --index-url "
              "https://download.pytorch.org/whl/cu128")

    print(f"\n  Dispositivo     : {device.upper()}")
    print(f"  Modelo Whisper  : {model_size}")
    print(f"  Idioma          : {language or 'auto-detección'}")

    print("\n  (Se imprimirá el progreso cada 15 s para confirmar que no está colgado)")
    progress = ProgressReporter(interval=15)
    try:
        return _run_pipeline(
            whisperx, progress, audio_path, device, compute_type,
            model_size, language, hf_token, config,
        )
    finally:
        progress.stop()


def _run_pipeline(whisperx, progress, audio_path, device, compute_type,
                  model_size, language, hf_token, config) -> dict:
    # ── 1. Transcripción ────────────────────────────────────────────────────
    print("\n  ► [1/3] Transcribiendo audio...")
    progress.stage("1/3 Cargando modelo Whisper (puede descargarse la primera vez)")
    model = whisperx.load_model(
        model_size, device, compute_type=compute_type, language=language
    )
    progress.stage("1/3 Leyendo audio")
    audio = whisperx.load_audio(audio_path)
    progress.stage("1/3 Transcribiendo")
    result = model.transcribe(
        audio, batch_size=8, **_with_progress(model.transcribe, progress)
    )
    progress.update(100)
    progress._print()

    detected_lang = result.get("language", "desconocido")
    print(f"         Idioma detectado : {detected_lang}")
    print(f"         Segmentos        : {len(result.get('segments', []))}")
    del model

    # ── 2. Alineación de timestamps ──────────────────────────────────────────
    print("\n  ► [2/3] Alineando timestamps por palabra...")
    try:
        progress.stage("2/3 Cargando modelo de alineación")
        model_a, metadata = whisperx.load_align_model(
            language_code=detected_lang, device=device
        )
        progress.stage("2/3 Alineando timestamps")
        try:  # whisperx.align es un wrapper sin firma; la función real está en .alignment
            from whisperx.alignment import align as align_fn
        except ImportError:
            align_fn = whisperx.align
        result = align_fn(
            result["segments"], model_a, metadata, audio, device,
            return_char_alignments=False,
            **_with_progress(align_fn, progress),
        )
        del model_a
        progress.update(100)
        progress._print()
    except Exception as exc:
        print(f"         Advertencia: alineación omitida ({exc})")

    # ── 3. Identificación de hablantes ───────────────────────────────────────
    if hf_token:
        print("\n  ► [3/3] Identificando hablantes...")
        try:
            progress.stage("3/3 Cargando modelo de hablantes (puede descargarse la primera vez)")
            diarize_kwargs = {}
            if config.get("min_speakers"):
                diarize_kwargs["min_speakers"] = config["min_speakers"]
            if config.get("max_speakers"):
                diarize_kwargs["max_speakers"] = config["max_speakers"]

            # En whisperx recientes la clase vive en whisperx.diarize y el parámetro
            # se llama "token"; en las viejas estaba en whisperx.* y usaba "use_auth_token"
            try:
                from whisperx.diarize import DiarizationPipeline
            except ImportError:
                DiarizationPipeline = whisperx.DiarizationPipeline
            try:
                diarize_model = DiarizationPipeline(token=hf_token, device=device)
            except TypeError:
                diarize_model = DiarizationPipeline(use_auth_token=hf_token, device=device)
            progress.stage("3/3 Identificando hablantes")
            diarize_segments = diarize_model(
                audio, **diarize_kwargs, **_with_progress(diarize_model.__call__, progress)
            )
            progress.update(100)
            progress._print()
            result = whisperx.assign_word_speakers(diarize_segments, result)

            speakers = {s.get("speaker") for s in result.get("segments", []) if s.get("speaker")}
            if speakers:
                print(f"         Hablantes detectados: {len(speakers)} — {', '.join(sorted(speakers))}")
            else:
                print("         Advertencia: no se asignó ningún hablante a los segmentos.")
        except Exception as exc:
            _explain_diarization_error(exc)
    else:
        print("\n  ► [3/3] Sin token → identificación de hablantes omitida.")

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


def format_txt(segments: list) -> str:
    lines, cur_spk, cur_txts, cur_start = [], None, [], 0.0

    def flush(spk, txts, start):
        label = spk if spk else "HABLANTE"
        return f"[{_fmt_time(start)}] {label}: {' '.join(txts)}"

    for seg in segments:
        spk = seg.get("speaker")
        txt = seg.get("text", "").strip()
        start = seg.get("start", 0.0)
        if not txt:
            continue
        if spk != cur_spk:
            if cur_txts:
                lines.append(flush(cur_spk, cur_txts, cur_start))
            cur_spk, cur_txts, cur_start = spk, [txt], start
        else:
            cur_txts.append(txt)

    if cur_txts:
        lines.append(flush(cur_spk, cur_txts, cur_start))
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


def format_as_json(segments: list) -> str:
    """Return segments as a formatted JSON array."""
    output = []
    for seg in segments:
        output.append(
            {
                "speaker": seg.get("speaker", "UNKNOWN"),
                "start": round(seg.get("start", 0.0), 2),
                "end": round(seg.get("end", 0.0), 2),
                "text": seg.get("text", "").strip(),
            }
        )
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


# ─────────────────────────────────────────────────────────────────────────────
# Pantalla de confirmación
# ─────────────────────────────────────────────────────────────────────────────

def confirm_screen(input_path: Path, config: dict):
    header("Resumen — listo para transcribir")
    lang = config.get("language") or "auto-detección"
    token = config.get("hf_token")
    token_display = (token[:6] + "..." + token[-4:]) if token else "No configurado (sin identificar hablantes)"
    size_mb = input_path.stat().st_size / 1_048_576
    ext_map = {"txt": ".txt", "json": ".json", "srt": ".srt"}
    out_path = input_path.with_suffix(ext_map[config["format"]])

    print(f"  Archivo entrada  :  {input_path.name}  ({size_mb:.1f} MB)")
    print(f"  Archivo salida   :  {out_path.name}")
    print(f"  Modelo Whisper   :  {config['model']}")
    print(f"  Idioma           :  {lang}")
    print(f"  Formato salida   :  {config['format'].upper()}")
    print(f"  Token HuggingFace:  {token_display}")
    if config.get("max_speakers"):
        print(f"  Máx. hablantes   :  {config['max_speakers']}")
    if config.get("min_speakers"):
        print(f"  Mín. hablantes   :  {config['min_speakers']}")

    print("\n  [1] Iniciar transcripción")
    print("  [2] Volver a configurar")
    print("  [3] Salir\n")

    opt = input("  Elige una opción (1-3): ").strip()
    return opt == "1", opt == "3"


# ─────────────────────────────────────────────────────────────────────────────
# Menú principal
# ─────────────────────────────────────────────────────────────────────────────

def main():
    config = load_config()

    while True:
        header()
        token = config.get("hf_token")
        token_status = (token[:6] + "..." + token[-4:]) if token else "No configurado"
        print(f"  Modelo   : {config['model']}")
        print(f"  Token HF : {token_status}\n")
        print("  [1] Seleccionar archivo y transcribir")
        print("  [2] Configuración  (modelo, idioma, formato, hablantes...)")
        print("  [3] Configurar Token HuggingFace")
        print("  [4] Salir\n")

        opt = input("  Elige una opción (1-4): ").strip()

        if opt == "1":
            if not check_ffmpeg():
                header("Error — FFmpeg no encontrado")
                print("  FFmpeg es necesario para procesar archivos de audio/video.")
                print("  Instálalo con:  winget install --id Gyan.FFmpeg -e\n")
                input("  Presiona Enter para volver...")
                continue

            input_path = select_file(config)
            if not input_path:
                continue

            header("¿Ajustar configuración antes de transcribir?")
            lang = config.get("language") or "auto"
            print(f"  Config actual: modelo={config['model']}  idioma={lang}  formato={config['format']}\n")
            print("  [1] Continuar con la configuración actual")
            print("  [2] Ir a configuración\n")
            if input("  Elige (1-2): ").strip() == "2":
                config = config_menu(config)

            start, exit_app = confirm_screen(input_path, config)
            if exit_app:
                break
            if not start:
                continue

            header("Procesando...")
            temp_audio = None
            ext_map = {"txt": ".txt", "json": ".json", "srt": ".srt"}
            output_path = input_path.with_suffix(ext_map[config["format"]])

            try:
                suffix = input_path.suffix.lower()
                if suffix in VIDEO_EXTENSIONS or suffix not in AUDIO_EXTENSIONS:
                    print(f"\n  Extrayendo audio de '{input_path.name}'...")
                    temp_audio = str(input_path.with_suffix(".temp_audio.wav"))
                    extract_audio(str(input_path), temp_audio)
                    audio_path = temp_audio
                    print(f"  Audio extraído correctamente.")
                elif suffix != ".wav":
                    print(f"\n  Convirtiendo '{input_path.name}' a WAV...")
                    temp_audio = str(input_path.with_suffix(".temp_audio.wav"))
                    extract_audio(str(input_path), temp_audio)
                    audio_path = temp_audio
                else:
                    audio_path = str(input_path)

                result = transcribe_and_diarize(audio_path, config)

            except RuntimeError as exc:
                error(str(exc))
                input("\n  Presiona Enter para volver al menú...")
                continue
            except KeyboardInterrupt:
                print("\n\n  Cancelado por el usuario.")
                continue
            finally:
                if temp_audio and os.path.exists(temp_audio):
                    os.remove(temp_audio)

            segments = result.get("segments", [])
            if config["format"] == "json":
                content = format_json(segments)
            elif config["format"] == "srt":
                content = format_srt(segments)
            else:
                content = format_txt(segments)

            output_path.parent.mkdir(parents=True, exist_ok=True)
            with open(output_path, "w", encoding="utf-8") as f:
                f.write(content)

            header("✓ Transcripción completada")
            print(f"  Archivo guardado en: {output_path}\n")
            print("  ─── Vista previa (primeras 15 líneas) ───\n")
            for line in content.splitlines()[:15]:
                print(f"  {line}")
            total = len(content.splitlines())
            if total > 15:
                print(f"\n  ... ({total - 15} líneas más en el archivo)")

            print("\n  [1] Transcribir otro archivo")
            print("  [2] Volver al menú principal")
            print("  [3] Salir\n")
            after = input("  Elige (1-3): ").strip()
            if after == "3":
                break

        elif opt == "2":
            config = config_menu(config)
            save_config(config)

        elif opt == "3":
            result = token_menu()
            if result not in ("__BACK__", None):
                config["hf_token"] = result
            elif result is None:
                config["hf_token"] = None

        elif opt == "4":
            break

    header()
    print("  ¡Hasta luego!\n")


if __name__ == "__main__":
    main()
