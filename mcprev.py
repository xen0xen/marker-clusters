"""Marker Clusters' own thumbnail videos.

For the Markers list ("Play rated"), where a whole page of thumbnails plays at once, Stash's marker
previews are bigger than needed. For rated markers Marker Clusters makes its own tiny mp4 from the
original video: 15 seconds from the marker time, shorter side at most 240 px (426x240 for 16:9), 15 fps,
H.264, no sound, "faststart" so playback can begin before the whole file is in. They are made one at a
time in the background (at a lower CPU priority) and kept in <cache>/mcprev, and served at
/tpreview/<id>.mp4 (falling back to Stash's preview until made). Marker details and battles keep using
Stash's previews.
Greyed-out duds (rated 5 or less with 3+ losses) don't play, so their videos are deleted and not made again
until they stop being duds.
Each video's scene / start / end is kept in keys.json; when the marker is changed in Stash (moved or
made longer or shorter), the old video is dropped and, for rated markers, made again.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
import json

LENGTH = 15.0        # seconds from the marker time
SHORT_SIDE = 240     # px, the shorter side
FPS = 15             # plenty for a thumbnail, and half the decoding of 30 fps
SPEC = f"{SHORT_SIDE}p-15s-crf28-an-{FPS}fps"   # when this changes, previews made the old way are made again
LIMIT = 3 << 30      # keep the folder under about 3 GB (least recently made go first)


def mkey(m):
    """What the video was cut from: scene, start, end"""
    return f"{m.get('scene_id')}|{round(float(m.get('seconds') or 0), 2)}|{m.get('end_seconds')}"


class MCPreviews:
    def __init__(self, app):
        self.app = app
        self.dir = Path(app.cache.root) / "mcprev"
        self.dir.mkdir(exist_ok=True)
        for f in self.dir.glob("*.part.mp4"):   # left over from a stop in the middle
            try:
                f.unlink()
            except OSError:
                pass
        spec = self.dir / "spec.txt"
        old = spec.read_text().strip() if spec.exists() else ""
        self.remake = False
        if old != SPEC:   # made with other settings: make them again
            self.remake = any(self.dir.glob("*.mp4"))
            for f in self.dir.glob("*.mp4"):
                try:
                    f.unlink()
                except OSError:
                    pass
            spec.write_text(SPEC)
        self.ids = {f.stem for f in self.dir.glob("*.mp4")}
        self.keys_path = self.dir / "keys.json"
        try:
            self.keys = json.loads(self.keys_path.read_text())
        except Exception:
            self.keys = {}
        self.queue = deque()
        self.current = None
        self.last_error = ""
        self.done_now = 0
        self.lock = threading.Lock()
        self.wake = threading.Event()
        threading.Thread(target=self._worker, daemon=True, name="mcprev").start()
        if self.remake and getattr(app, "mcprev_auto", True):
            rated = [k for k, v in app.meta.items() if v.get("rating") is not None]
            self.enqueue(sorted(rated, key=lambda k: -(app.meta[k].get("rating") or 0)))
        self.check(app.markers)

    def save_keys(self):
        try:
            tmp = self.keys_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.keys))
            os.replace(tmp, self.keys_path)
        except OSError:
            pass

    def check(self, markers):
        """After the marker list is read again: drop videos whose marker moved or changed length in Stash, and remake them for rated markers"""
        by_id = {m["id"]: m for m in markers}
        stale = []
        with self.lock:
            for mid in list(self.ids):
                m = by_id.get(mid)
                if m is None or m.get("deleted"):
                    continue
                k = mkey(m)
                old = self.keys.get(mid)
                if old is None:          # made before keys were kept: take it as current
                    self.keys[mid] = k
                elif old != k:
                    stale.append(mid)
            for mid in stale:
                try:
                    self.path(mid).unlink()
                except OSError:
                    pass
                self.ids.discard(mid)
                self.keys.pop(mid, None)
        self.save_keys()
        if stale:
            print(f"MC previews: {len(stale)} marker(s) changed in Stash, their videos will be made again", flush=True)
            if getattr(self.app, "mcprev_auto", True):
                meta = getattr(self.app, "meta", {})
                self.enqueue([mid for mid in stale if (meta.get(mid) or {}).get("rating") is not None], front=True)
        return len(stale)

    # ── queue ──
    def has(self, mid):
        return str(mid) in self.ids

    def path(self, mid):
        return self.dir / f"{mid}.mp4"

    def dud(self, mid):
        f = getattr(self.app, "is_dud", None)
        return bool(f and f(mid))

    def drop(self, ids):
        """Delete these markers' videos (and take them out of the queue)"""
        ids, n = {str(x) for x in ids}, 0
        with self.lock:
            self.queue = deque(x for x in self.queue if x not in ids)
            for mid in ids & self.ids:
                try:
                    self.path(mid).unlink()
                except OSError:
                    pass
                self.ids.discard(mid); self.keys.pop(mid, None); n += 1
        if n:
            self.save_keys()
            self.app.meta_ver = getattr(self.app, "meta_ver", 0) + 1
        return n

    def enqueue(self, ids, front=False):
        n = 0
        with self.lock:
            queued = set(self.queue)
            for mid in ids:
                mid = str(mid)
                if mid in self.ids or mid in queued or mid == self.current or self.dud(mid):
                    continue
                (self.queue.appendleft if front else self.queue.append)(mid)
                queued.add(mid)
                n += 1
        if n:
            self.wake.set()
        return n

    def status(self):
        with self.lock:
            return {"made": len(self.ids), "queued": len(self.queue), "current": self.current,
                    "error": self.last_error, "auto": bool(getattr(self.app, "mcprev_auto", True)),
                    "length": LENGTH, "short_side": SHORT_SIDE}

    # ── worker ──
    def _worker(self):
        while True:
            self.wake.wait(60)
            self.wake.clear()
            while True:
                with self.lock:
                    if not self.queue:
                        self.current = None
                        break
                    mid = self.current = self.queue.popleft()
                m = next((x for x in self.app.markers if x["id"] == mid), None)
                if m is None or m.get("deleted") or self.dud(mid):
                    continue
                err = self.make(m)
                with self.lock:
                    if err:
                        self.last_error = f"marker {mid}: {err}"
                    else:
                        self.ids.add(mid)
                        self.keys[mid] = mkey(m)
                        self.done_now += 1
                        self.app.meta_ver = getattr(self.app, "meta_ver", 0) + 1
                if not err:
                    self.trim()
                    self.save_keys()

    def make(self, m):
        ff = self.app.find_ffmpeg()
        if not ff:
            return "ffmpeg not found"
        start = float(m.get("seconds") or 0)
        end = m.get("end_seconds")
        dur = LENGTH
        if end and float(end) - start >= 3:
            dur = min(LENGTH, float(end) - start)
        src = m.get("path") or ""
        args = self.app.args
        if not (src and os.path.isfile(src)):   # Stash on another computer: read the original over Stash's stream
            src = f"{args.stash_url.rstrip('/')}/scene/{m['scene_id']}/stream"
            if args.api_key:
                src += f"?apikey={args.api_key}"
        out = self.path(m["id"])
        tmp = out.with_suffix(".part.mp4")
        s = SHORT_SIDE
        vf = f"scale='if(gt(iw,ih),-2,min({s},iw))':'if(gt(iw,ih),min({s},ih),-2)',fps={FPS}"
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", src, "-t", f"{dur:.3f}",
               "-map", "0:v:0", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
               "-profile:v", "main", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)]
        kw = {"creationflags": 0x00004000} if os.name == "nt" else {"preexec_fn": lambda: os.nice(10)}   # below normal priority
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, **kw)
        except Exception as e:
            p, err = None, str(e)
        if p is not None and p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
            os.replace(tmp, out)
            return ""
        if p is not None:
            err = ((p.stderr or "").strip().splitlines()[-1:] or [f"exit {p.returncode}"])[0]
        try:
            tmp.unlink()
        except OSError:
            pass
        return err[:200]

    def trim(self):
        files = sorted(self.dir.glob("*.mp4"), key=lambda f: f.stat().st_mtime)
        files = [f for f in files if not f.name.endswith(".part.mp4")]
        total = sum(f.stat().st_size for f in files)
        while files and total > LIMIT:
            f = files.pop(0)
            total -= f.stat().st_size
            try:
                f.unlink()
                self.ids.discard(f.stem)
                self.keys.pop(f.stem, None)
            except OSError:
                pass
