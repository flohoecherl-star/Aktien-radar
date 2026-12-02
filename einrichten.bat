@echo off
REM Einmalig ausfuehren: legt eine Python-Umgebung an und installiert alles.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python fehlt. Bitte von https://www.python.org/downloads/ installieren und "Add to PATH" anhaken. & pause & exit /b 1)
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist .env copy .env.example .env
echo.
echo Fertig. Oeffne jetzt die Datei ".env" und trage deine Schluessel ein.
pause
