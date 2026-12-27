@echo off
rem Opens spotify-to-yt-music-new. The first start installs what it needs into .venv, in this folder.
cd /d "%~dp0"
if exist ".venv\Scripts\spotify-to-yt-music-new.exe" goto run
where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
py -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 (
  echo Python 3.10 or newer is needed. Get it from https://www.python.org/downloads/
  pause
  exit /b 1
)
echo First start: installing what it needs. This takes a minute.
py -m venv .venv && .venv\Scripts\python -m pip install --quiet --disable-pip-version-check -e .
if errorlevel 1 (
  echo Install failed. Check your internet connection and run this again.
  pause
  exit /b 1
)
:run
if "%~1"=="" (start "" ".venv\Scripts\pythonw.exe" -m spotify_to_yt_music_new) else (".venv\Scripts\python.exe" -m spotify_to_yt_music_new %*)
