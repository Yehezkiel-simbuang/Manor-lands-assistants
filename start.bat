@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python -c "import fastapi, uvicorn, httpx, numpy, PIL, winrt.windows.media.ocr" 2>nul || .venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m app.main
if errorlevel 1 pause
