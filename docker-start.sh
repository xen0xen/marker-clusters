#!/bin/sh
# What the container runs (see docs/DOCKER.md): the first import when there are no markers yet, then the server.
# The setup page only opens on the computer itself, so in a container the Stash address comes from STASH_URL / STASH_API_KEY.
cd "$(dirname "$0")" || exit 1
if python -c 'import sys, firstrun; sys.exit(0 if firstrun.needs_setup("cache") else 1)'; then
  echo "First start: importing markers from ${STASH_URL:-http://localhost:9999}"
  python marker_cluster.py fetch || { echo "Import failed: check STASH_URL and STASH_API_KEY."; exit 1; }
fi
exec python marker_cluster.py serve --host 0.0.0.0
