#!/bin/bash
. "$(dirname "$0")/common.sh"
PYBIN=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    PYBIN="$c"; break
  fi
done
if [ -z "$PYBIN" ]; then
  echo "[ERROR] Python 3.10 or later not found. Install Python 3.12 from https://www.python.org/downloads/macos/"
  pause; exit 1
fi
echo "Using $($PYBIN --version) ($(command -v $PYBIN))"
if [ ! -d .venv ]; then "$PYBIN" -m venv .venv || { echo "[ERROR] Could not create .venv"; pause; exit 1; }; fi
.venv/bin/python -m pip install --upgrade pip
if .venv/bin/python -m pip install -r requirements.txt; then
  echo; echo "Setup finished. Next: edit settings.sh if needed, then run fetch_test.command"
else
  echo "[ERROR] Install failed. See the messages above."
fi
pause
