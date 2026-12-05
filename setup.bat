@echo off
cd /d "%~dp0"
rem settings.bat holds your own settings; it is made from the template once and never overwritten
if not exist settings.bat copy /y settings.example.bat settings.bat >nul

rem Python comes from uv, kept in this folder (tools\): nothing is installed for the rest of the PC.
set "TOOLS=%~dp0tools"
set "UV_PYTHON_INSTALL_DIR=%TOOLS%\python"
set "UV="
if exist "%TOOLS%\uv.exe" set "UV=%TOOLS%\uv.exe"
if not defined UV if exist "%TOOLS%\bin\uv.exe" set "UV=%TOOLS%\bin\uv.exe"
if exist .venv\Scripts\python.exe goto venv_ok
if not defined UV (
  echo Getting uv, which brings its own Python for Marker Clusters...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$env:UV_INSTALL_DIR='%TOOLS%'; $env:UV_NO_MODIFY_PATH='1'; irm https://astral.sh/uv/install.ps1 | iex"
  if exist "%TOOLS%\uv.exe" set "UV=%TOOLS%\uv.exe"
  if exist "%TOOLS%\bin\uv.exe" set "UV=%TOOLS%\bin\uv.exe"
)
if defined UV (
  "%UV%" venv --seed --python 3.12 .venv
)
if exist .venv\Scripts\python.exe goto venv_ok
rem uv did not work (offline, blocked download...): an installed Python, as before
where py >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Could not get Python. Check the internet connection and run setup.bat again,
  echo         or install Python 3.12 from https://www.python.org/downloads/windows/ and run setup.bat again.
  pause
  exit /b 1
)
py -3.12 -m venv .venv || py -3 -m venv .venv
if not exist .venv\Scripts\python.exe (
  echo [ERROR] Could not create .venv
  pause
  exit /b 1
)
:venv_ok
.venv\Scripts\python -m pip install --upgrade pip
rem PyTorch: asks whether to use an NVIDIA graphics card (CUDA). Run setup.bat again to change the choice.
.venv\Scripts\python setup_torch.py
if errorlevel 1 (
  echo [ERROR] PyTorch install failed. See the messages above.
  pause
  exit /b 1
)
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 (
  echo [ERROR] Install failed. See the messages above.
  pause
  exit /b 1
)
echo.
echo Setup finished. Starting Marker Clusters: the browser opens the setup page.
echo Next time, start it with serve.bat, or from Stash once the plugin is added.
start "Marker Clusters" "%~dp0serve.bat"
timeout /t 5 >nul
