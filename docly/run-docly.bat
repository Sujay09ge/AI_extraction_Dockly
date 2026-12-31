@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Creating Docly Python environment...
  py -3 -m venv .venv
  if errorlevel 1 goto :error
)

if not exist ".venv\.docly-deps-installed" (
  echo Installing Docly dependencies...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  if errorlevel 1 goto :error
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :error
  type nul > ".venv\.docly-deps-installed"
)

if not exist ".env" (
  echo Creating .env from .env.example. Edit SMTP and ADMIN_EMAILS before signing in.
  copy ".env.example" ".env" >nul
)

if not exist "data" mkdir data
if not exist "uploads" mkdir uploads

rem When running directly on Windows, Ollama is normally reachable on localhost.
rem Preserve a custom endpoint from .env, but translate the Docker-only hostname.
for /f "tokens=1,* delims==" %%A in ('findstr /b /i "OLLAMA_BASE_URL=" .env') do set "OLLAMA_BASE_URL=%%B"
if not defined OLLAMA_BASE_URL set "OLLAMA_BASE_URL=http://localhost:11434"
if /i "%OLLAMA_BASE_URL%"=="http://host.docker.internal:11434" set "OLLAMA_BASE_URL=http://localhost:11434"

echo Starting Docly on http://127.0.0.1:8000
".venv\Scripts\python.exe" -m uvicorn main:app --host 127.0.0.1 --port 8000
pause
exit /b 0

:error
echo Docly could not be started. Check that Python 3 is installed.
pause
exit /b 1
