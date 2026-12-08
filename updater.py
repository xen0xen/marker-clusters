"""Updates Marker Clusters from its GitHub releases, the way Stash updates its plugins.

check(): the newest public release and whether it is newer than this copy.
apply(): downloads that release's update zip for this system, checks it against the SHA-256 that GitHub
keeps for each release file, copies the old program files to backups/, puts the new ones in place and,
when requirements.txt changed, installs the new packages. Your own files are never touched: settings.bat /
settings.sh, cache/, tools/, backups/ and anything the update zip does not contain.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path

import requests

REPO = "xen0xen/marker-clusters"
API = os.environ.get("MC_UPDATE_API") or f"https://api.github.com/repos/{REPO}/releases/latest"
KEEP = {"settings.bat", "settings.sh", "cache", "tools", "backups", ".venv", "__pycache__", ".git"}   # top-level names never written
SERVE = {"serve.bat", "serve.command", "common.sh"}   # run by the serve window: a change means starting it again by hand

_lock = threading.Lock()
_cache = {"t": 0.0, "info": None}
state = {"phase": "", "error": "", "done": None}   # progress of apply(), read by the page


def opts(cache_root: Path):
    """{auto: check by itself, on by default}"""
    try:
        o = json.loads((Path(cache_root) / "update.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        o = {}
    return {"auto": o.get("auto", True), "checked": o.get("checked"), "latest": o.get("latest")}


def set_opts(cache_root: Path, auto=None, **kw):
    f = Path(cache_root) / "update.json"
    try:
        o = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        o = {}
    if auto is not None:
        o["auto"] = bool(auto)
    o.update(kw)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(o), encoding="utf-8"); os.replace(tmp, f)
    return opts(cache_root)


def flag(cache_root: Path, current):
    """What the pages show without asking GitHub: the newest release found by the last check, if newer"""
    o = opts(cache_root)
    latest = o.get("latest")
    return {"auto": o["auto"], "latest": latest, "newer": bool(latest and newer(latest, current)), "current": current}


def start_auto(cache_root: Path, current_fn, log=print):
    """Checks a minute after start and then once a day, when auto is on. Only GitHub's release list is read."""
    def loop():
        time.sleep(60)
        while True:
            o = opts(cache_root)
            if o["auto"] and time.time() - (o.get("checked") or 0) > 20 * 3600:
                try:
                    info = check(current_fn(), force=True)
                    set_opts(cache_root, checked=time.time(), latest=info["latest"])
                    if info["newer"]:
                        log(f"[update] {info['latest']} is available (Settings -> Updates)")
                except Exception as e:
                    set_opts(cache_root, checked=time.time() - 19 * 3600)   # try again in about an hour
                    log(f"[update] could not check for updates: {e}")
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="update-check").start()


def system():
    return "windows" if os.name == "nt" else "mac"


