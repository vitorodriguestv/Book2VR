@echo off
rem The old window of Book2VR.
cd /d "%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" app.py --classic
