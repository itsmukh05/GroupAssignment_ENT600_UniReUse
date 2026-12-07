@echo off
REM UniReUse launcher for Windows. Double-click this file.
REM   run.bat          -> only this computer
REM   run.bat --lan    -> share on your Wi-Fi
cd /d "%~dp0"

set PY=
where py >nul 2>nul && set PY=py -3
if "%PY%"=="" where python >nul 2>nul && set PY=python
if "%PY%"=="" (
  echo Python 3.9+ was not found. Install it from https://www.python.org/downloads/
  echo IMPORTANT: tick "Add python.exe to PATH" in the installer, then run this again.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Setting up UniReUse for the first time ^(needs internet, about a minute^)...
  %PY% -m venv .venv || (echo Could not create the virtual environment. & pause & exit /b 1)
  ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
  ".venv\Scripts\python.exe" -m pip install --quiet -r requirements.txt || (echo Install failed - check your internet connection. & pause & exit /b 1)
)

".venv\Scripts\python.exe" run.py %*
pause