def parse(v):
    """1.48.6 -> (1, 48, 6, 1); 1.48.6-test -> (1, 48, 6, 0): a public release is newer than its own test build"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(-test)?", (v or "").strip())
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3]), 0 if m[4] else 1)


def newer(latest, current):
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)


def check(current, force=False):
    """The newest release: {latest, newer, notes, url, asset: {name, size, url, sha256}}. Kept for 10 minutes."""
    if not force and _cache["info"] and time.time() - _cache["t"] < 600:
        info = dict(_cache["info"])
    else:
        r = requests.get(API, headers={"Accept": "application/vnd.github+json", "User-Agent": "marker-clusters"},
                         timeout=15)
        if r.status_code == 403 and "rate limit" in r.text.lower():
            raise RuntimeError("GitHub says too many checks from this network. Try again in an hour.")
        r.raise_for_status()
        j = r.json()
        want = f"-{system()}-update.zip"
        a = next((x for x in j.get("assets") or [] if x.get("name", "").endswith(want)), None)
        info = {"latest": (j.get("tag_name") or "").lstrip("v"), "notes": (j.get("body") or "").strip()[:4000],
                "url": j.get("html_url"), "published": j.get("published_at"),
                "asset": a and {"name": a["name"], "size": a.get("size"), "url": a.get("browser_download_url"),
                                "sha256": (a.get("digest") or "").split("sha256:", 1)[-1] if (a.get("digest") or "").startswith("sha256:") else ""}}
        _cache.update(t=time.time(), info=dict(info))
    info["current"] = current
    info["newer"] = newer(info["latest"], current)
    info["test_build"] = (current or "").endswith("-test")
    return info


def _safe_members(z):
    """The program's files in the zip, as (member, path relative to the program folder): the program folder is the
    one holding marker_cluster.py (the zips are <release>/marker-cluster/...). Refuses anything that would land outside."""
    names = [n for n in z.namelist() if not n.endswith("/")]
    mains = sorted((n for n in names if n.rsplit("/", 1)[-1] == "marker_cluster.py"), key=lambda n: n.count("/"))
    if not mains:
        raise RuntimeError("Unexpected update file: no marker_cluster.py")
    prefix = mains[0][: -len("marker_cluster.py")]
    out = []
    for n in names:
        if not n.startswith(prefix):
            continue
        rel = n[len(prefix):]
        p = Path(rel)
        if not rel or p.is_absolute() or ".." in p.parts or ":" in rel or "\\" in rel:
            raise RuntimeError(f"Unexpected path in the update: {n}")
        out.append((n, rel))
    return out


def apply(here: Path, current, log=print, busy=None):
    """Download, check and install the newest release. Returns {to, restart, manual_restart, packages, plugin_changed}."""
    if not _lock.acquire(blocking=False):
        raise RuntimeError("An update is already running")
    try:
        state.update(phase="Checking", error="", done=None)
        why = busy() if busy else None
        if why:
            raise RuntimeError(why)
        info = check(current, force=True)
        if not info["newer"]:
            raise RuntimeError(f"Already up to date ({current})")
        a = info.get("asset")
        if not a or not a.get("url"):
            raise RuntimeError(f"Release {info['latest']} has no update file for {system()}")
        if not a.get("sha256"):
            raise RuntimeError("GitHub gave no checksum for the update file, so it was not installed")
        work = here / "cache" / "update"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        zpath = work / a["name"]
        state["phase"] = f"Downloading {a['name']}"
        log(f"[update] downloading {a['url']}")
        h = hashlib.sha256()
        with requests.get(a["url"], stream=True, timeout=60, headers={"User-Agent": "marker-clusters"}) as r:
            r.raise_for_status()
            with open(zpath, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk); h.update(chunk)
        if h.hexdigest() != a["sha256"].lower():
            raise RuntimeError("The downloaded file does not match GitHub's checksum; nothing was changed")
        state["phase"] = "Installing"
        with zipfile.ZipFile(zpath) as z:
            members = _safe_members(z)
            files = [(m, rel) for m, rel in members if rel.split("/", 1)[0] not in KEEP]
            new = {rel: z.read(m) for m, rel in files}
        changed = [rel for rel, data in new.items()
                   if not (here / rel).is_file() or (here / rel).read_bytes() != data]
        if not changed:
            raise RuntimeError("The update has the same files as this copy")
        bak = here / "backups" / f"update-{current}-{time.strftime('%Y%m%d-%H%M%S')}"
        for rel in changed:   # the old files first, so a failed update can be put back by hand
            src = here / rel
            if src.is_file():
                (bak / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, bak / rel)
        reqs_changed = "requirements.txt" in changed

        def put_back():
            """Undo the install: old files back from the backup, files this update added removed."""
            for rel in changed:
                dst = here / rel
                try:
                    if (bak / rel).is_file():
                        shutil.copy2(bak / rel, dst)
                    elif dst.is_file():
                        dst.unlink()
                except OSError as e:
                    log(f"[update] could not put back {rel}: {e}")
            log(f"[update] the previous version ({current}) was put back")

        try:
            for rel in changed:
                dst = here / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                tmp = dst.with_name(dst.name + ".mcnew")
                tmp.write_bytes(new[rel])
                os.replace(tmp, dst)
        except OSError as e:
            put_back()
            raise RuntimeError(f"Could not write the new files ({e}); the previous version was put back")
        log(f"[update] {current} -> {info['latest']}: {len(changed)} files replaced; the old ones are in {bak}")
        packages = None
        if reqs_changed:
            state["phase"] = "Installing new Python packages"
            try:
                p = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r",
                                    str(here / "requirements.txt")], capture_output=True, text=True, timeout=1800)
                ok, tail = p.returncode == 0, p.stdout[-2000:] + p.stderr[-2000:]
            except (OSError, subprocess.TimeoutExpired) as e:
                ok, tail = False, str(e)
            packages = "ok" if ok else "failed"
            log(f"[update] packages: {packages}" + ("" if ok else "\n" + tail))
            if not ok:
                put_back()
                raise RuntimeError("New Python packages could not be installed, so the previous version was put back. "
                                   "Check the internet connection (the server window shows pip's message) and update again.")
        shutil.rmtree(work, ignore_errors=True)
        manual = any(rel in SERVE for rel in changed)
        out = {"to": info["latest"], "files": len(changed), "backup": str(bak), "packages": packages,
               "manual_restart": manual, "plugin_changed": any(rel.startswith("stash-plugin/") for rel in changed)}
        state.update(phase="Done", done=out)
        return out
    except Exception as e:
        state.update(phase="Failed", error=str(e))
        raise
    finally:
        _lock.release()
