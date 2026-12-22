"""Face recognition for marker performers, using a Visage-type backend (Gradio "multiple_image_search").

Backends (Settings → Face recognition):
  localvisage   LocalVisage (Stash plugin, your own PC). Knows your Stash performers; answers local ids.
  visage_own    Visage's private server on your network.
  visage_cloud  Visage on Hugging Face. Frames of your videos are sent to that service.

How a marker is looked at (stops at the first stage that finds one of the scene's performers):
  1. "range"  FRAMES frames spread over the marker (its end, or 20 s like Stash's previews)
  2. "wide"   frames up to WIDEN s before and after it (found there = for reference only)
  3. "dense"  a frame every DENSE s inside the marker
  otherwise   "none": nobody identified

Results are suggestions; nothing is saved until a performer is tapped in the marker details,
and then only in Marker Clusters (never in Stash).
"""
import base64
import ipaddress
import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid

KINDS = {
    "localvisage": {"name": "LocalVisage (this PC)", "url": "http://localhost:7860"},
    "visage_own": {"name": "Visage server (your own)", "url": "http://localhost:7860"},
    "visage_cloud": {"name": "Visage cloud (Hugging Face)", "url": "https://cc1234-stashface-onnx.hf.space"},
}
FRAMES, WIDEN, DENSE, DENSE_MAX = 5, 60, 2, 20
IN_SCENE_MIN = 40          # a scene performer counts as found from this confidence (0-100)
RESULTS = 8                # candidates asked for per face
TIMEOUT = 120              # the cloud can be slow to wake up


