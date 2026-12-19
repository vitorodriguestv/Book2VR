@echo off
cd /d "%~dp0"
set "APP_DIR=%~dp0"
set "TARGET=%APP_DIR%Launch.bat"
set "ICON=%APP_DIR%assets\app_icon.ico"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$desk = [Environment]::GetFolderPath('Desktop'); " ^
  "$s1 = $ws.CreateShortcut((Join-Path $desk 'Book2VR.lnk')); " ^
  "$s1.TargetPath = '%TARGET%'; $s1.WorkingDirectory = '%APP_DIR%'; $s1.IconLocation = '%ICON%,0'; $s1.WindowStyle = 7; $s1.Save(); " ^
  "$start = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'; " ^
  "$s2 = $ws.CreateShortcut((Join-Path $start 'Book2VR.lnk')); " ^
  "$s2.TargetPath = '%TARGET%'; $s2.WorkingDirectory = '%APP_DIR%'; $s2.IconLocation = '%ICON%,0'; $s2.WindowStyle = 7; $s2.Save();"

echo Desktop and Start Menu shortcuts for Book2VR created.
pause
