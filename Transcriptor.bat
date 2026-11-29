@echo off
rem Abre la interfaz grafica (sin ventana de consola). Requiere haber ejecutado setup.ps1 una vez.
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" app.py
) else (
    echo No se encontro el entorno .venv. Ejecuta primero:  powershell -ExecutionPolicy Bypass -File .\setup.ps1
    pause
)
