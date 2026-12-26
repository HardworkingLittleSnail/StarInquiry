@echo off
setlocal
cd /d "%~dp0"
set "VENV_PY=.venv312\Scripts\python.exe"
if not exist "%VENV_PY%" goto find_python
"%VENV_PY%" -c "import sys,struct,pip;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>&1
if not errorlevel 1 goto verify_venv
"%VENV_PY%" -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>&1
if errorlevel 1 goto quarantine
"%VENV_PY%" -m ensurepip --upgrade
if not errorlevel 1 goto verify_venv
:quarantine
if exist .venv312 ren .venv312 .venv312-broken-%RANDOM%
if exist .venv312 goto broken
:find_python
where py >nul 2>&1
if errorlevel 1 goto path_python
py -3.12 -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>&1
if errorlevel 1 goto path_python
py -3.12 -m venv .venv312
if errorlevel 1 goto failed
 goto verify_venv
:path_python
where python >nul 2>&1
if errorlevel 1 goto no_python
python -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)" >nul 2>&1
if errorlevel 1 goto no_python
python -m venv .venv312
if errorlevel 1 goto failed
:verify_venv
"%VENV_PY%" -c "import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,12) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 goto broken
"%VENV_PY%" --version
exit /b 0
:no_python
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" goto local_python
where winget >nul 2>&1
if errorlevel 1 goto manual_python
choice /C YN /M "Python 3.12 x64 missing. Install official Python via Windows Package Manager (Internet required)"
if errorlevel 2 goto manual_python
winget install --id Python.Python.3.12 --exact --scope user --architecture x64 --accept-package-agreements --accept-source-agreements --silent
if errorlevel 1 goto manual_python
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" goto local_python
py -3.12 -m venv .venv312
if errorlevel 1 goto manual_python
goto verify_venv
:local_python
"%LocalAppData%\Programs\Python\Python312\python.exe" -m venv .venv312
if errorlevel 1 goto failed
goto verify_venv
:manual_python
echo Python 3.12 x64 required. Install from https://www.python.org/downloads/ and rerun.
exit /b 1
:broken
echo The .venv312 environment is invalid. Close this app and rename .venv312, then retry.
exit /b 1
:failed
echo Failed to create Python 3.12 virtual environment.
exit /b 1
