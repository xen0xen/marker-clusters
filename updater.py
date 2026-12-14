"""Updates Marker Clusters from its GitHub releases, the way Stash updates its plugins.

check(): the newest release and whether it is newer than this copy.
Two channels (Settings -> Updates): Public, the releases of xen0xen/marker-clusters, and Dev, the releases of a
private repository (test builds included), read with a GitHub token that can only read that repository. The token
stays in cache/update.json and is never sent back to a page.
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
GH = os.environ.get("MC_UPDATE_GH") or "https://api.github.com"   # the Dev channel's API (a mock in tests)
KEEP = {"settings.bat", "settings.sh", "cache", "tools", "backups", ".venv", "__pycache__", ".git"}   # top-level names never written
SERVE = {"serve.bat", "serve.command", "serve.sh", "common.sh"}   # run by the serve window: a change means starting it again by hand

_lock = threading.Lock()
_cache = {"t": 0.0, "info": None}
state = {"phase": "", "error": "", "done": None}   # progress of apply(), read by the page


def opts(cache_root: Path):
    """{auto: check by itself (on by default), channel, dev_repo, has_token}: what a page may see (never the token)"""
    o = _read(cache_root)
    dev = o.get("channel") == "dev" and bool(o.get("dev_repo") and o.get("token"))
    return {"auto": o.get("auto", True), "checked": o.get("checked"), "latest": o.get("latest"),
            "channel": "dev" if dev else "public", "dev_repo": o.get("dev_repo") or "", "has_token": bool(o.get("token"))}


def _read(cache_root):
    try:
        return json.loads((Path(cache_root) / "update.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}


def set_opts(cache_root: Path, auto=None, channel=None, dev_repo=None, token=None, **kw):
    """token: a new one, or "" to forget it. A change of channel, repository or token drops what the last check found."""
    f = Path(cache_root) / "update.json"
    o = _read(cache_root)
    if auto is not None:
        o["auto"] = bool(auto)
    before = (o.get("channel"), o.get("dev_repo"), o.get("token"))
    if channel in ("public", "dev"):
        o["channel"] = channel
    if dev_repo is not None:
        dev_repo = dev_repo.strip().strip("/")
        if dev_repo and not re.fullmatch(r"[\w.-]+/[\w.-]+", dev_repo):
            raise ValueError("The repository is written as owner/name")
        o["dev_repo"] = dev_repo
    if token is not None:
        o["token"] = token.strip()
    if (o.get("channel"), o.get("dev_repo"), o.get("token")) != before:
        o.pop("latest", None); o.pop("checked", None); _cache.update(t=0.0, info=None)
    o.update(kw)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp"); tmp.write_text(json.dumps(o), encoding="utf-8"); os.replace(tmp, f)
    return opts(cache_root)


def flag(cache_root: Path, current):
    """What the pages show without asking GitHub: the newest release found by the last check, if newer"""
    o = opts(cache_root)
    latest = o.get("latest")
    return {"auto": o["auto"], "latest": latest, "newer": bool(latest and newer(latest, current)), "current": current,
            "channel": o["channel"], "dev_repo": o["dev_repo"], "has_token": o["has_token"]}


def start_auto(cache_root: Path, current_fn, log=print):
    """Checks a minute after start and then once a day, when auto is on. Only GitHub's release list is read."""
    def loop():
        time.sleep(60)
        while True:
            o = opts(cache_root)
            if o["auto"] and time.time() - (o.get("checked") or 0) > 20 * 3600:
                try:
                    info = check(current_fn(), force=True, cache_root=cache_root)
                    set_opts(cache_root, checked=time.time(), latest=info["latest"])
                    if info["newer"]:
                        log(f"[update] {info['latest']} is available (Settings -> Updates)")
                except Exception as e:
                    set_opts(cache_root, checked=time.time() - 19 * 3600)   # try again in about an hour
                    log(f"[update] could not check for updates: {e}")
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="update-check").start()


def system():
    return "windows" if os.name == "nt" else "mac" if sys.platform == "darwin" else "linux"


