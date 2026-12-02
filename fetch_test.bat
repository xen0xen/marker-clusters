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
echo Fetching the first 100 markers as a test...
.venv\Scripts\python "%PY%" fetch --limit 100
pause