# ── Gradio API (standard library only) ──
class Backend:
    def __init__(self, kind, url):
        self.kind = kind
        self.base = (url or KINDS[kind]["url"]).strip().rstrip("/")
        self.api, self.fn, self.ok = "/gradio_api", "multiple_image_search", False
        self.style = "localvisage" if kind == "localvisage" else "visage"   # how the search arguments look
        self.desc = ""
        self.last = {}        # the backend's last answer (shortened), shown when nobody is found

    def ready(self):
        """Find the working address / API prefix once (see check)"""
        if not self.ok:
            err = self.check()
            if err:
                raise RuntimeError(err)
            self.ok = True

    def _open(self, req, timeout=TIMEOUT):
        host = urllib.parse.urlparse(req.full_url).hostname or ""
        local = host == "localhost" or host.endswith(".local")
        try:
            ip = ipaddress.ip_address(host)
            local = local or ip.is_private or ip.is_loopback
        except ValueError:
            pass
        if local:   # never through a proxy set in Windows / the environment
            return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout)
        return urllib.request.urlopen(req, timeout=timeout)

    def _candidates(self):
        """The address as set, and 127.0.0.1 for "localhost" (Python may try IPv6 ::1 first, which Gradio doesn't listen on)"""
        out = [self.base]
        if "//localhost" in self.base:
            out.append(self.base.replace("//localhost", "//127.0.0.1", 1))
        return out

    def check(self):
        """None when the backend answers and has multiple_image_search, else the reason (with what was tried)"""
        tried = []
        for base in self._candidates():
            # Visage Server (the private backend): /health, plus Gradio-style upload / call routes without /info
            try:
                with self._open(urllib.request.Request(base + "/health"), timeout=20) as r:
                    h = json.loads(r.read())
                if isinstance(h, dict) and isinstance(h.get("index_docs"), (int, float)):
                    self.base, self.api, self.fn, self.style = base, "/gradio_api", "multiple_image_search", "visage"
                    self.desc = f"Visage Server, {int(h['index_docs'])} faces indexed"
                    return None
            except Exception as e:
                tried.append(f"{base}/health: {e}")
            for path in ("/gradio_api/info", "/info"):   # Gradio 5, Gradio 4
                url = base + path
                try:
                    with self._open(urllib.request.Request(url), timeout=20) as r:
                        info = json.loads(r.read())
                except Exception as e:
                    tried.append(f"{url}: {e}")
                    continue
                names = list((info.get("named_endpoints") or {}).keys())
                hit = next((n for n in names if n.strip("/") == "multiple_image_search"), None) \
                    or next((n for n in names if "multiple_image_search" in n), None)
                if not hit:
                    tried.append(f"{url}: answers, but has no multiple_image_search (has: {', '.join(names[:8]) or 'nothing'})")
                    continue
                self.base, self.api, self.fn = base, path.rsplit("/", 1)[0], hit.strip("/")
                self.desc = f"Gradio app ({'LocalVisage' if self.style == 'localvisage' else 'Visage'})"
                return None
        ver = ""
        try:   # which Gradio answers, to tell what is wrong
            with self._open(urllib.request.Request(self.base + "/config"), timeout=10) as r:
                ver = f" (the server runs Gradio {json.loads(r.read()).get('version', '?')})"
        except Exception:
            pass
        return f"Could not use the backend{ver}. Tried: " + " | ".join(tried)
    def _upload(self, jpeg):
        b = uuid.uuid4().hex
        body = (f"--{b}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"frame.jpg\"\r\n"
                f"Content-Type: image/jpeg\r\n\r\n").encode() + jpeg + f"\r\n--{b}--\r\n".encode()
        req = urllib.request.Request(self.base + self.api + "/upload", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={b}"})
        with self._open(req) as r:
            return json.loads(r.read())[0]

    def search(self, jpeg):
        """Faces in one frame: [{"image": b64 face, "confidence", "performers": [{"id","name","confidence",...}]}]"""
        self.ready()
        path = self._upload(jpeg)
        f = {"path": path, "meta": {"_type": "gradio.FileData"}}
        data = [f, 0.0, RESULTS] if self.style == "localvisage" else [f, RESULTS]
        req = urllib.request.Request(f"{self.base}{self.api}/call/{self.fn}",
                                     data=json.dumps({"data": data}).encode(), headers={"Content-Type": "application/json"})
        with self._open(req) as r:
            eid = json.loads(r.read())["event_id"]
        # Read the answer like the Visage plugin does: every "data:" line counts (Visage Server sends no
        # "event:" names), progress lines are skipped, and the last value is the result.
        event, result, got = None, None, False
        with self._open(urllib.request.Request(f"{self.base}{self.api}/call/{self.fn}/{eid}")) as r:
            body = r.read().decode("utf-8", "replace")
        lines = body.splitlines()
        if not any(l.startswith("data:") for l in lines):   # a plain JSON answer
            lines = ["data: " + body.strip()] if body.strip() else []
        for line in lines:
            if line.startswith("event:"):
                event = line[6:].strip()
                continue
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            self.last = {"event": event or "data", "data": payload[:400] + ("…" if len(payload) > 400 else "")}
            if event == "error":
                return []      # LocalVisage raises "No faces found"; Gradio hides the message
            try:
                v = json.loads(payload)
            except ValueError:
                continue
            if v is None:
                continue
            val = v[0] if isinstance(v, list) and len(v) == 1 else v
            if isinstance(val, dict) and "progress" in val:
                continue
            if isinstance(val, dict) and "data" in val:
                result, got = val["data"], True
            elif isinstance(val, list) and val and isinstance(val[0], dict) and "data" in val[0]:
                result, got = val[0]["data"], True
            else:
                result, got = val, True
        if not got:
            return []
        # outputs come as [output]; the output is the list of faces
        if isinstance(result, dict) and "data" in result:
            result = result["data"]
        if isinstance(result, list) and len(result) == 1 and isinstance(result[0], list):
            result = result[0]
        if isinstance(result, dict) and "performers" in result:   # a single face, not in a list
            result = [result]
        if not isinstance(result, list):
            return []
        return [f for f in result if isinstance(f, dict) and not f.get("error")]


# ── frames ──
def grab_frame(ff, src, t):
    """One JPEG frame at t seconds, longest side at most 1280"""
    vf = "scale='if(gt(iw,ih),min(1280,iw),-2)':'if(gt(iw,ih),-2,min(1280,ih))'"
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.3f}", "-i", src, "-frames:v", "1",
           "-vf", vf, "-q:v", "3", "-f", "image2pipe", "-vcodec", "mjpeg", "-"]
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=90)
    except Exception:
        return None
    return p.stdout if p.returncode == 0 and p.stdout[:2] == b"\xff\xd8" else None


