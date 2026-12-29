REM Developer-only: starts the Vite/API development workflow. The installed Tauri app does not use this script.
@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\install.ps1 first.
  pause
  exit /b 1
)
start "NOVA API" .venv\Scripts\python.exe -m uvicorn api:app --host 127.0.0.1 --port 8765
timeout /t 2 /nobreak >nul
cd frontend
if not exist node_modules (
  echo Frontend dependencies missing. Run npm install in frontend first.
  pause
  exit /b 1
)
npm run dev -- --host 127.0.0.1
