# Shared by the .command (macOS) and .sh (Linux) scripts. Not meant to be run on its own.
cd "$(dirname "$0")" || exit 1
# settings.sh holds your own settings; it is made from the template once and never overwritten
[ -f ./settings.sh ] || { [ -f ./settings.example.sh ] && cp ./settings.example.sh ./settings.sh; }
pause() { [ -t 0 ] || return 0; case "$0" in *.sh) return 0;; esac; echo; read -r -n 1 -s -p "Press any key to close this window..."; echo; }
load_settings() {
  if [ -f ./settings.sh ]; then . ./settings.sh; else echo "[WARN] settings.sh not found; using defaults."; fi
}
find_main() {
  PY=""
  for c in marker_cluster.py markercluster.py marker-cluster.py; do
    if [ -f "$c" ]; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then echo "[ERROR] marker_cluster.py not found in this folder."; pause; exit 1; fi
}
need_venv() {
  if [ ! -x .venv/bin/python ]; then echo "[ERROR] Run setup.${0##*.} first."; pause; exit 1; fi
}
# keep the Mac awake while a long job runs (caffeinate ships with macOS)
awake() { if command -v caffeinate >/dev/null 2>&1; then caffeinate -i "$@"; else "$@"; fi; }
export PYTORCH_ENABLE_MPS_FALLBACK=1
