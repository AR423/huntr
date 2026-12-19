@echo off
REM Get the latest code and first-seen history from GitHub, scan, then open the portal (served locally so the resume tailor works).
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py -3
where git >nul 2>nul && (
  git restore data/state.json >nul 2>nul
  git pull --ff-only --quiet || echo Could not update from GitHub, scanning with the local copy.
)
%PY% -m pip install --quiet --disable-pip-version-check -r requirements.txt || echo Could not install the resume tailor's packages; job search still works.
%PY% aggregate.py
if errorlevel 1 (
  echo.
  echo Aggregator failed. Is Python 3.9+ installed? https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
start "huntr portal (close to stop)" %PY% serve.py
