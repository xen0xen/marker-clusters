@echo off
cd /d "%~dp0"
echo Installing packages for neural text models (English, German, Japanese)...
.venv\Scripts\python -m pip install -U "transformers>=4.48.0" sentence-transformers
if errorlevel 1 (
  echo [ERROR] Install failed. See the messages above.
) else (
  echo.
  echo Done. Restart the server, then open the Text page.
)
pause
