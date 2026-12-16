@echo off
REM Refresh job data, then open the portal in your default browser.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 aggregate.py) || (python aggregate.py)
if errorlevel 1 (
  echo.
  echo Aggregator failed. Is Python 3.9+ installed? https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
start "" "%~dp0portal\index.html"
