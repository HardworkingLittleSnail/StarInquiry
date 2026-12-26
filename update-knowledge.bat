@echo off
setlocal
cd /d "%~dp0"
call ensure-python312.bat
if errorlevel 1 goto failed
set "VENV_PY=.venv312\Scripts\python.exe"
"%VENV_PY%" scripts\install_dependencies.py core
if errorlevel 1 goto failed
"%VENV_PY%" scripts\import_knowledge.py
if errorlevel 1 goto failed
pause
exit /b 0
:failed
echo Some knowledge packages were not imported. Check the report and keep failed packages in knowledge\inbox.
pause
exit /b 1
