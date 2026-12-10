@echo off
rem Start Kai from any folder. Usage: kai [work|doctor|...]  (no argument = open the Kai DESKTOP app; it starts its own server.
rem The UI is never opened in a browser: `python -m kai serve` alone refuses browser access unless KAI_ALLOW_BROWSER=1.)
setlocal
if defined KAI_HOME (
  set "APP_HOME=%KAI_HOME%"
) else (
  for %%I in ("%~dp0..\..") do set "APP_HOME=%%~fI"
)
set "MODE=%~1"
if "%MODE%"=="" set "MODE=desktop"
if /i "%MODE%"=="serve" set "MODE=desktop"

rem Ensure Ollama is running (skip if already up)
curl -s -o nul http://localhost:11434/api/tags
if errorlevel 1 (
  echo Starting Ollama...
  start "" /min ollama serve
  timeout /t 3 /nobreak >nul
)

if /i not "%MODE%"=="desktop" goto :cli
set "EXE=%APP_HOME%\src\desktop\target\release\kai.exe"
if not exist "%EXE%" set "EXE=%APP_HOME%\src\desktop\target\debug\kai.exe"
if not exist "%EXE%" goto :nobuild
start "" "%EXE%"
exit /b 0

:nobuild
echo The Kai desktop app is not built. Run: cd /d "%APP_HOME%\src\desktop" ^&^& cargo build
exit /b 1

:cli
cd /d "%APP_HOME%"
"%APP_HOME%\.venv\Scripts\python.exe" -m kai %MODE% %2 %3 %4 %5
endlocal
