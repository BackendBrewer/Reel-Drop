@echo off
setlocal
cd /d "%~dp0"
set "dest=%LOCALAPPDATA%\ReelDrop"
if not exist "%dest%\" mkdir "%dest%" || goto fail
set "files=app.py discovery.py media_profiles.py render.cjs package.json test_sources.py index.html style.css reeldrop.js sunset.mp4 sunset.webp sample.mp4 Start.cmd README.md test_worker.py"
if /i "%CD%"=="%dest%" goto run
for %%F in (%files%) do (
 if exist "%dest%\%%F" goto conflict
 if not exist "%%F" goto fail
)
for %%F in (%files%) do copy /-Y "%%F" "%dest%\%%F" || goto fail
:run
call "%dest%\Start.cmd"
exit /b
:conflict
echo A project file already exists in the destination. No files replaced.
pause
exit /b 1
:fail
echo Could not install. Extract the complete ZIP and check destination permissions.
pause
exit /b 1
