@echo off
rem ---- Edit these two lines ----
rem Stash address as seen from this PC
set STASH_URL=http://localhost:9999
rem API key. Leave empty if your Stash has no username/password.
set STASH_API_KEY=

rem Optional: ffmpeg used to cut original-quality clips. Leave empty to find it automatically
rem (PATH, or the copy Stash uses). Example: set FFMPEG=C:\Users\you\.stash\ffmpeg.exe
set FFMPEG=

rem Optional: the port Marker Clusters listens on (default 8766; use another if a different program has it). If you change it, also set the
rem address in the Marker Clusters plugin in Stash.
set MC_PORT=
rem Optional: Stash's generated folder as this PC sees it, when Stash runs in Docker or elsewhere (sprite images are
rem then read from its vtt folder instead of downloaded). Empty = ask Stash. off = always download.
set STASH_GENERATED=
