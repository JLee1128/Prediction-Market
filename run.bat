@echo off
REM ============================================================
REM  One-click start for WINDOWS. Double-click this file,
REM  or type  .\run.bat  in PowerShell  /  run.bat  in Command Prompt.
REM  (run.sh is the Mac/Linux version - it does not work on Windows.)
REM ============================================================
cd /d "%~dp0"

REM Find Python: try "py" (the Windows launcher) first, then "python".
set PY=
where py >nul 2>nul && set PY=py
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" (
  echo.
  echo  Python was not found. Install it from https://www.python.org/downloads/
  echo  and tick "Add python.exe to PATH" on the first install screen.
  echo.
  pause
  exit /b 1
)

REM First run only: make a private Python environment in .venv
if not exist .venv (
  echo Setting up for the first time, this takes a minute...
  %PY% -m venv .venv || (echo Could not create .venv & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
python -m pip install -q -r requirements.txt || (echo Package install failed & pause & exit /b 1)

echo.
echo  Open http://127.0.0.1:5000 in your browser. Press Ctrl+C here to stop.
echo.
python app.py
pause
