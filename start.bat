@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
title StarInquiry 5.7 - Local deployment
call ensure-python312.bat
if errorlevel 1 goto failed
".venv312\Scripts\python.exe" scripts\startup.py
if errorlevel 1 goto failed
exit /b 0
:failed
echo Startup failed. See docs\INSTALL.md and data\wizard-install.log.
pause
exit /b 1
