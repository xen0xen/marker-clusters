"""Stash plugin: tell Marker Clusters that a marker or scene changed, and start it (standard library only).

Stash runs this for each hook with a JSON message on stdin. It sends {type, id, fields} to
<Marker Clusters>/api/hook and exits. It never fails the change in Stash: if Marker Clusters
isn't running, the notice is simply dropped (the next Fetch picks the change up anyway).
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8766"
# Never through a proxy: Windows' proxy setting would otherwise send 127.0.0.1 to the proxy
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({})).open


def log(level, msg):
    """A line in Stash's log (Settings → Logs). level: d debug, i info, w warning, e error"""
    sys.stderr.write(f"\x01{level}\x02[Marker Clusters] {msg}\n")
    sys.stderr.flush()


def mc_url(conn):
    """The address set in the plugin's settings ("" when none)"""
    try:
        host = conn.get("Host") or "localhost"
        if host in ("0.0.0.0", "::", ""):
            host = "localhost"
        url = f"{conn.get('Scheme') or 'http'}://{host}:{conn.get('Port') or 9999}/graphql"
        req = urllib.request.Request(url, data=json.dumps({"query": "{ configuration { plugins } }"}).encode(),
                                     headers={"Content-Type": "application/json"})
        ck = conn.get("SessionCookie") or {}
        if ck.get("Name"):
            req.add_header("Cookie", f"{ck['Name']}={ck.get('Value', '')}")
        with OPEN(req, timeout=3) as r:
            plugins = json.loads(r.read())["data"]["configuration"]["plugins"] or {}
        v = ((plugins.get("marker-clusters") or {}).get("mcUrl") or "").strip()
        return v.rstrip("/")
    except Exception:
        return ""


