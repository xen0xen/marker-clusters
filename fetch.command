#!/bin/bash
# Options can be passed from Terminal, e.g.  ./fetch.command --flips
. "$(dirname "$0")/common.sh"
load_settings; find_main; need_venv
awake .venv/bin/python "$PY" fetch "$@"
pause
