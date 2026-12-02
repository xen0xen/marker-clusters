#!/bin/bash
. "$(dirname "$0")/common.sh"
load_settings; find_main; need_venv
export MC_LOOP=1
while true; do
  awake .venv/bin/python "$PY" serve --host 0.0.0.0
  code=$?
  if [ "$code" -eq 3 ]; then echo "Restarting..."; continue; fi
  break
done
pause
