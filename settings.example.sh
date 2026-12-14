# ---- Edit these two lines (any text editor; TextEdit on a Mac) ----
# Stash address as seen from this computer
export STASH_URL=http://localhost:9999
# API key. Leave empty if your Stash has no username/password.
export STASH_API_KEY=

# Optional: ffmpeg used to cut original-quality clips. Leave empty to find it automatically
# (PATH, or the copy Stash uses). Example: export FFMPEG=/opt/homebrew/bin/ffmpeg or /usr/bin/ffmpeg
export FFMPEG=

# Optional: the port Marker Clusters listens on (default 8766; use another if a different program has it). If you change it, also set the
# address in the Marker Clusters plugin in Stash.
export MC_PORT=
# Optional: Stash's generated folder as this computer sees it, when Stash runs in Docker or elsewhere (sprite images are
# then read from its vtt folder instead of downloaded). Empty = ask Stash. off = always download.
export STASH_GENERATED=
