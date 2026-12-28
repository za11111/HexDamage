@echo off
cd /d "%~dp0"
py -3 app.py
if errorlevel 1 (
  echo.
  echo Cannot start the tool. Please install Python 3 and try again.
  pause
)
