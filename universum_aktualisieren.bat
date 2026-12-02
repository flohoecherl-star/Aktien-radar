@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
set PYTHONPATH=src
python -m aktien_radar.universe
pause
