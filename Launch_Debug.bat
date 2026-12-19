@echo off
cd /d "%~dp0"
set "VENV=%~dp0.venv\Scripts"
if not exist "%VENV%\python.exe" call "%~dp0Setup.bat"
cd /d "%~dp0"
if not exist "%VENV%\python.exe" exit /b 1
"%VENV%\python.exe" "app.py"
pause
