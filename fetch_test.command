#!/bin/bash
. "$(dirname "$0")/common.sh"
load_settings; find_main; need_venv
echo "Fetching the first 100 markers as a test..."
awake .venv/bin/python "$PY" fetch --limit 100
pause
