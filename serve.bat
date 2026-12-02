@echo off
cd /d "%~dp0"
if not exist settings.bat copy /y settings.example.bat settings.bat >nul
call settings.bat
set PY=marker_cluster.py
if not exist "%PY%" if exist markercluster.py set PY=markercluster.py
if not exist "%PY%" if exist marker-cluster.py set PY=marker-cluster.py
if not exist "%PY%" (
  echo [ERROR] marker_cluster.py not found in this folder.
  pause
  exit /b 1
)
set MC_LOOP=1
:loop
.venv\Scripts\python "%PY%" serve --host 0.0.0.0
if %errorlevel%==3 (
  echo Restarting...
  goto loop
)
pause
