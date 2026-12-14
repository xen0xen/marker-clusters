#!/bin/bash
# Optional: the neural text models (English, German, Japanese) for the Text page
. "$(dirname "$0")/common.sh"
need_venv
echo "Installing packages for neural text models (English, German, Japanese)..."
if .venv/bin/python -m pip install -U "transformers>=4.48.0" sentence-transformers; then
  echo; echo "Done. Restart the server, then open the Text page."
else
  echo "[ERROR] Install failed. See the messages above."; exit 1
fi
