@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
cd /d "%~dp0"
python -c "import yt_dlp, yt_dlp_ejs" 2>nul
if errorlevel 1 python -m pip install -U "yt-dlp[default]"
if errorlevel 1 goto fail
where ffmpeg >nul 2>&1 || goto fail
where ffprobe >nul 2>&1 || goto fail
where node >nul 2>&1 || goto basic
node -e "require('playwright-core')" >nul 2>&1
if errorlevel 1 call npm install --ignore-scripts --no-audit --no-fund --fetch-retries=1
node -e "require('playwright-core')" >nul 2>&1 && goto launch
:basic
echo Dynamic rendering unavailable. Static video discovery is still enabled.
:launch
python app.py --open
if errorlevel 1 goto fail
exit /b
:fail
echo Check Python, yt-dlp, FFmpeg, ffprobe and port 8917. See README.md.
pause
