#!/bin/bash
# Start Marker Clusters:  ./serve.sh    (Ctrl+C stops it)
. "$(dirname "$0")/common.sh"
load_settings; find_main; need_venv
export MC_LOOP=1
while true; do
  .venv/bin/python "$PY" serve --host 0.0.0.0
  code=$?
  if [ "$code" -eq 3 ]; then echo "Restarting..."; continue; fi
  exit "$code"
done
