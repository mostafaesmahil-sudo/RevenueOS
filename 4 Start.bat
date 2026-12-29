@echo off
title RevenueOS
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Open "1 Install.bat" first.
  pause
  exit /b 1
)
start "" /min cmd /c "timeout /t 5 >nul & start http://127.0.0.1:5720"
".venv\Scripts\python.exe" -m revenueos serve
pause
