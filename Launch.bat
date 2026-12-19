@echo off
cd /d "%~dp0"
set "VENV=%~dp0.venv\Scripts"
if not exist "%VENV%\pythonw.exe" call "%~dp0Setup.bat"
cd /d "%~dp0"
if not exist "%VENV%\pythonw.exe" exit /b 1
start "" "%VENV%\pythonw.exe" "app.py"
