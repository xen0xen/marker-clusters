#!/bin/bash
. "$(dirname "$0")/common.sh"
# Python comes from uv, kept in this folder (tools/): nothing is installed for the rest of the Mac.
TOOLS="$PWD/tools"
export UV_PYTHON_INSTALL_DIR="$TOOLS/python"
UV=""
for c in "$TOOLS/uv" "$TOOLS/bin/uv"; do [ -x "$c" ] && UV="$c" && break; done
if [ ! -x .venv/bin/python ]; then
  if [ -z "$UV" ]; then
    echo "Getting uv, which brings its own Python for Marker Clusters..."
    curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$TOOLS" UV_NO_MODIFY_PATH=1 sh
    for c in "$TOOLS/uv" "$TOOLS/bin/uv"; do [ -x "$c" ] && UV="$c" && break; done
  fi
  [ -n "$UV" ] && "$UV" venv --seed --python 3.12 .venv
fi
if [ ! -x .venv/bin/python ]; then
  # uv did not work (offline, blocked download...): an installed Python, as before
  PYBIN=""
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PYBIN="$c"; break
    fi
  done
  if [ -z "$PYBIN" ]; then
    echo "[ERROR] Could not get Python. Check the internet connection and run setup.command again,"
    echo "        or install Python 3.12 from https://www.python.org/downloads/macos/ and run it again."
    pause; exit 1
  fi
  echo "Using $($PYBIN --version) ($(command -v $PYBIN))"
  "$PYBIN" -m venv .venv || { echo "[ERROR] Could not create .venv"; pause; exit 1; }
fi
.venv/bin/python -m pip install --upgrade pip
if .venv/bin/python -m pip install -r requirements.txt; then
  echo; echo "Setup finished. Starting Marker Clusters: the browser opens the setup page."
  echo "Next time, start it with serve.command, or from Stash once the plugin is added."
  open -a Terminal "$PWD/serve.command" 2>/dev/null || echo "Now double-click serve.command."
else
  echo "[ERROR] Install failed. See the messages above."
  pause
fi
