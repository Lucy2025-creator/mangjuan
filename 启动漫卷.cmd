@echo off
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
    echo Python 3.10 or newer is required.
    pause
    exit /b 1
)
python -c "import requests, lxml, PIL, playwright" >nul 2>&1
if errorlevel 1 python -m pip install -r requirements.txt
if errorlevel 1 (
    pause
    exit /b 1
)
python -c "import json, urllib.request; assert json.load(urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=1)).get('version') == 2" >nul 2>&1
if not errorlevel 1 (
    start "" "http://127.0.0.1:8765/"
    exit /b 0
)
python server.py --open
if errorlevel 1 pause
