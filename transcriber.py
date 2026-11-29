#!/usr/bin/env python3
"""
Audio/Video Transcriber with Speaker Diarization  —  versión de consola
------------------------------------------------------------------------
Menú interactivo para transcribir audio/video e identificar hablantes.
La lógica vive en engine.py (compartida con la interfaz gráfica app.py).

Uso:
    python transcriber.py
"""

import os
from pathlib import Path

import engine
from engine import (
    AUDIO_EXTENSIONS, VIDEO_EXTENSIONS, MODELS, LANGUAGES, FORMATS,
    load_config, save_config, load_saved_token, save_token, delete_token,
    mask_token, check_ffmpeg, run_job, ProgressReporter, CancelledError,
)

# Busca un Python que tenga whisperx (el .venv del proyecto primero) y arregla el PATH
engine.bootstrap()

APP_DIR = engine.APP_DIR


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

def token_menu():
    """Sub-menú para gestionar el token de HuggingFace."""
    while True:
        header("Configuración del Token HuggingFace")
        saved = load_saved_token()

        if saved:
            masked = mask_token(saved)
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
            print("  Debes aceptar los términos de uso de estos modelos:")
            for m in engine.GATED_MODELS:
                print(f"    https://huggingface.co/{m}")
            print()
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
    current_folder = Path(config.get("input_folder") or APP_DIR).expanduser().resolve()
    if not current_folder.is_dir():
        current_folder = APP_DIR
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
        print("  [ C] Cambiar carpeta")
        print("  [ P] Ingresar ruta completa del archivo")
        print("  [ R] Volver al menú principal")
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
        token_display = mask_token(config.get("hf_token")) or "No configurado"
        fmt_display = dict(FORMATS).get(config["format"], config["format"])
        folder_display = config.get("input_folder") or str(APP_DIR)

        print(f"  [1] Modelo Whisper   :  {config['model']}")
        print(f"  [2] Idioma           :  {lang_display}")
        print(f"  [3] Token HuggingFace:  {token_display}")
        print(f"  [4] Formato salida   :  {fmt_display}")
        print(f"  [5] Máx. hablantes   :  {config.get('max_speakers') or 'Auto'}")
        print(f"  [6] Mín. hablantes   :  {config.get('min_speakers') or 'Auto'}")
        print(f"  [7] Carpeta inicial  :  {folder_display}")
        print(f"  [8] Carpeta de salida:  {config.get('output_folder') or 'junto a cada archivo original'}")
        print("\n  [9] ← Volver\n")

        opt = input("  Elige qué configurar (1-9): ").strip()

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
            actual = config.get("input_folder") or str(APP_DIR)
            print(f"  Carpeta actual: {actual}\n")
            nueva = ask("Nueva carpeta", actual)
            p = Path(nueva).expanduser().resolve()
            if p.is_dir():
                config["input_folder"] = str(p)
            else:
                error(f"Carpeta no encontrada: {p}")
                input("  Presiona Enter para continuar...")

        elif opt == "8":
            header("Carpeta de salida")
            actual = config.get("output_folder") or ""
            print("  Aquí se guardan las transcripciones.")
            print("  Deja vacío para guardarlas junto a cada archivo original.\n")
            nueva = ask("Carpeta de salida", actual).strip().strip('"')
            config["output_folder"] = str(Path(nueva).expanduser()) if nueva else ""

        elif opt == "9":
            return config


# ─────────────────────────────────────────────────────────────────────────────
# Pantalla de confirmación
# ─────────────────────────────────────────────────────────────────────────────

def confirm_screen(input_path: Path, config: dict):
    header("Resumen — listo para transcribir")
    lang = config.get("language") or "auto-detección"
    token_display = mask_token(config.get("hf_token")) or "No configurado (sin identificar hablantes)"
    size_mb = input_path.stat().st_size / 1_048_576
    out_path = engine.output_dir_for(input_path, config) / (input_path.stem + engine.EXT_MAP[config["format"]])

    print(f"  Archivo entrada  :  {input_path.name}  ({size_mb:.1f} MB)")
    print(f"  Archivo salida   :  {out_path}")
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

def _log(msg: str):
    print(f"\n  {msg}")


def main():
    config = load_config()

    while True:
        header()
        token_status = mask_token(config.get("hf_token")) or "No configurado"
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
            print("  (Se imprimirá el progreso cada 15 s para confirmar que no está colgado)\n")
            reporter = ProgressReporter(interval=15)
            try:
                job = run_job(input_path, config, reporter=reporter, log=_log)
            except RuntimeError as exc:
                error(str(exc))
                input("\n  Presiona Enter para volver al menú...")
                continue
            except (KeyboardInterrupt, CancelledError):
                print("\n\n  Cancelado por el usuario.")
                continue
            finally:
                reporter.stop()

            content = job["content"]
            header("✓ Transcripción completada")
            print(f"  Archivo guardado en: {job['output_path']}\n")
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
