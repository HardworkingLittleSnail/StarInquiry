@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title StarInquiry - Setup and repair
call ensure-python312.bat
if errorlevel 1 goto failed
".venv312\Scripts\python.exe" scripts\startup.py --setup
if errorlevel 1 goto failed
exit /b 0
:failed
echo Setup could not start. Close the old application and check Python / docs\INSTALL.md.
pause
exit /b 1
