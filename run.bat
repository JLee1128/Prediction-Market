@echo off
REM One-click start (Windows): creates a virtual env the first time, then runs the app.
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate
pip install -q -r requirements.txt
python app.py
