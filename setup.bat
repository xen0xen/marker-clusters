@echo off
cd /d "%~dp0"
rem settings.bat holds your own settings; it is made from the template once and never overwritten
if not exist settings.bat copy /y settings.example.bat settings.bat >nul
where py >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found. Install Python 3.12 from https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
if not exist .venv (
  py -3.12 -m venv .venv || py -3 -m venv .venv
)
if not exist .venv\Scripts\python.exe (
  echo [ERROR] Could not create .venv
  pause
  exit /b 1
)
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
) else (
  echo.
  echo Setup finished. Next: edit settings.bat if needed, then run fetch_test.bat
)
pause
