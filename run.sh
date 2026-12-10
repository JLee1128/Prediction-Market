#!/usr/bin/env bash
# One-click start (Mac/Linux): creates a virtual env the first time, then runs the app.
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
source .venv/bin/activate
pip install -q -r requirements.txt
python app.py
