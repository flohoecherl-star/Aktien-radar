@echo off
cd /d "%~dp0"
call .venv\Scripts\activate.bat
set PYTHONPATH=src
streamlit run src\aktien_radar\dashboard.py
