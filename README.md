# Transcriptor de Audio/Video con Identificación de Hablantes

Programa que:
1. **Lee** archivos de audio (MP3, WAV, FLAC, M4A…) o video (MP4, MKV, AVI, MOV…)
2. **Extrae el audio** del video automáticamente con FFmpeg
3. **Transcribe** el contenido a texto usando OpenAI Whisper (vía WhisperX)
4. **Diferencia a los hablantes** por tono de voz (*speaker diarization*) con pyannote.audio

---

## Requisitos previos

### 1. Python 3.10, 3.11 o 3.12
Descarga desde https://www.python.org/downloads/

> **Importante:** Python 3.13 o superior **no** es compatible todavía (`whisperx`, `ctranslate2` y `pyannote` no publican paquetes para esas versiones). Si tienes una versión más nueva, instala 3.12 en paralelo; ambas pueden convivir.

### 2. FFmpeg
Necesario para extraer audio de archivos de video.

**Windows:**
1. Descarga desde https://ffmpeg.org/download.html (versión "essentials_build")
2. Descomprime y copia el contenido a `C:\ffmpeg\`
3. Agrega `C:\ffmpeg\bin` a la variable de entorno `PATH`:
   - Busca "Variables de entorno" en el menú Inicio
   - En "Variables del sistema" → `Path` → Nuevo → `C:\ffmpeg\bin`
4. Verifica: abre una terminal nueva y escribe `ffmpeg -version`

### 3. Dependencias de Python
Abre una terminal en esta carpeta y ejecuta (Windows / PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

O simplemente ejecuta `.\setup.ps1`, que hace lo mismo y detecta GPU automáticamente.

> **GPU (opcional, mucho más rápido):** Si tienes una GPU NVIDIA, instala PyTorch con CUDA antes del resto:
> ```powershell
> pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu121
> pip install -r requirements.txt
> ```

### 4. Token de HuggingFace (para identificar hablantes)

La identificación de hablantes usa modelos de `pyannote.audio`. Para usarlos:

1. Crea una cuenta gratuita en https://huggingface.co
2. Acepta los términos de uso de estos modelos (es obligatorio):
   - https://huggingface.co/pyannote/speaker-diarization-3.1
   - https://huggingface.co/pyannote/segmentation-3.0
3. Genera un **Access Token** en https://huggingface.co/settings/tokens
4. Usa el token con el argumento `--hf-token` al ejecutar el programa

> Sin el token, el programa transcribe el texto pero **no** diferenciará hablantes.

---

## Uso

### Sintaxis general
```
python transcriber.py <archivo> [opciones]
```

### Ejemplos

**Transcripción simple (sin identificar hablantes):**
```bash
python transcriber.py entrevista.mp4 --model small --language es
```

**Con identificación de hablantes:**
```bash
python transcriber.py entrevista.mp4 --hf-token hf_XXXXXXXXXX --language es
```

**Podcast con 2 personas, salida en JSON:**
```bash
python transcriber.py podcast.mp3 --hf-token hf_XXXXXXXXXX --max-speakers 2 --format json
```

**Reunión larga, modelo más preciso, subtítulos SRT:**
```bash
python transcriber.py reunion.mp4 --model large-v3 --hf-token hf_XXXXXXXXXX --format srt --output subtitulos.srt
```

**Audio ya en WAV, detectar idioma automáticamente:**
```bash
python transcriber.py grabacion.wav --hf-token hf_XXXXXXXXXX
```

---

## Opciones disponibles

| Opción | Valores | Descripción |
|--------|---------|-------------|
| `--model` | `tiny` `base` `small` `medium` `large-v2` `large-v3` | Tamaño del modelo Whisper. Más grande = más preciso y lento. **Recomendado:** `small` o `medium` |
| `--language` | `es`, `en`, `fr`, `pt`… | Idioma del audio. Se detecta automáticamente si no se especifica |
| `--hf-token` | `hf_XXXX` | Token de HuggingFace para identificación de hablantes |
| `--min-speakers` | número | Mínimo de hablantes esperados |
| `--max-speakers` | número | Máximo de hablantes esperados (ayuda a mejorar la precisión) |
| `--format` | `txt` `json` `srt` | Formato del archivo de salida |
| `--output` | ruta | Ruta del archivo de salida (por defecto usa el nombre del input) |
| `--keep-audio` | — | No elimina el archivo WAV temporal extraído del video |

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

## Solución de problemas

**`ModuleNotFoundError: No module named 'whisperx'`**
```bash
pip install whisperx
```

**`ffmpeg not found`**
- Verifica que FFmpeg esté instalado y en el PATH
- Abre una terminal nueva después de modificar el PATH

**La diarización no funciona / error con pyannote**
- Confirma que aceptaste los términos de uso en HuggingFace (ver paso 4 del setup)
- Verifica que el token sea correcto
- Prueba con `--max-speakers 2` si sabes cuántas personas hay

**El programa es muy lento**
- Usa un modelo más pequeño: `--model tiny` o `--model base`
- Si tienes GPU NVIDIA, instala PyTorch con CUDA (ver sección de instalación)

**Idioma detectado incorrectamente**
- Especifica el idioma manualmente: `--language es`
