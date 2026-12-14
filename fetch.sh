#!/bin/bash
# Import markers without the browser. Options can be passed, e.g.  ./fetch.sh --limit 100   or   ./fetch.sh --flips
. "$(dirname "$0")/common.sh"
load_settings; find_main; need_venv
exec .venv/bin/python "$PY" fetch "$@"
