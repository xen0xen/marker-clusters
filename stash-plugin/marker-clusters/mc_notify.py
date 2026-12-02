"""Stash plugin: tell Marker Clusters that a marker or scene changed (standard library only).

Stash runs this for each hook with a JSON message on stdin. It sends {type, id, fields} to
<Marker Clusters>/api/hook and exits. It never fails the change in Stash: if Marker Clusters
isn't running, the notice is simply dropped (the next Fetch picks the change up anyway).
"""
import json
import sys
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
    """The address set in the plugin's settings, else the default"""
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
        return v.rstrip("/") or DEFAULT_URL
    except Exception:
        return DEFAULT_URL


def main():
    try:
        msg = json.loads(sys.stdin.read() or "{}")
    except Exception:
        msg = {}
    args = msg.get("args") or {}
    ctx = args.get("hookContext") or {}
    if args.get("mode") == "test":
        body = {"type": "Test"}
        log("i", f"Test notice: Python {sys.version.split()[0]} at {sys.executable}")
    elif ctx.get("type"):
        body = {"type": ctx["type"], "id": ctx.get("id"), "fields": ctx.get("inputFields") or []}
    else:
        print(json.dumps({"output": "nothing to do"}))
        return
    url = mc_url(msg.get("server_connection") or {})
    try:
        req = urllib.request.Request(url + "/api/hook", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with OPEN(req, timeout=3) as r:
            r.read()
            ver = r.headers.get("X-Marker-Clusters") or "?"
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