# ── one identification run ──
class Job:
    def __init__(self, app, m, backend, perf_index):
        self.app, self.m, self.be, self.idx = app, m, backend, perf_index
        self.state = {"running": True, "stage": "range", "done": 0, "total": 0, "msg": "Starting…",
                      "result": None, "error": None, "started": time.time()}
        self.stop = False
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            self.state["result"] = self._run()
        except Exception as e:
            self.state["error"] = str(e)
        self.state["running"] = False

    def _src(self):
        m, a = self.m, self.app.args
        src = m.get("path") or ""
        if not (src and os.path.isfile(src)):
            src = f"{a.stash_url.rstrip('/')}/scene/{m['scene_id']}/stream" + (f"?apikey={a.api_key}" if a.api_key else "")
        return src

    def _run(self):
        ff = self.app.find_ffmpeg()
        if not ff:
            raise RuntimeError("ffmpeg not found (needed to take frames from the video).")
        m = self.m
        s = float(m.get("seconds") or 0)
        e = m.get("end_seconds")
        e = float(e) if e and float(e) > s else s + 20.0
        span = e - s
        scene_ids = [str(p["id"]) for p in m.get("performers") or []]
        hits = []          # (t, inside, face)
        looked = set()
        src = self._src()

        def look(times, inside, label):
            times = [round(t, 1) for t in times if t >= 0 and round(t, 1) not in looked]
            self.state.update(stage=label, done=0, total=len(times))
            for i, t in enumerate(times):
                if self.stop:
                    return
                looked.add(t)
                self.state["msg"] = f"Frame {i + 1} of {len(times)} at {t:.0f} s"
                jpg = grab_frame(ff, src, t)
                if jpg:
                    for face in self.be.search(jpg):
                        hits.append((t, inside, face))
                self.state["done"] = i + 1

        def found():
            agg = self._aggregate(hits, scene_ids)
            return agg, any(c["in_scene"] and c["best"] >= IN_SCENE_MIN for c in agg)

        look([s + span * (i + 0.5) / FRAMES for i in range(FRAMES)], True, "range")
        agg, ok = found()
        stage = "range"
        if not ok and not self.stop:
            k = 3
            look([s - WIDEN * (i + 1) / k for i in range(k)] + [e + WIDEN * (i + 1) / k for i in range(k)], False, "wide")
            agg, ok = found()
            stage = "wide"
        if not ok and not self.stop:
            n = min(DENSE_MAX, max(1, int(span // DENSE)))
            look([s + span * (i + 0.5) / n for i in range(n)], True, "dense")
            agg, ok = found()
            stage = "dense"
        faces = sum(1 for h in hits)
        return {"stage": stage if ok else "none", "candidates": agg, "frames": len(looked), "faces": faces,
                "range": [s, e], "kind": self.be.kind, "backend": self.be.desc, "last": self.be.last}

    def _aggregate(self, hits, scene_ids):
        out = {}
        for t, inside, face in hits:
            for p in face.get("performers") or []:
                pid, name = str(p.get("id") or ""), p.get("name") or "?"
                conf = float(p.get("confidence") or 0)
                if conf <= 1:          # some backends answer 0-1
                    conf *= 100
                local, how = self.idx.local_id(pid, p.get("source"), self.be.style, name, scene_ids)
                key = local or f"x:{pid}"
                c = out.setdefault(key, {"id": local, "ext": pid, "source": p.get("source"), "how": how, "ext_name": name,
                                         "name": self.idx.names.get(local, name) if local else name,
                                         "in_scene": bool(local and local in scene_ids), "best": 0.0,
                                         "hits_in": 0, "hits_out": 0, "times": [], "face": None})
                if inside:
                    c["hits_in"] += 1
                else:
                    c["hits_out"] += 1
                c["times"].append(t)
                if conf > c["best"]:
                    c["best"], c["face"] = conf, face.get("image")
        res = sorted(out.values(), key=lambda c: (not c["in_scene"], -(c["hits_in"] > 0), -c["best"]))
        for c in res:
            c["best"] = round(c["best"])
            c["times"] = sorted(set(c["times"]))[:12]
        return res


def _norm(name):
    import unicodedata
    return "".join(unicodedata.normalize("NFKC", name or "").casefold().split())


class PerfIndex:
    """Your Stash performers by local id, by stash-box id (StashDB, JAVStash, FansDB…) and by name / alias.
    Refreshed every 30 min"""
    def __init__(self):
        self.t, self.names, self.by_ext, self.by_name = 0, {}, {}, {}

    def refresh(self, stash):
        if time.time() - self.t < 1800 and self.names:
            return
        try:
            q = "query($filter: FindFilterType) { findPerformers(filter: $filter) { count performers { id name alias_list stash_ids { stash_id } } } }"
            ps = stash.find_all(q, "findPerformers", "performers")
        except RuntimeError as e:   # older Stash without alias_list
            if "alias_list" not in str(e):
                raise
            q = "query($filter: FindFilterType) { findPerformers(filter: $filter) { count performers { id name stash_ids { stash_id } } } }"
            ps = stash.find_all(q, "findPerformers", "performers")
        self.names = {str(p["id"]): p["name"] for p in ps}
        self.by_ext = {s["stash_id"]: str(p["id"]) for p in ps for s in p.get("stash_ids") or []}
        self.by_name = {}
        for p in ps:
            for n in [p["name"]] + list(p.get("alias_list") or []):
                k = _norm(n)
                if k:
                    self.by_name.setdefault(k, set()).add(str(p["id"]))
        self.t = time.time()

    def local_id(self, pid, source, style, name=None, prefer=()):
        """(local id or None, how it was matched: "id" / "stash-box id" / "name")"""
        if style == "localvisage" or source == "stash":
            if pid in self.names:
                return pid, "id"
        if pid in self.by_ext:
            return self.by_ext[pid], "stash-box id"
        ids = self.by_name.get(_norm(name), set())
        pick = [i for i in ids if i in prefer] or list(ids)
        if len(pick) == 1:   # only when the name points to one performer (the scene's first)
            return pick[0], "name"
        return None, None


class Visage:
    """Settings and running jobs, one per marker"""
    def __init__(self, app):
        self.app = app
        self.path = app.cache.root / "visage.json"
        try:
            self.cfg = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.cfg = {}
        self.cfg.setdefault("kind", "")
        self.cfg.setdefault("url", "")
        self.jobs = {}
        self.idx = PerfIndex()

    def save(self, kind, url):
        if kind and kind not in KINDS:
            raise ValueError("Unknown backend")
        self.cfg = {"kind": kind or "", "url": (url or "").strip()}
        self.path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def backend(self):
        k = self.cfg.get("kind")
        return Backend(k, self.cfg.get("url") or KINDS[k]["url"]) if k in KINDS else None

    def status(self):
        return {"kind": self.cfg.get("kind"), "url": self.cfg.get("url"),
                "kinds": [{"id": k, **v} for k, v in KINDS.items()]}

    def start(self, mid):
        from marker_cluster import Stash
        be = self.backend()
        if not be:
            raise RuntimeError("Choose a face recognition backend in Settings first.")
        m = next((x for x in self.app.markers if x["id"] == str(mid)), None)
        if m is None:
            raise RuntimeError("Unknown marker.")
        j = self.jobs.get(m["id"])
        if j and j.state["running"]:
            return j.state
        self.idx.refresh(Stash(self.app.args.stash_url, self.app.args.api_key))
        self.jobs[m["id"]] = Job(self.app, m, be, self.idx)
        if len(self.jobs) > 50:   # keep recent results only
            for k in list(self.jobs)[:-50]:
                if not self.jobs[k].state["running"]:
                    del self.jobs[k]
        return self.jobs[m["id"]].state

    def get(self, mid):
        j = self.jobs.get(str(mid))
        return j.state if j else None

    def cancel(self, mid):
        j = self.jobs.get(str(mid))
        if j:
            j.stop = True
