@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv312\Scripts\python.exe" (
 echo Please run start.bat to install Python dependencies first.
 pause
 exit /b 1
)
echo Close the running StarInquiry backend before continuing.
choice /C YN /M "Restore missing bundled source summaries without deleting existing data"
if errorlevel 2 exit /b 0
".venv312\Scripts\python.exe" scripts\repair_knowledge.py
set "RC=%ERRORLEVEL%"
pause
exit /b %RC%
