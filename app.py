#!/usr/bin/env python3
"""
Audio/Video Transcriber — interfaz gráfica
------------------------------------------
Ventana moderna (HTML/CSS/JS dentro de pywebview) sobre el motor engine.py.

Uso:
    python app.py                 # ventana sin marco, con barra de título propia
    python app.py --native-frame  # ventana con marco normal de Windows
"""

import os
import sys
import json
import subprocess
import threading
import time
import uuid
import mimetypes
import webbrowser
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import unquote, urlparse

import engine

# Con pythonw.exe (sin consola) stdout/stderr son None y varias librerías fallan al escribir:
# se redirigen a un archivo de registro (útil también para diagnosticar problemas).
if sys.stdout is None or sys.stderr is None:
    try:
        _log = open(engine.DATA_DIR / "app.log", "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        _log = open(os.devnull, "w")
    if sys.stdout is None:
        sys.stdout = _log
    if sys.stderr is None:
        sys.stderr = _log

# Busca un Python que tenga whisperx (el .venv del proyecto primero) y arregla el PATH
engine.bootstrap()

try:
    import webview
except ImportError:
    print("Falta pywebview. Instálalo con:  pip install pywebview")
    sys.exit(1)

APP_VERSION = engine.APP_VERSION
UI_DIR = engine.APP_DIR / "ui"

# Solo se abren enlaces https a estos dominios (el JS no puede abrir cualquier cosa)
ALLOWED_URL_PREFIXES = (
    "https://huggingface.co/",
    "https://www.python.org/",
    "https://ffmpeg.org/",
    "https://github.com/",
)

MEDIA_EXTS = sorted(engine.AUDIO_EXTENSIONS | engine.VIDEO_EXTENSIONS)


# ── Servidor local (UI + medios) ─────────────────────────────────────────────
# WebView2 bloquea <video src="file://…">; servimos por http://127.0.0.1

class LocalServer:
    """Sirve la carpeta ui/ y archivos de media registrados (con Range para el seek)."""

    def __init__(self, ui_dir: Path):
        self.ui_dir = Path(ui_dir).resolve()
        self._media = {}  # id -> Path
        self._lock = threading.Lock()
        self.base_url = None
        self._httpd = None

    def start(self) -> str:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # silencio
                return

            def do_GET(self):
                parsed = urlparse(self.path)
                path = unquote(parsed.path or "/")
                if path.startswith("/media/"):
                    self._serve_media(path[len("/media/"):].split("?", 1)[0], head=False)
                    return
                self._serve_ui(path, head=False)

            def do_HEAD(self):
                parsed = urlparse(self.path)
                path = unquote(parsed.path or "/")
                if path.startswith("/media/"):
                    self._serve_media(path[len("/media/"):].split("?", 1)[0], head=True)
                    return
                self._serve_ui(path, head=True)

            def _serve_ui(self, path: str, head: bool = False):
                rel = path.lstrip("/") or "index.html"
                if ".." in rel.replace("\\", "/").split("/"):
                    self.send_error(403)
                    return
                target = (server.ui_dir / rel).resolve()
                try:
                    target.relative_to(server.ui_dir)
                except ValueError:
                    self.send_error(403)
                    return
                if not target.is_file():
                    self.send_error(404)
                    return
                ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
                size = target.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(size))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                if not head:
                    self.wfile.write(target.read_bytes())

            def _serve_media(self, media_id: str, head: bool = False):
                media_id = (media_id or "").strip()
                with server._lock:
                    fpath = server._media.get(media_id)
                if not fpath or not fpath.is_file():
                    self.send_error(404)
                    return
                ctype = mimetypes.guess_type(str(fpath))[0] or "application/octet-stream"
                # Chromium a veces no adivina .mp4 bien
                if fpath.suffix.lower() == ".mp4":
                    ctype = "video/mp4"
                elif fpath.suffix.lower() in (".m4a", ".aac"):
                    ctype = "audio/mp4"
                elif fpath.suffix.lower() == ".webm":
                    ctype = "video/webm"
                elif fpath.suffix.lower() == ".mp3":
                    ctype = "audio/mpeg"
                size = fpath.stat().st_size
                range_hdr = self.headers.get("Range")
                if range_hdr and range_hdr.startswith("bytes="):
                    try:
                        spec = range_hdr[6:].split(",")[0].strip()
                        start_s, _, end_s = spec.partition("-")
                        start = int(start_s) if start_s else 0
                        end = int(end_s) if end_s else size - 1
                        end = min(end, size - 1)
                        if start > end or start < 0:
                            raise ValueError("bad range")
                        length = end - start + 1
                        self.send_response(206)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                        self.send_header("Content-Length", str(length))
                        self.end_headers()
                        if head:
                            return
                        with open(fpath, "rb") as f:
                            f.seek(start)
                            remaining = length
                            while remaining > 0:
                                chunk = f.read(min(256 * 1024, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                        return
                    except Exception:
                        pass
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(size))
                self.end_headers()
                if head:
                    return
                with open(fpath, "rb") as f:
                    while True:
                        chunk = f.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self.base_url

    def media_url(self, path) -> str:
        """Registra un archivo y devuelve URL http reproducible en el <video>."""
        path = Path(path).resolve()
        if not path.is_file():
            return ""
        with self._lock:
            for mid, p in self._media.items():
                if p == path:
                    return f"{self.base_url}/media/{mid}"
            mid = uuid.uuid4().hex[:18]
            self._media[mid] = path
            return f"{self.base_url}/media/{mid}"


_local_server = None


def get_local_server() -> LocalServer:
    global _local_server
    if _local_server is None:
        _local_server = LocalServer(UI_DIR)
        _local_server.start()
    return _local_server


class Api:
    """
    Métodos públicos = funciones que el JavaScript puede llamar con
    `await pywebview.api.metodo(...)`. Los atributos privados (con _) no se exponen.
    """

    def __init__(self, native_frame: bool = False, server: LocalServer = None):
        self._window = None
        self._cancel = threading.Event()
        self._busy = False
        self._updating = False
        self._pending_update = None  # último resultado de check_for_update
        self._config = engine.load_config()
        self._native_frame = native_frame
        self._server = server

    def _media_url(self, path: str) -> str:
        if self._server and path:
            return self._server.media_url(path)
        return engine.file_url(path) if path else ""

    # ── Utilidades internas ────────────────────────────────────────────────
    def _push(self, fn: str, payload):
        """Envía un evento al JavaScript (window.__bridge.<fn>(payload))."""
        if self._window is None:
            return
        try:
            self._window.evaluate_js(f"window.__bridge && window.__bridge.{fn}({json.dumps(payload)})")
        except Exception:
            pass

    def _public_config(self) -> dict:
        c = self._config
        return {
            "model": c["model"],
            "language": c["language"] or "auto",
            "format": c["format"],
            "min_speakers": c.get("min_speakers"),
            "max_speakers": c.get("max_speakers"),
            "has_token": bool(c.get("hf_token")),
            "token_masked": engine.mask_token(c.get("hf_token")),
            "input_folder": c.get("input_folder") or "",
            "output_folder": c.get("output_folder") or "",
        }

    # ── Estado inicial ─────────────────────────────────────────────────────
    def get_init(self):
        return {
            "version": APP_VERSION,
            "runtime": engine.runtime_status(),
            "installed": engine.IS_INSTALLED,
            "gpu_name": engine.nvidia_gpu_name(),
            "frameless": not self._native_frame,
            "config": self._public_config(),
            "models": [{"id": m, "desc": d} for m, d in engine.MODELS],
            "languages": [{"id": l, "name": n} for l, n in engine.LANGUAGES if l != "otro"],
            "formats": [{"id": f, "desc": d} for f, d in engine.FORMATS],
            "gated_models": engine.GATED_MODELS,
            "media_exts": MEDIA_EXTS,
            "releases_url": engine.GITHUB_RELEASES_PAGE,
        }

    def get_system_info(self):
        return engine.get_system_info()

    # ── Carpetas ───────────────────────────────────────────────────────────
    def list_media(self):
        """Audios y videos de la carpeta de entrada (para la biblioteca)."""
        folder = self._config.get("input_folder") or ""
        p = Path(folder)
        if not p.is_dir():
            return {"folder": folder, "items": [], "error": "La carpeta no existe o no es accesible."}
        return {"folder": str(p), "items": engine.list_media(p, self._config), "error": None}

    def get_media_previews(self, paths: list):
        """
        Genera (o lee de caché) duración + miniatura de cada archivo.
        Empuja `onMediaPreview` por ítem para no bloquear la UI.
        """
        paths = [p for p in (paths or []) if p]
        if not paths:
            return {"ok": True, "count": 0}
        threading.Thread(target=self._previews_worker, args=(list(paths),), daemon=True).start()
        return {"ok": True, "count": len(paths)}

    def _previews_worker(self, paths: list):
        for p in paths:
            try:
                info = engine.media_preview(p)
            except Exception as exc:  # noqa: BLE001
                info = {"path": p, "error": f"{type(exc).__name__}: {exc}",
                        "duration": None, "duration_label": None, "thumb_url": None}
            self._push("onMediaPreview", info)

    def pick_folder(self, kind: str):
        """Abre el selector de carpetas. kind = 'input' (videos) o 'output' (transcripciones)."""
        key = "input_folder" if kind == "input" else "output_folder"
        start = self._config.get(key) or self._config.get("input_folder") or str(Path.home())
        if not Path(start).is_dir():
            start = str(Path.home())
        dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if dialog_type is None:
            dialog_type = webview.FOLDER_DIALOG
        result = self._window.create_file_dialog(dialog_type, directory=start)
        if not result:
            return None
        self._config[key] = str(Path(result[0]))
        engine.save_config(self._config)
        return self._public_config()

    def set_output_next_to_source(self):
        """Guardar cada transcripción junto a su archivo original."""
        self._config["output_folder"] = ""
        engine.save_config(self._config)
        return self._public_config()

    def open_folder(self, kind: str):
        """Abre en el Explorador la carpeta de entrada o salida (la crea si hace falta)."""
        key = "input_folder" if kind == "input" else "output_folder"
        folder = self._config.get(key)
        if not folder:
            return False
        p = Path(folder)
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        if os.name == "nt":
            os.startfile(str(p))  # noqa: S606
        else:
            webbrowser.open(str(p))
        return True

    # ── Archivos ───────────────────────────────────────────────────────────
    def pick_file(self):
        folder = self._config.get("input_folder") or str(engine.APP_DIR)
        exts = ";".join(f"*{e}" for e in MEDIA_EXTS)
        dialog_type = getattr(getattr(webview, "FileDialog", None), "OPEN", None)
        if dialog_type is None:
            dialog_type = webview.OPEN_DIALOG
        result = self._window.create_file_dialog(
            dialog_type, directory=folder, allow_multiple=False,
            file_types=(f"Audio y video ({exts})", "Todos los archivos (*.*)"),
        )
        if not result:
            return None
        return self.file_info(result[0])

    def file_info(self, path: str):
        p = Path(path)
        if not p.is_file():
            return {"error": f"No se encontró el archivo: {p}"}
        if p.suffix.lower() not in engine.AUDIO_EXTENSIONS | engine.VIDEO_EXTENSIONS:
            return {"error": f"Formato no compatible: {p.suffix or '(sin extensión)'}"}
        return {
            "path": str(p),
            "name": p.name,
            "size_mb": round(p.stat().st_size / 1_048_576, 1),
            "kind": "video" if p.suffix.lower() in engine.VIDEO_EXTENSIONS else "audio",
        }

    def open_path(self, path: str):
        """Abre el archivo con el programa predeterminado."""
        if path and os.path.exists(path) and os.name == "nt":
            os.startfile(path)  # noqa: S606

    def reveal_path(self, path: str):
        """Muestra el archivo seleccionado en el Explorador."""
        if path and os.path.exists(path):
            if os.name == "nt":
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                webbrowser.open(str(Path(path).parent))

    def open_url(self, url: str):
        if isinstance(url, str) and url.startswith(ALLOWED_URL_PREFIXES):
            webbrowser.open(url)

    def load_result(self, media_path: str):
        """Carga media + transcripción existente para el visor."""
        try:
            data = engine.load_result_for_media(media_path, dict(self._config))
            data["media_url"] = self._media_url(data.get("path") or media_path)
            return data
        except FileNotFoundError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    def rename_speakers(self, output_path: str, mapping: dict, segments: list = None,
                        fmt: str = None):
        """
        Aplica nombres a los hablantes y reescribe el archivo de salida.
        `mapping` = {"SPEAKER_00": "Ana", ...}. Si no pasas segments, se leen del archivo.
        """
        try:
            path = Path(output_path)
            if not path.is_file():
                return {"ok": False, "error": "No se encontró el archivo de transcripción."}
            if segments is None:
                parsed = engine.parse_transcript_file(path)
                segments = parsed["segments"]
                fmt = fmt or parsed["format"]
            new_segs = engine.apply_speaker_map(segments, mapping or {})
            engine.save_transcript(path, new_segs, fmt or engine.format_of_path(path))
            groups = engine.group_segments(new_segs)
            speakers = sorted({s.get("speaker") for s in new_segs if s.get("speaker")})
            return {
                "ok": True,
                "output_path": str(path),
                "segments": new_segs,
                "groups": groups,
                "speakers": speakers,
                "format": fmt or engine.format_of_path(path),
            }
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:800]}

    # ── Ajustes y token ────────────────────────────────────────────────────
    def save_settings(self, s: dict):
        c = self._config
        if s.get("model") in dict(engine.MODELS):
            c["model"] = s["model"]
        lang = s.get("language")
        c["language"] = None if lang in (None, "", "auto") else str(lang)[:8]
        if s.get("format") in engine.EXT_MAP:
            c["format"] = s["format"]
        for key in ("min_speakers", "max_speakers"):
            v = s.get(key)
            c[key] = int(v) if str(v).isdigit() and int(v) > 0 else None
        engine.save_config(c)
        return self._public_config()

    def save_token(self, token: str):
        token = (token or "").strip()
        if not token.startswith("hf_") or len(token) < 10:
            return {"ok": False, "error": "El token debe empezar con 'hf_'."}
        engine.save_token(token)
        self._config["hf_token"] = token
        return {"ok": True, "config": self._public_config()}

    def clear_token(self):
        engine.delete_token()
        self._config["hf_token"] = None
        return self._public_config()

    def verify_token(self, token: str = None):
        token = (token or "").strip() or self._config.get("hf_token")
        if not token:
            return {"valid": False, "user": None, "models": {}, "error": "No hay token."}
        return engine.verify_hf_token(token)

    # ── Transcripción (uno o cola de varios) ───────────────────────────────
    def estimate_batch(self, paths: list):
        """Estimación de tiempos para 1..N archivos con la config actual."""
        if not paths:
            return {"ok": False, "error": "No hay archivos.", "items": [], "total_seconds": 0, "count": 0}
        clean = []
        for p in paths:
            info = self.file_info(p)
            if "error" in info:
                return {"ok": False, "error": info["error"], "items": [], "total_seconds": 0, "count": 0}
            clean.append(info["path"])
        batch = engine.estimate_batch(clean, dict(self._config))
        batch["ok"] = True
        return batch

    def start(self, path: str, settings: dict):
        """Compat: un solo archivo → cola de 1."""
        return self.start_batch([path], settings)

    def start_batch(self, paths: list, settings: dict):
        if self._busy:
            return {"ok": False, "error": "Ya hay una transcripción en curso."}
        if not paths:
            return {"ok": False, "error": "No hay archivos seleccionados."}
        infos = []
        for p in paths:
            info = self.file_info(p)
            if "error" in info:
                return {"ok": False, "error": info["error"]}
            infos.append(info)
        if not engine.check_ffmpeg():
            return {"ok": False, "error": "FFmpeg no está instalado. Instálalo con:  "
                                          "winget install --id Gyan.FFmpeg -e"}
        self.save_settings(settings or {})

        self._cancel.clear()
        self._busy = True
        threading.Thread(target=self._batch_worker, args=(infos,), daemon=True).start()
        return {"ok": True, "count": len(infos)}

    def cancel(self):
        self._cancel.set()
        return True

    def _batch_worker(self, infos: list):
        total = len(infos)
        results = []
        batch_t0 = time.time()
        # Estimación del lote (para ETA global); se recalcula al avanzar
        remaining_est = engine.estimate_batch(
            [i["path"] for i in infos], dict(self._config)
        )
        remaining_by_path = {it["path"]: it for it in remaining_est.get("items") or []}

        for idx, info in enumerate(infos):
            if self._cancel.is_set():
                self._push("onCancelled", {"batch": True, "done": len(results), "total": total})
                self._busy = False
                return

            plan = remaining_by_path.get(info["path"]) or engine.estimate_job(
                info["path"], dict(self._config)
            )
            rest_after = sum(
                (remaining_by_path.get(infos[j]["path"]) or {}).get("total_seconds", 0)
                for j in range(idx + 1, total)
            )
            self._push("onBatchFile", {
                "index": idx,
                "total": total,
                "path": info["path"],
                "name": info["name"],
                "size_mb": info.get("size_mb"),
                "estimate": plan,
                "batch_eta": (plan.get("total_seconds") or 0) + rest_after,
                "batch_elapsed": time.time() - batch_t0,
            })

            def emit(prog: dict, _idx=idx, _total=total, _rest=rest_after, _plan=plan):
                prog["text"] = engine.describe_progress(prog)
                prog["batch_index"] = _idx
                prog["batch_total"] = _total
                # ETA del lote = lo que queda del archivo actual + archivos pendientes
                job_left = prog.get("eta_job")
                if job_left is None:
                    job_left = max(0.0, (_plan.get("total_seconds") or 0) - (prog.get("elapsed") or 0))
                prog["eta_batch"] = job_left + _rest
                self._push("onProgress", prog)

            reporter = engine.ProgressReporter(
                emit=emit, interval=1.0, cancel_event=self._cancel, plan=plan,
            )
            try:
                job = engine.run_job(
                    info["path"], dict(self._config), reporter=reporter, plan=plan,
                    log=lambda msg: self._push("onLog", msg),
                )
                item = {
                    "ok": True,
                    "path": info["path"],
                    "name": info["name"],
                    "kind": job.get("kind") or info.get("kind"),
                    "media_url": self._media_url(info["path"]),
                    "output_path": job["output_path"],
                    "format": job.get("format") or self._config.get("format") or "txt",
                    "segments": job.get("segments") or [],
                    "groups": job["groups"],
                    "speakers": job["speakers"],
                    "elapsed": job.get("elapsed") or reporter.snapshot()["elapsed"],
                }
                results.append(item)
                self._push("onFileDone", item)
            except engine.CancelledError:
                reporter.stop()
                self._push("onCancelled", {"batch": True, "done": len(results), "total": total})
                self._busy = False
                return
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"[:1500]
                results.append({
                    "ok": False, "path": info["path"], "name": info["name"], "error": err,
                })
                self._push("onFileError", {
                    "index": idx, "total": total, "name": info["name"], "error": err,
                })
                # Si es un solo archivo, comportamiento clásico: parar con error
                if total == 1:
                    self._push("onError", err)
                    reporter.stop()
                    self._busy = False
                    return
                # En lote: registrar y seguir con el siguiente
                self._push("onLog", f"✗ Error en {info['name']}: {err.splitlines()[0]}")
            finally:
                reporter.stop()

        self._push("onBatchDone", {
            "results": results,
            "elapsed": time.time() - batch_t0,
            "ok_count": sum(1 for r in results if r.get("ok")),
            "fail_count": sum(1 for r in results if not r.get("ok")),
            "total": total,
        })
        self._busy = False

    # ── Instalación del entorno (primer uso) ────────────────────────────────
    def install_runtime(self):
        if self._busy:
            return {"ok": False, "error": "Hay una tarea en curso."}
        self._cancel.clear()
        self._busy = True
        threading.Thread(target=self._setup_worker, daemon=True).start()
        return {"ok": True}

    def cancel_setup(self):
        self._cancel.set()
        return True

    def _setup_worker(self):
        try:
            res = engine.install_runtime(lambda info: self._push("onSetup", info), self._cancel)
            self._push("onSetupDone", res)
        except engine.CancelledError:
            self._push("onSetupCancelled", True)
        except Exception as exc:  # noqa: BLE001
            self._push("onSetupError", f"{exc}"[:2000])
        finally:
            self._busy = False

    def restart_app(self):
        """Abre otra instancia de la app (ya con todo instalado) y cierra esta."""
        exe = sys.executable
        if os.name == "nt":
            pyw = Path(exe).with_name("pythonw.exe")
            exe = str(pyw if pyw.exists() else exe)
        subprocess.Popen([exe, str(Path(__file__).resolve())], cwd=str(Path(__file__).resolve().parent),
                         close_fds=True)
        self._window.destroy()

    # ── Actualizaciones (GitHub Releases) ───────────────────────────────────
    def check_updates(self, manual: bool = False):
        """
        Comprueba si hay una release más nueva. Si `manual`, empuja el resultado
        a la UI aunque no haya novedades (para el botón «Verificar»).
        """
        if self._updating:
            return {"ok": False, "error": "Hay una actualización en curso."}
        threading.Thread(target=self._check_updates_worker, args=(bool(manual),), daemon=True).start()
        return {"ok": True}

    def _check_updates_worker(self, manual: bool):
        info = engine.check_for_update(APP_VERSION)
        self._pending_update = info if info.get("available") else None
        self._push("onUpdateCheck", {**info, "manual": manual})

    def install_update(self):
        """Descarga el instalador de la última release y lo ejecuta en silencio."""
        if self._busy or self._updating:
            return {"ok": False, "error": "Hay una tarea en curso. Espera a que termine."}
        info = self._pending_update or engine.check_for_update(APP_VERSION)
        self._pending_update = info
        if not info.get("available"):
            return {"ok": False, "error": info.get("error") or "No hay actualizaciones disponibles."}
        if not info.get("download_url"):
            # Hay versión nueva pero sin .exe: abrir la página del release
            url = info.get("html_url") or engine.GITHUB_RELEASES_PAGE
            if isinstance(url, str) and url.startswith("https://github.com/"):
                webbrowser.open(url)
            return {"ok": False, "error": info.get("error") or "Abre la página de releases para descargar."}
        self._cancel.clear()
        self._updating = True
        threading.Thread(target=self._update_worker, args=(info["download_url"],), daemon=True).start()
        return {"ok": True, "latest": info.get("latest"), "size": info.get("size") or 0}

    def cancel_update(self):
        self._cancel.set()
        return True

    def _update_worker(self, url: str):
        try:
            def emit(info: dict):
                self._push("onUpdateProgress", info)

            engine.apply_update(url, emit=emit, cancel_event=self._cancel)
            self._push("onUpdateReady", True)
            # Dar un instante a la UI para mostrar el mensaje y cerrar
            time.sleep(0.8)
            try:
                self._window.destroy()
            except Exception:
                os._exit(0)
        except engine.CancelledError:
            self._push("onUpdateCancelled", True)
        except Exception as exc:  # noqa: BLE001
            self._push("onUpdateError", f"{exc}"[:1500])
        finally:
            self._updating = False

    # ── Controles de ventana (barra de título propia) ───────────────────────
    def win_minimize(self):
        self._window.minimize()

    def win_toggle_maximize(self):
        # pywebview no expone el estado; alternamos con un flag
        if getattr(self, "_maximized", False):
            self._window.restore()
        else:
            self._window.maximize()
        self._maximized = not getattr(self, "_maximized", False)

    def win_close(self):
        self._window.destroy()


def main():
    native = "--native-frame" in sys.argv
    server = get_local_server()
    api = Api(native_frame=native, server=server)

    window = webview.create_window(
        "Transcriptor — Voz a texto con hablantes",
        url=server.base_url + "/",
        js_api=api,
        width=1120,
        height=840,
        min_size=(940, 700),
        background_color="#070b14",
        frameless=not native,
        easy_drag=False,
        text_select=True,
    )
    api._window = window

    def on_loaded():
        # Arrastrar y soltar un archivo sobre la ventana
        try:
            from webview.dom import DOMEventHandler

            def on_drop(e):
                files = (e.get("dataTransfer") or {}).get("files") or []
                if files:
                    path = files[0].get("pywebviewFullPath")
                    if path:
                        api._push("onFileDropped", api.file_info(path))

            window.dom.document.events.drop += DOMEventHandler(on_drop, True, True)
        except Exception as exc:  # noqa: BLE001
            print(f"(arrastrar y soltar no disponible: {exc})")

    window.events.loaded += on_loaded
    webview.start(debug="--debug" in sys.argv)


if __name__ == "__main__":
    main()
