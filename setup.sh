#!/bin/bash
# Install once:  ./setup.sh    (run it again to change the CPU / graphics card choice)
. "$(dirname "$0")/common.sh"
# Python comes from uv, kept in this folder (tools/): nothing is installed for the rest of the system.
TOOLS="$PWD/tools"
export UV_PYTHON_INSTALL_DIR="$TOOLS/python"
UV=""
for c in "$TOOLS/uv" "$TOOLS/bin/uv"; do [ -x "$c" ] && UV="$c" && break; done
if [ ! -x .venv/bin/python ]; then
  if [ -z "$UV" ]; then
    echo "Getting uv, which brings its own Python for Marker Clusters..."
    if command -v curl >/dev/null 2>&1; then get="curl -LsSf"; else get="wget -qO-"; fi
    $get https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$TOOLS" UV_NO_MODIFY_PATH=1 sh
    for c in "$TOOLS/uv" "$TOOLS/bin/uv"; do [ -x "$c" ] && UV="$c" && break; done
  fi
  [ -n "$UV" ] && "$UV" venv --seed --python 3.12 .venv
fi
if [ ! -x .venv/bin/python ]; then
  # uv did not work (offline, blocked download...): an installed Python
  PYBIN=""
  for c in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PYBIN="$c"; break
    fi
  done
  if [ -z "$PYBIN" ]; then
    echo "[ERROR] Could not get Python. Check the internet connection and run ./setup.sh again,"
    echo "        or install Python 3.10 or later with your package manager and run it again."
    exit 1
  fi
  echo "Using $($PYBIN --version) ($(command -v "$PYBIN"))"
  "$PYBIN" -m venv .venv || { echo "[ERROR] Could not create .venv (on Debian / Ubuntu: sudo apt install python3-venv)"; exit 1; }
fi
.venv/bin/python -m pip install --upgrade pip
# PyTorch first: the CPU build unless you choose the graphics card (a plain install would bring the large GPU build)
if .venv/bin/python setup_torch.py && .venv/bin/python -m pip install -r requirements.txt; then
  command -v ffmpeg >/dev/null 2>&1 || echo "Note: ffmpeg was not found. Install it with your package manager for clips and playing markers."
  echo; echo "Setup finished. Start Marker Clusters with ./serve.sh and finish the setup in the browser."
else
  echo "[ERROR] Install failed. See the messages above."; exit 1
fi