def parse(v):
    """1.48.6 -> (1, 48, 6, 1); 1.48.6-test -> (1, 48, 6, 0): a public release is newer than its own test build"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(-test)?", (v or "").strip())
    if not m:
        return None
    return (int(m[1]), int(m[2]), int(m[3]), 0 if m[4] else 1)


def newer(latest, current):
    a, b = parse(latest), parse(current)
    return bool(a and b and a > b)


def _source(cache_root):
    """(channel, repository, token) to read: the Dev channel only with both a repository and a token"""
    o = _read(cache_root) if cache_root else {}
    if o.get("channel") == "dev" and o.get("dev_repo") and o.get("token"):
        return "dev", o["dev_repo"], o["token"]
    return "public", REPO, ""


def _headers(token=""):
    h = {"Accept": "application/vnd.github+json", "User-Agent": "marker-clusters"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def check(current, force=False, cache_root=None):
    """The newest release: {latest, newer, notes, url, channel, asset: {name, size, url, sha256, private}}. Kept 10 minutes."""
    channel, repo, token = _source(cache_root)
    if not force and _cache["info"] and time.time() - _cache["t"] < 600 and _cache["info"].get("channel") == channel:
        info = dict(_cache["info"])
    else:
        if channel == "dev":   # every release, test builds too: the highest version number wins
            r = requests.get(f"{GH}/repos/{repo}/releases?per_page=30", headers=_headers(token), timeout=15)
            if r.status_code in (401, 403, 404) and "rate limit" not in r.text.lower():
                raise RuntimeError(f"GitHub did not let this token read {repo}: check the repository name and the token "
                                   "(it needs read access to Contents of that repository)")
        else:
            r = requests.get(API, headers=_headers(), timeout=15)
        if r.status_code == 403 and "rate limit" in r.text.lower():
            raise RuntimeError("GitHub says too many checks from this network. Try again in an hour.")
        r.raise_for_status()
        j = r.json()
        if channel == "dev":
            rel = [x for x in j if not x.get("draft") and parse(x.get("tag_name"))]
            if not rel:
                raise RuntimeError(f"{repo} has no releases yet")
            j = max(rel, key=lambda x: parse(x["tag_name"]))
        want = f"-{system()}-update.zip"
        a = next((x for x in j.get("assets") or [] if x.get("name", "").endswith(want)), None)
        info = {"latest": (j.get("tag_name") or "").lstrip("v"), "notes": (j.get("body") or "").strip()[:4000],
                "url": j.get("html_url"), "published": j.get("published_at"),
                "channel": channel, "repo": repo,
                "asset": a and {"name": a["name"], "size": a.get("size"), "private": channel == "dev",
                                "url": a.get("url") if channel == "dev" else a.get("browser_download_url"),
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


def apply(here: Path, current, log=print, busy=None, cache_root=None):
    """Download, check and install the newest release. Returns {to, restart, manual_restart, packages, plugin_changed}."""
    if not _lock.acquire(blocking=False):
        raise RuntimeError("An update is already running")
    try:
        state.update(phase="Checking", error="", done=None)
        if os.environ.get("MC_DOCKER"):   # it would be gone with the container
            raise RuntimeError("In a container, updates come with a new image: see docs/DOCKER.md")
        why = busy() if busy else None
        if why:
            raise RuntimeError(why)
        info = check(current, force=True, cache_root=cache_root)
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
        log(f"[update] downloading {a['name']} ({info['channel']})")
        h = hashlib.sha256()
        hd = {"User-Agent": "marker-clusters"}
        if a.get("private"):   # a private repository's file: through the API with the token (not kept on the redirect)
            hd.update(Authorization=f"Bearer {_source(cache_root)[2]}", Accept="application/octet-stream")
        with requests.get(a["url"], stream=True, timeout=60, headers=hd) as r:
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
                if dst.suffix in (".sh", ".command"):   # still a program to run (a new file would lose that)
                    os.chmod(tmp, 0o755)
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
