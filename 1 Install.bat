@echo off
title RevenueOS - install
cd /d "%~dp0"
echo This prepares RevenueOS in this folder. It needs internet once.
where py >nul 2>nul && (py -3.13 -m venv .venv) || (python -m venv .venv)
if not exist ".venv\Scripts\python.exe" (
  echo Python 3.13 was not found. Install it from https://www.python.org/downloads/ then run this again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-locked.txt
if errorlevel 1 (
  echo The packages could not be installed. Check the internet connection, then run this again.
  pause
  exit /b 1
)
echo.
echo Ready. Now open "2 Try with invented data.bat".
pause