def location():
    """Where Marker Clusters is: written by its serve script each time it starts"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    try:
        with open(os.path.join(base, "MarkerClusters", "location.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def probe(url):
    """'mc' when Marker Clusters answers at url (it marks every answer with X-Marker-Clusters, sign-in pages and
    errors too), 'other' when another program answers there, None when nothing does"""
    try:
        with OPEN(url + "/api/version", timeout=2) as r:
            r.read()
            hdr = r.headers
    except urllib.error.HTTPError as e:
        hdr = e.headers
    except Exception:
        return None
    return "mc" if hdr and hdr.get("X-Marker-Clusters") else "other"


def loc_url():
    """Where Marker Clusters said it listens the last time it started (location.json), or None"""
    loc = location() or {}
    try:
        return f"http://127.0.0.1:{int(loc['port'])}"
    except (KeyError, TypeError, ValueError):
        return None


def candidates(conf):
    """Addresses to try, in order: the plugin's setting, the port Marker Clusters last started on, the default.
    The second one keeps the plugin working when Marker Clusters moved to another port and the setting was not
    changed with it."""
    out = []
    for u in (conf, loc_url(), DEFAULT_URL):
        if u and u not in out:
            out.append(u)
    return out


def find(conf):
    """(address where Marker Clusters answers or None, [addresses where another program answers])"""
    others = []
    for u in candidates(conf):
        p = probe(u)
        if p == "mc":
            return u, others
        if p == "other":
            others.append(u)
    return None, others


def stale(conf, url):
    """Stash's log hint when the plugin's address is not where Marker Clusters is"""
    if conf and url and conf != url:
        log("w", f"The plugin's address {conf} is not Marker Clusters; it answers at {url}. "
                 f"Set Marker Clusters address to {url} in Settings -> Plugins.")


def start(conf):
    """Start Marker Clusters' serve script in its own window, unless it already answers"""
    url, others = find(conf)
    if url:
        stale(conf, url)
        log("i", f"Already running at {url}")
        return {"output": f"Marker Clusters is already running at {url}"}
    for u in others:   # used to count as "already running", so the task did nothing
        log("w", f"Another program answers at {u}: not Marker Clusters (check the plugin's address)")
    loc = location()
    if not loc or not os.path.isdir(loc.get("folder") or ""):
        msg = "Marker Clusters has not been started on this PC yet: start serve once by hand, then this task works."
        log("e", msg)
        return {"error": msg}
    folder = loc["folder"]
    script = os.path.join(folder, loc.get("script") or ("serve.bat" if os.name == "nt" else "serve.command" if sys.platform == "darwin" else "serve.sh"))
    log("i", f"Starting {script}")
    try:
        if os.name == "nt":
            # a new console window of its own, outside Stash's process (it keeps running when this task ends)
            flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            cmd = ["cmd", "/c", "start", "Marker Clusters", "/D", folder, script]
            try:
                subprocess.Popen(cmd, cwd=folder, creationflags=flags | 0x01000000, close_fds=True)   # + CREATE_BREAKAWAY_FROM_JOB
            except OSError:
                subprocess.Popen(cmd, cwd=folder, creationflags=flags, close_fds=True)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Terminal", script], cwd=folder)
        else:
            subprocess.Popen(["bash", script], cwd=folder, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        log("e", f"Could not start {script}: {e}")
        return {"error": f"Could not start {script}: {e}"}
    for _ in range(40):   # loading markers and vectors can take a while
        time.sleep(1.5)
        url, _o = find(conf)   # serve rewrites location.json with its port as it starts
        if url:
            stale(conf, url)
            log("i", f"Started: {url}")
            return {"output": f"Marker Clusters started: {url}"}
    log("w", f"Started {script}; it does not answer yet (see its window)")
    return {"output": f"Started {script}; it does not answer yet (see its window)"}


def send(url, body):
    req = urllib.request.Request(url + "/api/hook", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with OPEN(req, timeout=3) as r:
        r.read()
        ver = r.headers.get("X-Marker-Clusters")
    if not ver:   # another program took it (it answered without Marker Clusters' mark)
        raise ConnectionError(f"another program answers at {url}")
    return ver


def main():
    try:
        msg = json.loads(sys.stdin.read() or "{}")
    except Exception:
        msg = {}
    args = msg.get("args") or {}
    ctx = args.get("hookContext") or {}
    if args.get("mode") == "start":
        print(json.dumps(start(mc_url(msg.get("server_connection") or {}))))
        return
    if args.get("mode") == "where":   # asked by other plugins (Marker Maker): the address only, no notice sent
        conf = mc_url(msg.get("server_connection") or {})
        url = find(conf)[0] or conf or loc_url() or DEFAULT_URL
        log("d", f"where: {url}")
        print(json.dumps({"output": {"url": url}}))
        return
    if args.get("mode") == "test":
        body = {"type": "Test"}
        log("i", f"Test notice: Python {sys.version.split()[0]} at {sys.executable}")
    elif ctx.get("type"):
        body = {"type": ctx["type"], "id": ctx.get("id"), "fields": ctx.get("inputFields") or []}
    else:
        print(json.dumps({"output": "nothing to do"}))
        return
    conf = mc_url(msg.get("server_connection") or {})
    url = conf or loc_url() or DEFAULT_URL
    try:
        try:
            ver = send(url, body)
        except Exception as e:
            # not Marker Clusters there (moved to another port?): find it, and say in Stash's log
            if isinstance(e, urllib.error.HTTPError) and e.headers and e.headers.get("X-Marker-Clusters"):
                raise
            found, _o = find(conf)
            if not found or found == url:
                raise
            stale(conf, found)
            url = found
            ver = send(url, body)
        out = {"output": f"sent to {url} (Marker Clusters {ver})"}
        log("i" if body["type"] == "Test" else "d", f"{body['type']} {body.get('id') or ''} sent to {url} (Marker Clusters {ver})")
    except urllib.error.HTTPError as e:
        ver = e.headers.get("X-Marker-Clusters") if e.headers else None
        srv = e.headers.get("Server") if e.headers else None
        if e.code == 404:
            why = (f"Marker Clusters {ver} at {url} is too old for notices (1.12.0 or later is needed)" if ver else
                   f"something other than Marker Clusters answers at {url}" + (f" (Server: {srv})" if srv else "")
                   + ". Check the port in the plugin's address, and that no other program uses it")
        elif e.code == 401:
            why = f"{url} asks for the password: use http://127.0.0.1:<port> as the address (this PC needs no password)"
        else:
            why = f"{url} answered {e.code}"
        out = {"error": why} if body["type"] == "Test" else {"output": why + " (skipped)"}
        log("e" if body["type"] == "Test" else "d", why)
    except Exception as e:
        if body["type"] == "Test":
            out = {"error": f"Marker Clusters did not answer at {url}: {e}"}
            log("e", f"Test notice: no answer from {url}: {e}")
        else:
            out = {"output": f"Marker Clusters not reachable at {url} (skipped)"}
            log("d", f"{body['type']} not sent, no answer from {url}: {e}")
    print(json.dumps(out))


if __name__ == "__main__":
    main()
