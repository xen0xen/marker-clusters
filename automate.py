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
import threading
import time

from marker_cluster import log, read_json, write_json

DEFAULTS = {"marker_fetch": True, "gen_previews": False, "scene_list": True, "sprite_vec": False}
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
        self.opts = {**DEFAULTS, **d.get("opts", {})}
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
        return {"opts": self.opts, "last_hook": self.last_hook, "fetch_seq": self.fetch_seq,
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
        if ready:
            q = sp.root(app.cache.root) / "queue_auto.json"
            write_json(q, ready)
            import sys
            from marker_cluster import HERE
            prefix = (json.loads(os.environ["MARKER_CLUSTER_SPRITE_CMD"]) if os.environ.get("MARKER_CLUSTER_SPRITE_CMD")
                      else [sys.executable, str(HERE / "sprites.py")])
            cmd = prefix + ["--stash-url", app.args.stash_url, "--cache-dir", str(app.cache.root), "build",
                            "--ids-file", str(q), "--model", app.cache.model, "--pretrained", app.cache.pretrained]
            app.sprite_job.start_cmd(app, cmd, {"count": len(ready), "force": False, "auto": True})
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
