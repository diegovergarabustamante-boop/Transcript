# Transcriptor de Audio/Video con Identificación de Hablantes

> **In English:** Windows desktop app that transcribes audio and video files and tells
> the speakers apart (*speaker diarization*). It extracts audio with FFmpeg, transcribes
> with OpenAI Whisper (via WhisperX) and identifies speakers with pyannote.audio, running
> on NVIDIA GPU (CUDA) or CPU. HTML/CSS/JS interface with pywebview, a queue for several
> files with time estimates, history and a viewer with video playback. Exports TXT, JSON
> or SRT subtitles. Ships as a Windows installer that downloads PyTorch and the AI models
> on first run, with auto-update from GitHub Releases.
>
> **Tech stack:** Python, PyTorch, WhisperX, pyannote.audio, FFmpeg, pywebview,
> Hugging Face, Inno Setup.

![Resultado con hablantes identificados y renombrados](docs/screenshot-result.png)

| Elegir archivos y ajustes | Cola con estimación de tiempo |
|---|---|
| ![Pantalla principal](docs/screenshot-main.png) | ![Cola de archivos](docs/screenshot-queue.png) |

*Capturas de la interfaz con datos de ejemplo.*

Programa con menú interactivo que:
1. **Lee** archivos de audio (MP3, WAV, FLAC, M4A…) o video (MP4, MKV, AVI, MOV…)
2. **Extrae el audio** del video automáticamente con FFmpeg
3. **Transcribe** el contenido a texto usando OpenAI Whisper (vía WhisperX)
4. **Diferencia a los hablantes** por la voz (*speaker diarization*) con pyannote.audio

---

## Enlaces rápidos

| Para qué | Enlace |
|----------|--------|
| Descargar Python 3.12 | https://www.python.org/downloads/ |
| Descargar FFmpeg (Windows) | https://ffmpeg.org/download.html |
| Crear cuenta en HuggingFace | https://huggingface.co/join |
| Crear el token de acceso | https://huggingface.co/settings/tokens |
| Aceptar términos: modelo de hablantes (principal) | https://huggingface.co/pyannote/speaker-diarization-community-1 |
| Aceptar términos: modelo de hablantes (compatibilidad) | https://huggingface.co/pyannote/speaker-diarization-3.1 |
| Aceptar términos: modelo de segmentación | https://huggingface.co/pyannote/segmentation-3.0 |

---

## Instalación

### Opción A — Instalador (recomendado para cualquier persona)

