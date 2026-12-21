@echo off
REM Get the latest code and results from GitHub, scan, then open the portal (served locally so the resume tailor works).
REM First run also schedules a hidden scan at 8 AM and 8 PM (Windows task "huntr scan").
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
where git >nul 2>nul && (
  %PY% scheduled_scan.py --catch-up
  git checkout -- data/jobs.json portal/data.js >nul 2>nul
  git pull --rebase --autostash --quiet || echo Could not update from GitHub, scanning with the local copy.
)
%PY% -m pip install --quiet --disable-pip-version-check -r requirements.txt || echo Could not install the resume tailor's packages; job search still works.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_schedule.ps1"
%PY% aggregate.py
if errorlevel 1 (
  echo.
  echo Aggregator failed. Is Python 3.9+ installed? https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
start "huntr portal (close to stop)" %PY% serve.py
