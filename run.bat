@echo off
REM Get the latest code and first-seen history from GitHub, scan, then open the portal.
cd /d "%~dp0"
where git >nul 2>nul && (
  git restore data/state.json >nul 2>nul
  git pull --ff-only --quiet || echo Could not update from GitHub, scanning with the local copy.
)
where py >nul 2>nul && (py -3 aggregate.py) || (python aggregate.py)
if errorlevel 1 (
  echo.
  echo Aggregator failed. Is Python 3.9+ installed? https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
start "" "%~dp0portal\index.html"
