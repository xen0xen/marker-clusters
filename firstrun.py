"""
First run and Stash connection

- The Stash address and API key are kept in cache/connection.json (written by the setup page). When that file
  exists it is used; otherwise STASH_URL / STASH_API_KEY from settings.bat / settings.sh, as before.
- Before any markers are imported, serve runs a small setup server instead of the full program: the browser
  opens /setup, where the Stash address is checked, markers are imported and (on the same PC) the Stash plugin
  is added. When the import finishes, serve restarts into the full program.
- serve writes where this folder is (location.json in the user's app-data folder), so the Stash plugin's
  "Start Marker Clusters" task can start serve when it isn't running.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
DEFAULT_URL = "http://localhost:9999"


# ───────────── connection ─────────────

def conn_path(cache_dir) -> Path:
    return Path(cache_dir) / "connection.json"


def load(cache_dir):
    try:
        j = json.loads(conn_path(cache_dir).read_text(encoding="utf-8"))
        return {"url": str(j.get("url") or "").strip(), "api_key": str(j.get("api_key") or "").strip()}
    except Exception:
        return None


def apply(args):
    """Use the setup page's connection when there is one (it is newer than settings.bat)."""
    c = load(args.cache_dir)
    if c and c["url"]:
        args.stash_url, args.api_key = c["url"], (c["api_key"] or None)
        args.conn_from = "setup"
    else:
        args.conn_from = "settings"


def save(cache_dir, url, key):
    p = conn_path(cache_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"url": url, "api_key": key}, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def norm_url(u):
    u = (u or "").strip().rstrip("/")
    if not u:
        return DEFAULT_URL
    if "://" not in u:
        u = "http://" + u
    if u.endswith("/graphql"):
        u = u[: -len("/graphql")]
    return u


def check(url, key):
    """Can Stash be reached with this address and key? {ok, markers, version} or {ok: False, error}."""
    import requests
    s = requests.Session()
    s.trust_env = False   # a system proxy must not get localhost
    if key:
        s.headers["ApiKey"] = key
    try:
        r = s.post(url + "/graphql", json={"query": "query { findSceneMarkers(filter: {per_page: 1}) { count } }"}, timeout=15)
    except requests.exceptions.ConnectionError:
        return {"ok": False, "error": f"Nothing answers at {url}. Is Stash running, and is the address right?"}
    except Exception as e:
        return {"ok": False, "error": f"Could not reach {url}: {e}"}
    if r.status_code in (401, 403):
        return {"ok": False, "error": "Stash asks for an API key (Stash → Settings → Security → API Key)."
                                      if not key else "Stash did not accept this API key."}
    try:
        j = r.json()
    except Exception:
        return {"ok": False, "error": f"Something other than Stash answers at {url} (HTTP {r.status_code})."}
    if j.get("errors") or "data" not in j:
        return {"ok": False, "error": "Stash answered with an error: " + json.dumps(j.get("errors"))[:300]}
    out = {"ok": True, "markers": int(j["data"]["findSceneMarkers"]["count"])}
    try:
        v = s.post(url + "/graphql", json={"query": "query { version { version } }"}, timeout=10).json()
        out["version"] = ((v.get("data") or {}).get("version") or {}).get("version")
    except Exception:
        pass
    return out


# ───────────── the Stash plugin, added from the setup page ─────────────

def same_pc(url):
    return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def add_plugin(url, key):
    """Copy stash-plugin/marker-clusters into Stash's plugins folder and reload plugins.
    Only when Stash runs on this PC (its folders must be visible from here)."""
    import requests
    if not same_pc(url):
        return {"ok": False, "manual": True, "error": "Stash is on another computer: copy the plugin folder by hand (see the guide)."}
    s = requests.Session(); s.trust_env = False
    if key:
        s.headers["ApiKey"] = key
    def gql(q):
        j = s.post(url + "/graphql", json={"query": q}, timeout=15).json()
        if j.get("errors") or not isinstance(j.get("data"), dict):
            raise RuntimeError(json.dumps(j.get("errors") or "unexpected answer")[:300])
        return j["data"]
    plugins = None
    try:
        g = gql("query { configuration { general { configFilePath pluginsPath } } }")["configuration"]["general"]
        plugins = g.get("pluginsPath") or None
        cfg = g.get("configFilePath")
    except Exception:
        try:   # older Stash without pluginsPath: plugins/ next to config.yml
            cfg = gql("query { configuration { general { configFilePath } } }")["configuration"]["general"]["configFilePath"]
        except (Exception, KeyError, TypeError) as e:
            return {"ok": False, "manual": True, "error": f"Could not ask Stash where its plugins are: {e}"}
    if not plugins and cfg:
        plugins = str(Path(cfg).parent / "plugins")
    if not plugins or not Path(plugins).parent.is_dir():
        return {"ok": False, "manual": True,
                "error": f"Stash's plugin folder ({plugins or '?'}) is not on this PC (Stash in Docker?): copy the plugin folder by hand."}
    src = HERE / "stash-plugin" / "marker-clusters"
    dst = Path(plugins) / "marker-clusters"
    try:
        dst.mkdir(parents=True, exist_ok=True)
        for f in src.iterdir():
            if f.is_file():
                shutil.copy2(f, dst / f.name)
    except OSError as e:
        return {"ok": False, "manual": True, "error": f"Could not copy into {dst}: {e}"}
    try:
        gql("mutation { reloadPlugins }")
        reloaded = True
    except Exception:
        reloaded = False
    return {"ok": True, "folder": str(dst), "reloaded": reloaded}


# ───────────── where this folder is (for the plugin's Start task) ─────────────

