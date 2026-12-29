@echo off
title RevenueOS
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Open "1 Install.bat" first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m revenueos try
if errorlevel 1 pause
