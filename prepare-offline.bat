@echo off
setlocal
cd /d "%~dp0"
call ensure-python312.bat
if errorlevel 1 goto failed
if not exist models\*.gguf goto no_models
.venv312\Scripts\python.exe scripts\install_dependencies.py download
if errorlevel 1 goto failed
echo Copy the full project including wheelhouse-py312, models and runtime to the target Windows x64 PC.
echo Do not copy .venv312; use Python 3.12 x64 there. Test offline before competition.
pause
exit /b 0
:no_models
echo Run install-models.bat first.
:failed
echo Offline preparation incomplete. Check messages above.
pause
exit /b 1