1. Descarga el instalador desde la [última release en GitHub](https://github.com/diegovergarabustamante-boop/Transcript/releases) (`Transcriptor-Setup-…exe`).
2. Haz doble clic. Se instala **sin permisos de administrador** en tu carpeta de usuario.
3. Abre **Transcriptor** desde el acceso directo del escritorio o del menú Inicio.
4. La primera vez verás **“Un último paso antes de empezar”**: pulsa **Instalar componentes**.
   - Descarga sola PyTorch (con GPU NVIDIA si la hay, o CPU si no), WhisperX y FFmpeg.
   - Son unos **1–4 GB** y tarda **10–25 min** según tu internet y si tienes GPU. Solo ocurre una vez.
5. Cuando termine, pulsa **Reiniciar y empezar**.

> Windows puede mostrar “editor desconocido” (SmartScreen) porque el instalador aún no está firmado. Pulsa **Más información → Ejecutar de todas formas**.

### Actualizaciones automáticas

La app consulta las [releases de GitHub](https://github.com/diegovergarabustamante-boop/Transcript/releases) al arrancar:

- Si hay una versión nueva, aparece un **banner arriba**: *Nueva actualización disponible*.
- En la barra de título tienes **Buscar actualizaciones** para comprobar cuando quieras.
- **Actualizar ahora** descarga el instalador y lo aplica solo (sin que tengas que ir a la web). Tus componentes de IA (PyTorch, etc.) se conservan.

Solo hace falta internet. La configuración y el token no se tocan.

### Opción B — Desde el código (desarrolladores)

#### 1. Python 3.10, 3.11 o 3.12
Descarga desde https://www.python.org/downloads/

> **Importante:** Python 3.13 o superior **no** es compatible todavía (`whisperx`, `ctranslate2` y `pyannote` no publican paquetes para esas versiones). Si tienes una versión más nueva, instala 3.12 en paralelo; ambas pueden convivir.

#### 2. FFmpeg
Necesario para extraer audio de archivos de video.

**Con winget (recomendado en Windows):**
```powershell
winget install --id Gyan.FFmpeg -e
```

#### 3. Dependencias de Python
```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

O a mano:
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> **GPU NVIDIA:** `pip install torch==2.8.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128`

### Token de HuggingFace (para identificar hablantes)

Sin este paso el programa transcribe, pero **no** diferencia hablantes (todo sale como un solo hablante).

1. Crea una cuenta gratuita: https://huggingface.co/join
2. **Acepta los términos de uso** de estos tres modelos. Inicia sesión y pulsa **"Agree and access repository"** en cada uno (es obligatorio):
   - https://huggingface.co/pyannote/speaker-diarization-community-1
   - https://huggingface.co/pyannote/speaker-diarization-3.1
   - https://huggingface.co/pyannote/segmentation-3.0
3. Crea un **Access Token** en https://huggingface.co/settings/tokens
   - Tipo *Read* sirve. Si eliges *Fine-grained*, activa **"Read access to contents of all public gated repos you can access"**.
4. Copia el token (empieza con `hf_`). Lo pegarás en el programa la primera vez (ver abajo).

---

## Uso

### Interfaz gráfica (recomendada)

- **Con el instalador:** abre **Transcriptor** desde el escritorio o el menú Inicio.
- **Desde el código:** haz doble clic en **`Transcriptor.bat`** (o `python app.py` con el entorno activado).

1. Arriba a la izquierda defines dos carpetas (botón **Cambiar**; **Abrir** las muestra en el Explorador):
   - **Carpeta con tus videos y audios:** sus archivos aparecen en una lista (con búsqueda). Haz clic en uno para elegirlo; los que ya tienen transcripción muestran **✓ transcrito**.
   - **Las transcripciones se guardan en:** por defecto `Documentos\Transcripciones`. Si ya existe un archivo con ese nombre no lo pisa: crea `nombre (2).txt`.
   - ¿Un archivo que no está en la carpeta? Arrástralo a la franja inferior de la lista o haz clic para buscarlo.
2. Ajusta modelo, idioma, formato y cantidad de hablantes en el panel derecho.
3. Pulsa el botón del token para ver la guía paso a paso (con los enlaces) y verificar que tu cuenta tiene acceso a los modelos.
4. Pulsa **Iniciar transcripción**: verás el porcentaje por etapa, el tiempo transcurrido y un registro en vivo. Puedes cancelar en cualquier momento.
5. Al terminar verás la transcripción con un color por hablante, y podrás copiarla o abrir el archivo.

### Consola

#### 1. Iniciar el programa
```powershell
.\.venv\Scripts\Activate.ps1
python transcriber.py
```

Aunque ejecutes `python` con otra versión, el programa se relanza solo con el Python del `.venv`.

### 2. Menú principal

```
[1] Seleccionar archivo y transcribir
[2] Configuración  (modelo, idioma, formato, hablantes...)
[3] Configurar Token HuggingFace
[4] Salir
```

### 3. Primera vez: configura el token
1. Elige **[3] Configurar Token HuggingFace** → **Ingresar token ahora**.
2. Pega tu token `hf_...` y responde `s` para guardarlo (queda en `.hf_token`, que no se sube a git).
3. En las próximas sesiones se carga solo.

### 4. Transcribir
1. Elige **[1] Seleccionar archivo y transcribir** y escoge el archivo de audio o video.
2. Revisa la configuración y confirma con **Iniciar transcripción**.
3. Al terminar, el resultado se guarda **junto al archivo original**, con el mismo nombre y la extensión del formato elegido (`.txt`, `.json` o `.srt`). Verás una vista previa en pantalla.

### Opciones del menú **[2] Configuración**

| Opción | Valores | Descripción |
|--------|---------|-------------|
| Modelo Whisper | `tiny` `base` `small` `medium` `large-v2` `large-v3` | Más grande = más preciso y lento. **Recomendado:** `small` o `medium` |
| Idioma | `es`, `en`, `fr`, `pt`… o automático | Se detecta solo si no se especifica; fijarlo mejora la precisión |
| Token HuggingFace | `hf_XXXX` | Necesario para identificar hablantes |
| Formato de salida | `txt` `json` `srt` | Formato del archivo resultante |
| Máx. / Mín. hablantes | número o Auto | Si sabes cuántas personas hablan (por ejemplo 2), indicarlo mejora la precisión |
| Carpeta inicial | ruta | Carpeta donde el programa busca los archivos |

---

## Formatos de salida

### TXT (por defecto)
```
[00:00] SPEAKER_00: Buenos días a todos, comenzamos la reunión.

[00:05] SPEAKER_01: Perfecto, yo quería hablar sobre el presupuesto del Q2.

[00:12] SPEAKER_00: Claro, adelante.
```

### JSON
```json
[
  {
    "speaker": "SPEAKER_00",
    "start": 0.0,
    "end": 4.8,
    "text": "Buenos días a todos, comenzamos la reunión."
  },
  ...
]
```

### SRT (subtítulos)
```
1
00:00:00,000 --> 00:00:04,800
[SPEAKER_00] Buenos días a todos, comenzamos la reunión.
```

---

## Guía de selección del modelo

| Modelo | VRAM/RAM | Velocidad | Precisión | Recomendado para |
|--------|----------|-----------|-----------|-----------------|
| `tiny` | ~1 GB | Muy rápido | Básica | Pruebas rápidas |
| `base` | ~1 GB | Rápido | Buena | Audio claro, idioma fácil |
| `small` | ~2 GB | Moderado | Muy buena | **Uso general** |
| `medium` | ~5 GB | Lento | Excelente | Audio difícil, múltiples idiomas |
| `large-v3` | ~10 GB | Muy lento | Máxima | Máxima precisión |

---

## Construir el instalador (solo quien empaqueta)

Requisitos: Inno Setup 6 (`winget install JRSoftware.InnoSetup`) e internet la primera vez.

```powershell
powershell -ExecutionPolicy Bypass -File installer\build.ps1
```

Genera `dist\Transcriptor-Setup-<versión>.exe` (~12 MB). El `.exe` es ligero: las dependencias de IA las descarga la propia app en el primer arranque.

La versión sale de `APP_VERSION` en `engine.py`.

### Publicar una release (para que la app se actualice sola)

1. Sube el cambio de versión a `main`.
2. Genera el instalador con `installer\build.ps1`.
3. En GitHub → **Releases → Draft a new release**:
   - Tag: `v0.2.0` (misma versión que `APP_VERSION`, con `v`).
   - Adjunta el archivo `dist\Transcriptor-Setup-0.2.0.exe` (el nombre debe empezar por `Transcriptor-Setup-` y terminar en `.exe`).
4. Publica la release. Las instalaciones anteriores verán el aviso y podrán actualizarse solas.

---

## Solución de problemas

**La primera instalación de componentes falla**
- Necesitas internet estable. Vuelve a abrir la app y pulsa **Reanudar** o **Reintentar**: lo ya descargado se conserva.
- Si no abre la ventana: instala [WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/).

**`pip install` falla con `ctranslate2` / "No matching distribution"**
- Estás usando Python 3.13 o superior. Instala Python 3.12 y usa `.\setup.ps1`.

**`ModuleNotFoundError: No module named 'whisperx'`**
- Activa el entorno: `.\.venv\Scripts\Activate.ps1`, o ejecuta `.\setup.ps1`.

**`ffmpeg not found`**
- Instálalo con `winget install --id Gyan.FFmpeg -e` y abre una terminal nueva.

**Todo sale como un solo hablante (`HABLANTE` o `SPEAKER_00`)**
- Falta el token, o tu cuenta no aceptó los términos de los modelos. Revisa el paso 4 de la instalación y acepta **los tres** enlaces.
- El programa muestra un mensaje en rojo ("✗ La identificación de hablantes falló") con el motivo.
- Si sabes cuántas personas hablan, fija **Máx./Mín. hablantes** en la configuración.

**Error 403 / "gated repo" / "Cannot access gated repo"**
- Inicia sesión en HuggingFace con la **misma cuenta** que generó el token y pulsa "Agree and access repository" en los tres modelos.
- Si el token es *fine-grained*, activa el permiso de leer repos *gated*.

**El programa es muy lento**
- Usa un modelo más pequeño (`tiny` o `base`).
- Con GPU NVIDIA, instala PyTorch con CUDA (ver instalación).

**Idioma detectado incorrectamente**
- Fíjalo manualmente en **[2] Configuración → Idioma**.
