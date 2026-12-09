"""Automatic updates, driven by the Marker Clusters plugin in Stash.

The plugin's hooks tell this server when markers or scenes change in Stash (POST /api/hook).
Each step can be switched on or off in Settings → Automation:

  marker_fetch   fetch changed markers (the same as Fetch from Stash)
  gen_previews   ask Stash to generate previews for new / moved markers (only those markers)
  scene_list     refresh the scene list used by Scenes and Sprites
  sprite_vec     vectorize the sprites of scenes added to Stash (once Stash has generated them)

Clustering is never run automatically.

Stash has no hook for "generating finished". So while something is waiting for Stash to generate
(markers that still show "Pending Generate", new scenes without sprites), this asks Stash's job queue
every 30 s, and goes on when its jobs are done. Nothing is polled while nothing is waiting.
"""
import json
import os
import sys
import threading
import time

from marker_cluster import log, read_json, write_json

DEFAULTS = {"marker_fetch": True, "gen_previews": False, "scene_list": True, "sprite_vec": False}
# Sprite vectorizing (Settings): CPU threads (0 all, -1 half) and the background schedule: off / night (hours from-to) /
# idle (minutes without mouse or keyboard on this PC), a few scenes at a time with a pause between
SV = {"sv_threads": 2, "sv_mode": "off", "sv_from": 1, "sv_to": 7, "sv_idle": 10, "sv_chunk": 20,
      "sv_sprites": True, "sv_text": True,
      "sv_new": "now"}   # new scenes (sprite_vec on): "now" as soon as Stash made their sprites, or "sched": in the schedule's time   # what the schedule does: sprites not done yet; semantic search kept up to date
MISSING_RETRY = 7 * 24 * 3600   # s: a scene marked "no sprite" is tried again by the schedule after this long
TEXT_BG_THREADS = 1       # the schedule's semantic search update: one core, whatever the CPU setting (user)
TEXT_EVERY = 20 * 3600   # s: the schedule updates semantic search at most this often (Stash has no notice for text edits)
SV_PAUSE = int(os.environ.get("MC_SV_PAUSE", 120))   # s between two batches
SV_CHECK = 30                                       # s between looks at the schedule
QUIET = int(os.environ.get("MC_AUTO_QUIET", 20))         # s without new notices before acting (markers are often added in a row)
MAX_DELAY = 120     # s: act at the latest this long after the first notice
JOB_POLL = int(os.environ.get("MC_AUTO_POLL", 30))      # s between job-queue checks while waiting for Stash to generate
WAIT_LIMIT = 24 * 3600
SEEN_GRACE = 120   # an empty job queue that never showed a job: go on after this long (the work may be done already)