def location_file() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "MarkerClusters" / "location.json"


def write_location(port):
    try:
        p = location_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        script = "serve.bat" if os.name == "nt" else "serve.command" if sys.platform == "darwin" else "serve.sh"
        p.write_text(json.dumps({"folder": str(HERE), "script": script, "port": port}, indent=1), encoding="utf-8")
    except OSError:
        pass


# ───────────── setup server (before the first import) ─────────────

def needs_setup(cache_dir):
    """True until an import has made image vectors. The marker list is written before the image model loads, so a
    first import that stopped there (model download blocked, closed window) still leads back to the setup page."""
    p = Path(cache_dir) / "markers.json"
    try:
        if not p.exists() or not json.loads(p.read_text(encoding="utf-8")):
            return True
    except Exception:
        return True
    root = Path(cache_dir)
    files = [root / "embeddings.npz"] + sorted((root / "models").glob("*/embeddings.npz"))
    return not any(embeddings_ok(f) for f in files)


def embeddings_ok(f):
    """An image-vector file that can be used: it opens, has one row per id (at least one), a sensible width and
    finite numbers. (A cut-short or damaged file means the import has to run again.)"""
    if not Path(f).is_file():
        return False
    try:
        import numpy as np
        with np.load(f) as z:
            ids, v = z["ids"], z["vecs"]
        return (v.ndim == 2 and len(ids) == v.shape[0] > 0 and v.shape[1] >= 32
                and bool(np.isfinite(v).all()))
    except Exception:
        return False


def state(args, job):
    c = load(args.cache_dir)
    return {"mode": getattr(args, "setup_mode", "full"), "url": args.stash_url, "has_key": bool(args.api_key),
            "from": getattr(args, "conn_from", "settings"), "saved": bool(c), "same_pc": same_pc(args.stash_url),
            "fetch": job.status() if job else None, "loop": os.environ.get("MC_LOOP") == "1"}


def api(args, job, path, data, local):
    """Shared by the setup server and the full program. Returns (code, obj). local: the request came from this PC."""
    if path == "/api/setup/state":
        return 200, state(args, job)
    if not local:
        return 403, {"error": "Open this on the PC Marker Clusters runs on (the API key is entered here)."}
    if path == "/api/setup/test":
        url = norm_url(data.get("url"))
        key = (data.get("api_key") or "").strip() if "api_key" in data else (args.api_key or "")
        res = check(url, key)
        if res.get("ok") and data.get("save"):
            save(args.cache_dir, url, key)
            args.stash_url, args.api_key, args.conn_from = url, key or None, "setup"
            res["saved"] = True
        res["url"] = url
        return 200, res
    if path == "/api/setup/plugin":
        return 200, add_plugin(args.stash_url, args.api_key or "")
    if path == "/api/setup/import" and job is not None:
        if job.running():
            return 409, {"error": "Import is already running"}
        shim = type("A", (), {})(); shim.args = args
        shim.cache = type("C", (), {"root": Path(args.cache_dir), "model": "ViT-B-32", "pretrained": "laion2b_s34b_b79k"})()
        job.start(shim, {})
        return 200, job.status()
    if path == "/api/setup/stop" and job is not None:
        if job.running():
            job.proc.terminate()
        return 200, {"ok": True}
    if path == "/api/setup/restart":
        if os.environ.get("MC_LOOP") != "1":
            return 400, {"error": "Close this window's server and start serve again."}
        threading.Timer(0.5, lambda: os._exit(3)).start()
        return 200, {"ok": True}
    return 404, {"error": "not found"}


def serve_setup(args, fetch_job_cls, version, log):
    """The small server for the first run: /setup and its API only, on this PC only."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    args.setup_mode = "setup"
    job = fetch_job_cls("import")

    def watch():   # the import done: start the full program (serve's loop restarts on exit code 3)
        while True:
            time.sleep(2)
            if job.proc is not None and not job.running() and job.code is not None:
                if job.code == 0 and not needs_setup(args.cache_dir):
                    log("Import finished: starting Marker Clusters…")
                    time.sleep(3)   # the page sees "finished" first
                    if os.environ.get("MC_LOOP") == "1":
                        os._exit(3)
                    log("Start serve again to open Marker Clusters.")
                    return
                job.proc = None
    threading.Thread(target=watch, daemon=True).start()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def out(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Marker-Clusters", version)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

        def do_GET(self):
            p = urlparse(self.path).path
            if p in ("/", "/setup", "/setup.html") or not p.startswith("/api/"):
                if p == "/theme.css":
                    return self.out(200, (HERE / "theme.css").read_bytes(), "text/css; charset=utf-8")
                if p not in ("/", "/setup", "/setup.html"):
                    return self.out(404, b"", "text/plain")
                return self.out(200, (HERE / "setup.html").read_bytes(), "text/html; charset=utf-8")
            code, obj = api(args, job, p, {}, self.local())
            self.out(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

        def do_POST(self):
            p = urlparse(self.path).path
            if p == "/api/hook":   # the Stash plugin's notices: nothing to update yet
                return self.out(200, b'{"ok":true}', "application/json")
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            except Exception:
                data = {}
            code, obj = api(args, job, p, data, self.local())
            self.out(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), H)
    url = f"http://127.0.0.1:{args.port}/setup"
    log(f"Marker Clusters {version}: first run. Finish the setup in the browser: {url}")
    log("Keep this window open. Press Ctrl+C to stop.")
    if os.environ.get("MC_NO_BROWSER") != "1":
        try:
            import webbrowser
            threading.Timer(1.0, lambda: webbrowser.open(url)).start()
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
