@echo off
title RevenueOS
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Open "1 Install.bat" first.
  pause
  exit /b 1
)
echo PostgreSQL will ask for its administrator password. It is used once and not saved.
".venv\Scripts\python.exe" -m revenueos setup
if errorlevel 1 goto end
echo Now your organisation and its first administrator.
".venv\Scripts\python.exe" -m revenueos admin
:end
pause