class Auto:
    def __init__(self, app):
        self.app = app
        self.path = app.cache.root / "auto.json"
        d = read_json(self.path, {})
        self.opts = {**DEFAULTS, **SV, **d.get("opts", {})}
        self.sv_next = time.time() + min(60, SV_PAUSE)   # the background schedule starts a minute after the server
        self.sv_check = 0.0
        self.sv_left = None               # scenes not vectorized yet (refreshed by the schedule)
        self.sv_stopping = False
        self.pending_scenes = set(d.get("pending_scenes", []))     # new scenes waiting for sprites (until vectorized)
        self.sprite_tries = dict(d.get("sprite_tries", {}))        # scene → vectorizing runs started for it
        self.last_hook = d.get("last_hook")                         # {"t", "type", "id"}
        self.lock = threading.Lock()
        self.ev = {"markers": set(), "gen": set(), "scenes": set(), "new_scenes": set(), "first": 0.0, "last": 0.0}
        self.want_fetch = False          # a fetch is due (started as soon as no fetch is running)
        self.fetch_was_running = False
        self.fetch_seq = 0               # +1 per finished fetch (any fetch), so pages can notice
        self.pending_markers = set()     # still "Pending Generate" after the last fetch
        self.fetch_after_jobs = False    # we asked Stash to generate: fetch once its jobs are done
        self.wait_since = None
        self.job_seen = False
        self.next_poll = 0.0
        self.last_poll = None            # when Stash's job queue was last checked (and what it said)
        self.history = d.get("history", [])[-30:]
        # after a restart: pick up what was waiting (new scenes for sprites, markers for previews) once the server
        # has settled, by looking at what exists now rather than at Stash's job queue
        try:
            self.pending_markers = set(read_json(app.cache.root / "pending_previews.json", []))
        except Exception:
            pass
        self.resume_at = time.time() + 30 if self.pending_scenes or self.pending_markers else None
        threading.Thread(target=self._loop, daemon=True).start()

    # ── settings / state ──
    def _save(self):
        write_json(self.path, {"opts": self.opts, "pending_scenes": sorted(self.pending_scenes), "sprite_tries": self.sprite_tries,
                               "last_hook": self.last_hook, "history": self.history[-30:]})

    def note(self, msg):
        log("[auto] " + msg)
        self.history.append({"t": time.strftime("%m-%d %H:%M"), "msg": msg})
        self.history = self.history[-30:]
        self._save()

    def set_opts(self, new):
        with self.lock:
            for k in DEFAULTS:
                if k in new:
                    self.opts[k] = bool(new[k])
            for k, v in new.items():   # sprite vectorizing: checked values only
                if k == "sv_mode" and v in ("off", "night", "idle"):
                    self.opts[k] = v
                elif k in ("sv_sprites", "sv_text"):
                    self.opts[k] = bool(v)
                elif k == "sv_new" and v in ("now", "sched"):
                    self.opts[k] = v
                elif k in SV and k not in ("sv_mode", "sv_sprites", "sv_text", "sv_new"):
                    try:
                        v = int(v)
                    except (TypeError, ValueError):
                        continue
                    ok = {"sv_threads": (-1, 64), "sv_from": (0, 23), "sv_to": (0, 23), "sv_idle": (1, 240), "sv_chunk": (1, 500)}[k]
                    if ok[0] <= v <= ok[1]:
                        self.opts[k] = v
            self.sv_check = 0.0
            if not self.opts["sprite_vec"]:
                self.pending_scenes.clear()
            self._save()

    def status(self):
        waiting = []
        if self.fetch_after_jobs and self.opts["marker_fetch"]:
            waiting.append("Stash generating previews")
        if self.pending_markers and self.opts["marker_fetch"]:
            waiting.append(f"{len(self.pending_markers)} markers without previews")
        if self.pending_scenes and self.opts["sprite_vec"]:
            waiting.append(f"{len(self.pending_scenes)} new scenes without sprites")
        e = self.ev
        queued = len(e["markers"]) + len(e["scenes"])
        job, tj = self.app.sprite_job, self.app.text_job
        if not job.running():
            try:
                self.sv_left = len(self._sv_todo())
            except Exception:
                pass
        sv = {"left": self.sv_left, "running": job.running() or tj.running(), "text": tj.running(),
              "bg": bool((job.running() and job.opts.get("bg")) or (tj.running() and tj.opts.get("bg"))),
              "pc_time": time.strftime("%H:%M"), "text_built": self._text_last()[1],
              "open": self._sv_open(), "idle_s": idle_seconds(), "idle_ok": idle_seconds() is not None,
              "threads": TEXT_BG_THREADS if (tj.running() and tj.opts.get("bg")) else self.sv_threads(), "stopping": bool(self.sv_stopping and (job.running() or tj.running()))}
        return {"opts": self.opts, "last_hook": self.last_hook, "fetch_seq": self.fetch_seq, "sv": sv,
                "queued": queued, "act_in": max(0, int(min(e["last"] + QUIET, e["first"] + MAX_DELAY) - time.time())) if queued else None,
                "want_fetch": self.want_fetch, "waiting": waiting,
                "polling": bool(self.wait_since), "last_poll": self.last_poll,
                "history": list(reversed(self.history[-12:]))}

    # ── notices from the Stash plugin ──
    def hook(self, data):
        typ = str(data.get("type") or "")
        hid = str(data.get("id") or "")
        fields = data.get("fields") or []
        now = time.time()
        with self.lock:
            self.last_hook = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "type": typ, "id": hid}
            if typ == "Test":
                self.note("Test notice from the Stash plugin received")
                return
            e = self.ev
            if typ.startswith("SceneMarker."):
                e["markers"].add(hid)
                if typ.endswith(".Create.Post") or (typ.endswith(".Update.Post") and "seconds" in fields):
                    e["gen"].add(hid)      # a new marker, or one moved to another time: needs a new preview
            elif typ.startswith("Scene."):
                e["scenes"].add(hid)
                if typ.endswith(".Create.Post"):
                    e["new_scenes"].add(hid)
            else:
                return
            if not e["first"]:
                e["first"] = now
            e["last"] = now
        self._save_soon()

    def _save_soon(self):
        try:
            self._save()
        except Exception:
            pass

    # ── worker ──
    def _loop(self):
        while True:
            time.sleep(3)
            try:
                self._tick()
            except Exception as ex:   # never let the worker die
                log(f"[auto] error: {ex}")

    def _tick(self):
        app, now = self.app, time.time()
        # a fetch (automatic or from the UI) has just finished
        running = app.fetch.running()
        if self.fetch_was_running and not running:
            self.fetch_seq += 1
            if app.fetch.code == 0:
                self.pending_markers = set(read_json(app.cache.root / "pending_previews.json", []))
                if self.pending_markers and self.opts["marker_fetch"]:
                    self._start_wait()
        self.fetch_was_running = running

        if now >= self.sv_check:
            self.sv_check = now + SV_CHECK
            self._sv_tick(now)

        # act on notices once they have quietened down
        e = self.ev
        if e["first"] and (now - e["last"] >= QUIET or now - e["first"] >= MAX_DELAY):
            with self.lock:
                markers, gen, scenes, new_scenes = e["markers"], e["gen"], e["scenes"], e["new_scenes"]
                self.ev = {"markers": set(), "gen": set(), "scenes": set(), "new_scenes": set(), "first": 0.0, "last": 0.0}
            self._act(markers, gen, scenes, new_scenes)

        if self.want_fetch and not running and not app.fetch.running():
            self.want_fetch = False
            try:
                app.fetch.start(app, {})
                self.fetch_was_running = True
                self.note("Fetching changed markers")
            except Exception as ex:
                self.note(f"Could not start the fetch: {ex}")

        if self.resume_at and now >= self.resume_at:   # after a restart
            self.resume_at = None
            if self.pending_scenes and self.opts["sprite_vec"]:
                self.note(f"Picking up {len(self.pending_scenes)} new scene(s) still waiting for sprites")
                self._try_sprites()
            if self.pending_markers and self.opts["marker_fetch"]:
                self._start_wait()

        # waiting for Stash to finish generating
        if self.wait_since and now >= self.next_poll:
            self.next_poll = now + JOB_POLL
            self._poll_jobs()

    def _act(self, markers, gen, scenes, new_scenes):
        o = self.opts
        asked = bool(gen and o["gen_previews"] and self._generate(sorted(gen, key=lambda x: int(x) if x.isdigit() else 0)))
        if markers and o["marker_fetch"]:
            if asked:
                self.fetch_after_jobs = True    # fetch when the previews exist, not before
            else:
                self.want_fetch = True
        if scenes and (o["scene_list"] or o["sprite_vec"]):
            self._refresh_scenes(f"{len(scenes)} scene(s) changed")
        if new_scenes and o["sprite_vec"]:
            self.pending_scenes |= new_scenes
            self._save()
            self._try_sprites()

    def _stash(self):
        from marker_cluster import Stash
        return Stash(self.app.args.stash_url, self.app.args.api_key)

    def _generate(self, ids):
        video = getattr(self.app, "preview_kind", "webp") == "video"
        inp = {"markerIDs": ids, "markers": video, "markerImagePreviews": True, "markerScreenshots": True, "overwrite": False}
        try:
            self._stash().gql("mutation($i: GenerateMetadataInput!) { metadataGenerate(input: $i) }", {"i": inp})
            self.note(f"Asked Stash to generate previews for {len(ids)} marker(s)")
            self._start_wait()
            self.job_seen = True     # our job is queued: an empty queue means it is done
            return True
        except Exception as ex:
            self.note(f"Could not ask Stash to generate previews: {ex}")
            return False

    def _refresh_scenes(self, why):
        import argparse
        import sprites as sp
        a = self.app.args
        try:
            sp.cmd_scenes(argparse.Namespace(stash_url=a.stash_url, api_key=a.api_key, cache_dir=str(self.app.cache.root)))
            self.note(f"Scene list refreshed ({why})")
        except Exception as ex:
            self.note(f"Could not refresh the scene list: {ex}")

    def _new_wait(self):
        """New scenes wait for the background schedule's time (Settings → Background work → New scenes)"""
        return self.opts.get("sv_new") == "sched" and self.opts.get("sv_mode", "off") != "off" and not self._sv_open()

    def _try_sprites(self):
        """Vectorize the waiting new scenes whose sprites exist now; keep waiting for the rest"""
        import sprites as sp
        app = self.app
        if not self.pending_scenes:
            return
        if app.sprite_job.running():
            self._start_wait()
            return
        scenes = {s["id"]: s for s in read_json(sp.root(app.cache.root) / "scenes.json", {}).get("scenes", [])}
        gone = {sid for sid in self.pending_scenes if sid not in scenes}
        if gone:   # deleted or not in the list
            self.pending_scenes -= gone
        # a scene leaves the queue when its vectors are there, not when a run starts (a run cut short by a restart,
        # a crash or a network error tries it again); after three runs without vectors it is given up
        index = read_json(sp.model_dir(app.cache.root, app.cache.model, app.cache.pretrained) / "index.json", {})
        done = {sid for sid in self.pending_scenes if (index.get(sid) or {}).get("n") and not index[sid].get("missing")}
        given_up = {sid for sid in self.pending_scenes - done if self.sprite_tries.get(sid, 0) >= 3}
        if done or given_up:
            self.pending_scenes -= done | given_up
            for sid in done | given_up:
                self.sprite_tries.pop(sid, None)
            if given_up:
                self.note(f"Gave up on {len(given_up)} new scene(s) after three tries (Sprite search prep can still do them)")
        stash = self._stash()
        ready = []
        for sid in sorted(self.pending_scenes):
            vtt = scenes[sid].get("vtt")
            data = stash.get_bytes(vtt) if vtt else None
            if data and b"-->" in data:
                ready.append(sid)
        if ready and self._new_wait():   # ready, but they go in the schedule's time
            if getattr(self, "_told_wait", None) != len(ready):
                self._told_wait = len(ready)
                self.note(f"{len(ready)} new scene(s) ready: vectorized in the background time")
            if len(ready) < len(self.pending_scenes):
                self._start_wait()   # the others still wait for Stash
            return
        self._told_wait = None
        if ready:
            self.sprite_start(ready, {"count": len(ready), "force": False, "auto": True}, "queue_auto.json")
            for sid in ready:
                self.sprite_tries[sid] = self.sprite_tries.get(sid, 0) + 1
            self.note(f"Vectorizing sprites of {len(ready)} new scene(s)")
        self._save()
        if self.pending_scenes:
            self._start_wait()

    def _start_wait(self):
        if not self.wait_since:
            self.wait_since = time.time()
            self.wait_origin = getattr(self, "wait_origin", None) or self.wait_since   # for the 24 h limit
            self.job_seen = False
            self.next_poll = time.time() + 5

    def _poll_jobs(self):
        need_m = (bool(self.pending_markers) or self.fetch_after_jobs) and self.opts["marker_fetch"]
        need_s = bool(self.pending_scenes) and self.opts["sprite_vec"]
        if not (need_m or need_s):
            self.wait_since = self.wait_origin = None
            self.grace = SEEN_GRACE
            return
        if time.time() - (getattr(self, "wait_origin", None) or self.wait_since) > WAIT_LIMIT:
            self.note("Stopped waiting for Stash to generate (24 h). A new change in Stash starts it again")
            self.wait_since = self.wait_origin = None
            return
        try:
            jobs = self._stash().gql("{ jobQueue { id status } }").get("jobQueue") or []
        except Exception as ex:
            self.last_poll = {"t": time.strftime("%H:%M:%S"), "jobs": None, "error": str(ex)[:120]}
            return
        active = [j for j in jobs if j.get("status") in ("READY", "RUNNING", "STOPPING")]
        self.last_poll = {"t": time.strftime("%H:%M:%S"), "jobs": len(active)}
        if active:
            self.job_seen = True
            self.grace = SEEN_GRACE
            return
        grace = getattr(self, "grace", SEEN_GRACE)
        if not self.job_seen and time.time() - self.wait_since < grace:
            return    # Stash hasn't started generating yet (or did it all before we looked: see below)
        # The queue is empty. Either its jobs are done, or they ran and ended before we ever saw them (a restart,
        # a short job): after SEEN_GRACE go on anyway; what is ready is used, the rest keeps waiting
        # Stash's jobs are done: go on. Without a job ever seen, the next such check waits twice as long (up to 30 min),
        # so scenes whose sprites never come are not asked about every two minutes
        if not self.job_seen:
            self.grace = min(1800, grace * 2)
        self.wait_since = None
        if need_m:
            self.note("Stash finished its jobs: fetching the markers that were waiting for previews")
            self.want_fetch = True
            self.fetch_after_jobs = False
        if need_s:
            self._refresh_scenes("Stash finished its jobs")
            self._try_sprites()

    # ── sprite vectorizing: CPU use and the background schedule ──
    def sv_threads(self):
        """The thread cap for the image model: the setting, with -1 = half the cores and 0 = no cap"""
        n = int(self.opts.get("sv_threads", 2))
        if n == -1:
            return max(1, (os.cpu_count() or 2) // 2)
        return max(0, n)

    def sprite_start(self, ids, opts, qname, extra=(), full=False):
        """Start a sprite vectorizing run (Sprite search prep, new scenes, the background schedule): low priority, with
        the CPU cap from Settings, and a stop file the schedule can use to end it between scenes. full: a run started by
        hand with Full power: normal priority, no cap (as before 1.48.81)"""
        import sprites as sp
        from marker_cluster import HERE
        app = self.app
        r = sp.root(app.cache.root)
        q = r / qname
        write_json(q, list(ids))
        prefix = (json.loads(os.environ["MARKER_CLUSTER_SPRITE_CMD"]) if os.environ.get("MARKER_CLUSTER_SPRITE_CMD")
                  else [sys.executable, str(HERE / "sprites.py")])
        th = 0 if full else self.sv_threads()
        cmd = prefix + ["--stash-url", app.args.stash_url, "--cache-dir", str(app.cache.root), "build",
                        "--ids-file", str(q), "--model", app.cache.model, "--pretrained", app.cache.pretrained,
                        "--threads", str(th), "--stop-file", str(r / "stop.flag")] + list(extra)
        self.sv_stopping = False
        app.sprite_job.start_cmd(app, cmd, opts, threads=th, low=not full)

    def _sv_open(self):
        """Is it the background schedule's time now?"""
        o = self.opts
        if o.get("sv_mode") == "night":
            h, a, b = time.localtime().tm_hour, int(o["sv_from"]), int(o["sv_to"])
            return a <= h < b if a < b else (h >= a or h < b) if a != b else True
        if o.get("sv_mode") == "idle":
            s = idle_seconds()
            return s is not None and s >= int(o["sv_idle"]) * 60
        return False

    def _sv_todo(self, retry=False):
        """Scenes with no sprite vectors yet, newest first. retry: also scenes marked "no sprite" a week ago or more
        (Stash may have made their sprites since), after all the others"""
        import sprites as sp
        app = self.app
        scenes = read_json(sp.root(app.cache.root) / "scenes.json", {}).get("scenes", [])
        index = read_json(sp.model_dir(app.cache.root, app.cache.model, app.cache.pretrained) / "index.json", {})
        todo = [s["id"] for s in scenes if s.get("vtt") and s.get("sprite") and s["id"] not in index]
        if retry:
            old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - MISSING_RETRY))
            todo += [s["id"] for s in scenes if s.get("vtt") and (index.get(s["id"]) or {}).get("missing")
                     and (index[s["id"]].get("t") or "") <= old]
        return todo

    def text_start(self, model, opts, full=False, threads=None):
        """Start a semantic search build (Semantic search prep or the schedule), like sprite_start"""
        import text_embed as te
        from marker_cluster import HERE
        app = self.app
        prefix = (json.loads(os.environ["MARKER_CLUSTER_TEXT_CMD"]) if os.environ.get("MARKER_CLUSTER_TEXT_CMD")
                  else [sys.executable, str(HERE / "text_embed.py")])
        th = 0 if full else (threads or self.sv_threads())
        cmd = prefix + ["--stash-url", app.args.stash_url, "--cache-dir", str(app.cache.root), "build", "--model", model,
                        "--threads", str(th), "--stop-file", str(te.text_root(app.cache.root) / "stop.flag")]
        self.sv_stopping = False
        app.text_job.start_cmd(app, cmd, opts, threads=th, low=not full)

    def _text_last(self):
        """(model, when) of the latest semantic search build, or (None, None) when it was never built"""
        import text_embed as te
        best = (None, None)
        try:
            for m in te.TEXT_MODELS:
                b = read_json(te.model_dir(self.app.cache.root, m["id"]) / "meta.json", {}).get("built")
                if b and (best[1] is None or b > best[1]):
                    best = (m["id"], b)
        except Exception:
            pass
        return best

    def _sv_tick(self, now):
        import sprites as sp
        import text_embed as te
        app, job, tj = self.app, self.app.sprite_job, self.app.text_job
        for j, flag in ((job, sp.root(app.cache.root) / "stop.flag"), (tj, te.text_root(app.cache.root) / "stop.flag")):
            if j.running():
                if j.opts.get("bg") and not self._sv_open() and not self.sv_stopping:   # its time is over: stop between steps
                    try:
                        flag.write_text("stop", encoding="utf-8")
                        self.sv_stopping = True
                        self.note("Background work: pausing (outside its time)")
                    except OSError:
                        pass
                self.sv_next = max(self.sv_next, now + SV_PAUSE)   # a pause after any run before the next one
                return
        self.sv_stopping = False
        try:
            todo = self._sv_todo(retry=True)
            self.sv_left = len(self._sv_todo())
        except Exception:
            todo = []
        o = self.opts
        if o.get("sv_mode", "off") == "off" or now < self.sv_next or app.fetch.running() or not self._sv_open():
            return
        # new scenes that waited for this time (Background work → New scenes: in the scheduled time)
        if self.pending_scenes and o.get("sprite_vec"):
            self._try_sprites()
            if app.sprite_job.running():
                self.sv_next = now + SV_PAUSE
                return
        # semantic search (short): new and changed scene texts, once a day, only where it was built before
        model, built = self._text_last()
        if o.get("sv_text") and model:
            try:
                age = now - time.mktime(time.strptime(built, "%Y-%m-%d %H:%M:%S"))
            except (TypeError, ValueError):
                age = TEXT_EVERY
            if age >= TEXT_EVERY:
                self.text_start(model, {"model": model, "bg": True}, threads=TEXT_BG_THREADS)
                self.note(f"Background work: updating semantic search ({model})")
                self.sv_next = now + SV_PAUSE
                return
        if o.get("sv_sprites") and todo:
            part = todo[:int(o.get("sv_chunk", 20))]
            self.sprite_start(part, {"count": len(part), "force": False, "bg": True}, "queue_bg.json")
            self.note(f"Background work: vectorizing sprites of {len(part)} scene(s) ({self.sv_left} not done yet)")
            self.sv_next = now + SV_PAUSE


# ── idle time of this PC (the background schedule's "when idle") ──
def idle_seconds():
    """Seconds since the last mouse or keyboard input on this PC; None where that cannot be read"""
    try:
        if os.name == "nt":
            import ctypes

            class LII(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
            li = LII()
            li.cbSize = ctypes.sizeof(LII)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
                return None
            return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
        if sys.platform == "darwin":
            import re
            import subprocess
            out = subprocess.run(["ioreg", "-c", "IOHIDSystem", "-d", "4"], capture_output=True, text=True, timeout=5).stdout
            m = re.search(r'"HIDIdleTime" = (\d+)', out)
            return int(m.group(1)) / 1e9 if m else None
    except Exception:
        return None
    return None
