@echo off
setlocal
cd /d "%~dp0"
call ensure-python312.bat
if errorlevel 1 goto failed
".venv312\Scripts\python.exe" scripts\setup_models.py --generator-only --quality q4
if errorlevel 1 goto failed
echo Generator verified. Close old app and run start.bat.
pause
exit /b 0
:failed
echo Generator unavailable. See data\setup-models.log. Retry preserves valid partial files.
pause
exit /b 1
