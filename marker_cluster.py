#!/usr/bin/env python3
"""
Stash marker clustering
    Combines images (marker webp preview -> CLIP embedding) and tags (TF-IDF),
    clusters them with UMAP -> HDBSCAN, and shows the result in a local web UI.

Usage:
  python marker_cluster.py fetch   # get markers from Stash -> build embeddings (changes only)
  python marker_cluster.py serve   # start the UI -> http://127.0.0.1:8766
"""
from __future__ import annotations

import argparse
import codecs
import re
import hashlib
import io
import json
import math
import os
import sys
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs
import urllib.error
import urllib.request

import numpy as np
import requests

HERE = Path(__file__).resolve().parent
PRIVACY_JS = HERE / "privacy.js"   # optional, not shipped: blur pictures and names for screenshots
PERF_BG_EVERY = 3600 # background refresh of the Performers Groups caches: each step about once an hour
PERF_BG_GAP = 600  # ... with this much time between the steps
PERF_BG_IDLE = 300  # ... and only when the Performers page wasn't used for this long
DEV_JS = HERE / "devtools.js"      # optional, not shipped: developer readouts (e.g. Groups timing)
DEV_REVIEW = HERE / "devreview.py"  # optional, not shipped: review of image-only Auto groups (/review)
DEV_FACETS = HERE / "devfacets.py"  # optional, not shipped: facet review (/facets)
VERSION = (HERE / "VERSION.txt").read_text(encoding="utf-8").strip() if (HERE / "VERSION.txt").exists() else "dev"

DEFAULT_PARAMS = {
    "image_weight": 0.85,     # 0..1  image vs tag weight (cosine = w*image + (1-w)*tags)
    "min_cluster_size": 9,    # HDBSCAN: smaller groups are not clusters
    "min_samples": 5,         # HDBSCAN: larger = more conservative (more unclustered)
    "scene_tag_ratio": 0.65,  # 0..1  share of the tag weight given to scene tags (secondary)
    "min_tag_count": 1,       # tags used fewer times than this are left out of the features
    "n_neighbors": 9,         # UMAP: smaller = more local structure
    "exclude_blank": True,    # leave out black frames (previews not generated yet)
    "flip_invariant": False,  # treat mirrored / flipped images as the same (needs fetch --flips)
    "method": "graph",        # graph: neighbour graph + communities (1.48.110); density: UMAP + HDBSCAN (before)
    "detail": 8,              # graph: community resolution. Larger = more, smaller groups
}


# ───────────────────────────── Utilities ─────────────────────────────

class Timer:
    def __init__(self):
        self.t = {}

    def add(self, key, sec):
        self.t[key] = self.t.get(key, 0.0) + sec

    def report(self):
        return {k: round(v, 2) for k, v in self.t.items()}


REQ = threading.local()   # about the request this thread answers: host = the name the browser uses for this PC, or None


def log(*a):
    print(*a, flush=True)


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def replace_file(tmp: Path, dst: Path, tries: int = 25):
    """Replace via a temp file. On Windows this fails if another process has the file open for a moment, so wait and retry"""
    for i in range(tries):
        try:
            tmp.replace(dst)
            return
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.2)


# Web search links (Settings → Web search): an address with {name} where the name goes, and the encoding the site
# wants for it (UTF-8 for nearly every site; older ones may want EUC-JP, Shift_JIS, GBK …)
PLINK_ENC = {"utf-8": "UTF-8", "euc_jp": "EUC-JP", "cp932": "Shift_JIS", "gbk": "GBK", "big5": "Big5",
             "euc_kr": "EUC-KR", "cp1251": "Windows-1251", "cp1252": "Latin-1"}


def plink_fill(url, name, enc="utf-8"):
    from urllib.parse import quote
    return url.replace("{name}", quote(name, safe="", encoding=enc if enc in PLINK_ENC else "utf-8", errors="replace"))


def write_json(path: Path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    replace_file(tmp, path)


class FileLock:
    """A lock held only while the process is alive (released automatically if it crashes)"""
    def __init__(self, path: Path):
        self.path, self.f = path, None

    def acquire(self) -> bool:
        self.f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def release(self):
        if self.f:
            self.f.close()   # closing the file releases the lock on both Windows and macOS / Linux
            self.f = None


def norm_text(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "").casefold()


def text_filter(q: str):
    """Same syntax as the filter boxes: spaces = AND, -word = exclude. Ignores width and case. None if empty"""
    terms = norm_text(q).split()
    inc = [t for t in terms if not t.startswith("-")]
    exc = [t[1:] for t in terms if t.startswith("-") and len(t) > 1]
    if not inc and not exc:
        return None
    return lambda hay: all(t in hay for t in inc) and not any(t in hay for t in exc)


def marker_hay(m, perfs=None, scope="all", sinfo=None, aliases=None, note=None):
    """The text a filter box searches. scope (the filter box's option): all, mtag (marker tags), stag (scene tags),
    scene (scene title, file, studio, code), perf (performers). sinfo: (studio, code) of the scene, when known.
    aliases: {performer name: [aliases]}, so a performer is found by an alias too (as in the pages' filter boxes).
    note: its Feedback comments (searched with All)"""
    mt = [m.get("primary_tag")] + [x["name"] for x in m.get("tags") or []]
    st = [x["name"] for x in m.get("scene_tags") or []]
    sc = [m.get("scene_title"), os.path.basename(m.get("path") or "")] + list(sinfo or ())
    pf = [x["name"] for x in (m.get("performers") or [] if perfs is None else perfs)]
    if aliases:
        pf += [a for n in pf for a in aliases.get(n) or ()]
    parts = {"mtag": mt, "stag": st, "scene": sc, "perf": pf}.get(scope) or [m.get("title")] + sc + mt + st + pf + [note]
    return norm_text(" ".join(p for p in parts if p))


# ───────────────────────────── Stash ─────────────────────────────

MARKER_QUERY = """
query FindSceneMarkers($filter: FindFilterType) {
  findSceneMarkers(filter: $filter) {
    count
    scene_markers {
      id
      title
      seconds
      %END%
      updated_at
      primary_tag { id name }
      tags { id name }
      scene { id title files { path } tags { id name } performers { id name } }
      preview
      screenshot
    }
  }
}
"""


class Stash:
    def __init__(self, url: str, api_key: str | None):
        self.url = url.rstrip("/")
        self.s = requests.Session()
        if api_key:
            self.s.headers["ApiKey"] = api_key

    def gql(self, query, variables=None):
        r = self.s.post(self.url + "/graphql",
                        json={"query": query, "variables": variables or {}}, timeout=300)
        r.raise_for_status()
        j = r.json()
        if j.get("errors"):
            raise RuntimeError(json.dumps(j["errors"], ensure_ascii=False)[:2000])
        return j["data"]

    PAGE = 500

    def find_all(self, query, field, items):
        """Every row of a list query (query takes $filter: FindFilterType), a page at a time, in id order. All at once
        (per_page -1) makes Stash on SQLite put every id into one statement, which fails on a big library with
        "too many SQL variables". A row added or deleted meanwhile can shift a page: rows are kept once by id."""
        out, seen, page, sort = [], set(), 1, {"sort": "id", "direction": "ASC"}
        while True:
            try:
                d = self.gql(query, {"filter": {"per_page": self.PAGE, "page": page, **sort}})[field]
            except RuntimeError as e:   # a Stash that does not sort this list by id: its own order
                if not sort or "sort" not in str(e).lower():
                    raise
                out, seen, page, sort = [], set(), 1, {}
                continue
            rows = d.get(items) or []
            new = [r for r in rows if r["id"] not in seen]
            seen.update(r["id"] for r in new)
            out += new
            if not new or len(rows) < self.PAGE or (d.get("count") is not None and page * self.PAGE >= d["count"]):
                return out
            page += 1

    def markers(self):
        try:
            return self.find_all(MARKER_QUERY.replace("%END%", "end_seconds"), "findSceneMarkers", "scene_markers")
        except RuntimeError as e:
            if "end_seconds" not in str(e):
                raise
            # older Stash (no end_seconds)
            return self.find_all(MARKER_QUERY.replace("%END%", ""), "findSceneMarkers", "scene_markers")

    def all_tags(self):
        q = "query($filter: FindFilterType) { findTags(filter: $filter) { count tags { id name aliases } } }"
        return self.find_all(q, "findTags", "tags")

    def scene_marker_tags(self, scene_id, marker_id):
        """Current primary tag and tags of one marker, read fresh from Stash"""
        q = "query($id: ID!) { findScene(id: $id) { scene_markers { id primary_tag { id name } tags { id name } } } }"
        sc = self.gql(q, {"id": scene_id})["findScene"] or {}
        for m in sc.get("scene_markers") or []:
            if str(m["id"]) == str(marker_id):
                return m
        return None

    def set_marker_tags(self, marker_id, tag_ids):
        """Replace the marker's (secondary) tags. The primary tag and everything else stay as they are"""
        q = ("mutation($id: ID!, $tags: [ID!]) { sceneMarkerUpdate(input: {id: $id, tag_ids: $tags}) "
             "{ id primary_tag { id name } tags { id name } } }")
        return self.gql(q, {"id": marker_id, "tags": tag_ids})["sceneMarkerUpdate"]

    def get_bytes(self, url: str):
        """The host in URLs returned by Stash depends on the setup, so keep only the path and put it on --stash-url"""
        return self.get_bytes_why(url)[0]

    def get_bytes_why(self, url: str):
        """(bytes, None), or (None, "absent") when Stash has no such file (404 / empty), or (None, "error") when it
        did not answer properly (network, timeout, server error, sign-in): worth trying again later"""
        if not url:
            return None, "absent"
        p = urlparse(url)
        path = p.path + (("?" + p.query) if p.query else "")
        try:
            r = self.s.get(self.url + path, timeout=60)
        except requests.RequestException:
            return None, "error"
        if r.status_code in (404, 410) or (r.status_code == 200 and not r.content):
            return None, "absent"
        if r.status_code != 200:
            return None, "error"
        return r.content, None


def slim_marker(m):
    tags = []
    seen = set()
    for t in [m.get("primary_tag")] + list(m.get("tags") or []):
        if t and t["id"] not in seen:
            seen.add(t["id"])
            tags.append({"id": str(t["id"]), "name": t["name"]})
    scene = m.get("scene") or {}
    files = scene.get("files") or []
    stags = [{"id": str(t["id"]), "name": t["name"]} for t in (scene.get("tags") or [])]
    perfs = [{"id": str(x["id"]), "name": x["name"]} for x in (scene.get("performers") or [])]
    return {
        "id": str(m["id"]),
        "title": m.get("title") or "",
        "seconds": float(m.get("seconds") or 0),
        "end_seconds": m.get("end_seconds"),
        "updated_at": m.get("updated_at") or "",
        "primary_tag": (m.get("primary_tag") or {}).get("name", ""),
        "tags": tags,  # includes primary_tag first
        "scene_tags": stags,
        "performers": perfs,   # for display and filtering (not used for clustering)
        "scene_id": str(scene.get("id", "")),
        "scene_title": scene.get("title") or "",
        "path": files[0]["path"] if files else "",
        "preview": m.get("preview") or "",
        "screenshot": m.get("screenshot") or "",
    }


# ───────────────────────────── Image -> embedding ─────────────────────────────

def extract_frames(data: bytes, positions):
    """Get the frames of an animated webp at the given fractions from the start (e.g. 0.3, 0.6). One frame for a still image"""
    from PIL import Image
    im = Image.open(io.BytesIO(data))
    n = getattr(im, "n_frames", 1) or 1
    idxs = sorted(set(min(n - 1, max(0, int(round(p * (n - 1))))) for p in positions))
    frames = []
    for i in idxs:
        im.seek(i)
        frames.append(im.convert("RGB").copy())
    return frames


class Embedder:
    def __init__(self, model: str, pretrained: str, device: str = "auto"):
        import torch
        import open_clip
        self.torch = torch
        if device == "auto":
            if torch.cuda.is_available():
                device = "cuda"
            elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                device = "mps"
            else:
                device = "cpu"
        self.device = device
        log(f"[CLIP] loading {model} / {pretrained} (device={device})…")
        try:
            self.model, _, self.preprocess = open_clip.create_model_and_transforms(
                model, pretrained=pretrained, device=device)
        except RuntimeError as e:
            if "download" not in str(e).lower():
                raise
            # the first run downloads the weights from huggingface.co: say so plainly, before the traceback
            log("[ERROR] Could not download the image model. Check the internet connection, and that a firewall, proxy or"
                " security software lets this PC reach huggingface.co.")
            raise
        self.model.eval()

    def embed(self, images, timing=None):
        """timing: a dict that gets seconds added under "preprocess" and "model" (GPU work is waited for, so the split is real)"""
        t = self.torch
        t0 = time.time()
        with t.no_grad():
            x = t.stack([self.preprocess(im) for im in images]).to(self.device)
            t1 = time.time()
            f = self.model.encode_image(x).float()
            f = f / f.norm(dim=-1, keepdim=True)
            out = f.cpu().numpy().astype(np.float32)   # .cpu() waits for the GPU
        if timing is not None:
            timing["preprocess"] = timing.get("preprocess", 0.0) + (t1 - t0)
            timing["model"] = timing.get("model", 0.0) + (time.time() - t1)
        return out


DEFAULT_MODEL = ("ViT-B-32", "laion2b_s34b_b79k")
MODEL_PRESETS = [   # models selectable in the UI (the fetch script can use any open_clip model with --model / --pretrained)
    {"model": "ViT-B-32", "pretrained": "laion2b_s34b_b79k", "label": "CLIP ViT-B-32 (LAION) — fast"},
    {"model": "ViT-L-14", "pretrained": "laion2b_s32b_b82k", "label": "CLIP ViT-L-14 (LAION) — about 15-20x slower, finer"},
]


def model_key(model, pretrained):
    import re
    return re.sub(r"[^A-Za-z0-9._-]+", "_", f"{model}__{pretrained}")


class Cache:
    """Things shared by all models (marker info, thumbnails, frames, UI state) live directly in cache/;
    vectors are stored per model in cache/models/<model>/"""
    def __init__(self, root: Path, model=None):
        self.root = root
        self.thumbs = root / "thumbs"
        self.thumbs.mkdir(parents=True, exist_ok=True)
        self.frames = root / "frames"
        self.frames.mkdir(parents=True, exist_ok=True)
        self.frames_index = root / "frames.json"
        self.markers_path = root / "markers.json"
        self.ui_path = root / "ui_state.json"
        self.result_path = root / "result.json"
        self.migrate_legacy()
        self.set_model(*(model or DEFAULT_MODEL))

    def set_model(self, model, pretrained):
        self.model, self.pretrained = model, pretrained
        self.key = model_key(model, pretrained)
        d = self.root / "models" / self.key
        d.mkdir(parents=True, exist_ok=True)
        self.model_dir = d
        self.emb_path = d / "embeddings.npz"
        self.flip_path = d / "embeddings_flip.npz"   # (count, 3, dim): mirror, vertical flip, 180° rotation
        self.meta_path = d / "embed_meta.json"

    def migrate_legacy(self):
        """Older versions kept vectors directly in cache/, so move them into the model folder"""
        legacy = self.root / "embeddings.npz"
        if not legacy.exists():
            return
        meta = read_json(self.root / "embed_meta.json", {})
        st = meta.get("setting", {})
        d = self.root / "models" / model_key(st.get("model", DEFAULT_MODEL[0]), st.get("pretrained", DEFAULT_MODEL[1]))
        if (d / "embeddings.npz").exists():
            return
        d.mkdir(parents=True, exist_ok=True)
        try:
            for name in ("embeddings.npz", "embeddings_flip.npz", "embed_meta.json"):
                if (self.root / name).exists():
                    replace_file(self.root / name, d / name)
            log(f"Moved vectors to {d.relative_to(self.root.parent)} (now stored per model)")
        except Exception as e:
            log(f"Could not move vectors: {e}")

    def models(self):
        """Models that vectors have been built for"""
        out = []
        for d in sorted((self.root / "models").glob("*")):
            meta = read_json(d / "embed_meta.json", {})
            st = meta.get("setting")
            if not st or not (d / "embeddings.npz").exists():
                continue
            out.append({"key": d.name, "model": st["model"], "pretrained": st["pretrained"],
                        "count": len(meta.get("updated", {})), "flips": len(meta.get("flip_updated", {}))})
        return out

    # ── Frame images (kept so switching models doesn't need a re-download) ──
    def frame_path(self, mid, pos):
        return self.frames / f"{mid}_{int(round(pos * 100))}.jpg"

    def load_frames(self, m, positions, index):
        from PIL import Image
        if index.get(m["id"]) != image_key(m):
            return None
        try:
            return [Image.open(self.frame_path(m["id"], p)).convert("RGB") for p in positions]
        except (FileNotFoundError, OSError):
            return None

    def save_frames(self, m, positions, frames, index):
        if len(frames) != len(positions):   # don't store stills (screenshots) and the like
            return
        for p, im in zip(positions, frames):
            im = im.copy()
            im.thumbnail((448, 448))
            im.save(self.frame_path(m["id"], p), quality=85)
        index[m["id"]] = image_key(m)

    def _load(self, path):
        if not path.exists():
            return [], None
        for i in range(25):
            try:
                with np.load(path, allow_pickle=False) as z:   # close right after reading (so fetch can replace the file)
                    return [str(x) for x in z["ids"]], np.array(z["vecs"])
            except PermissionError:
                time.sleep(0.2)
        raise PermissionError(f"Could not read {path}")

    def _save(self, path, ids, vecs):
        tmp = path.with_name(path.stem + ".tmp.npz")
        np.savez(tmp, ids=np.array(ids, dtype=str), vecs=vecs.astype(np.float32))
        replace_file(tmp, path)

    def load_embeddings(self):
        ids, v = self._load(self.emb_path)
        return ids, (v if v is not None else np.zeros((0, 0), np.float32))

    def save_embeddings(self, ids, vecs):
        self._save(self.emb_path, ids, vecs)

    def load_flips(self):
        return self._load(self.flip_path)

    def save_flips(self, ids, vecs):
        self._save(self.flip_path, ids, vecs)


def image_key(m):
    """Key built only from fields that change the image (preview). Tag edits don't change it"""
    return f"img:{m.get('scene_id')}|{round(float(m.get('seconds') or 0), 2)}|{m.get('end_seconds')}"


def is_current(store, m):
    """Whether store[id] matches the current image. The old format (recorded updated_at) counts as a match and is migrated"""
    v = store.get(m["id"])
    if v is None:
        return False
    if v == image_key(m):
        return True
    if not str(v).startswith("img:"):
        store[m["id"]] = image_key(m)
        return True
    return False


def flip_variants(im):
    """Mirror, vertical flip, 180° rotation"""
    from PIL import ImageOps, Image
    return [ImageOps.mirror(im), ImageOps.flip(im), im.transpose(Image.Transpose.ROTATE_180)]


def cmd_fetch(args):
    cache = Cache(Path(args.cache_dir), (args.model, args.pretrained))
    lock = FileLock(cache.root / "fetch.lock")
    if not lock.acquire():
        log("Another fetch is running (fetch script or Fetch in the UI). Run again after it finishes.")
        sys.exit(2)
    timer = Timer()
    stash = Stash(args.stash_url, args.api_key)
    log(f"Model: {args.model} / {args.pretrained} (stored in models/{cache.key})")

    t0 = time.time()
    raw = stash.markers()
    timer.add("1_GraphQL", time.time() - t0)
    markers = [slim_marker(m) for m in raw]
    alive = {m["id"] for m in markers}

    # Markers deleted in Stash are kept here as "deleted" (still used for clustering and search)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    old = read_json(cache.markers_path, [])
    gone = []
    for m in old:
        if m["id"] not in alive:
            if not m.get("deleted"):
                m["deleted"] = True
                m["deleted_at"] = now
                gone.append(m["id"])
            markers.append(m)
    if markers != old or gone or not cache.markers_path.exists():
        write_json(cache.markers_path, markers)
    log(f"Got {len(alive)} markers ({time.time() - t0:.1f}s)"
        + (f" / keeping {len(markers) - len(alive)} deleted in Stash ({len(gone)} new this time)" if len(markers) > len(alive) else ""))

    positions = [float(x) for x in args.positions.split(",") if x.strip()]
    setting = {"model": args.model, "pretrained": args.pretrained, "positions": positions}
    meta = read_json(cache.meta_path, {})
    ids, vecs = cache.load_embeddings()
    fids, fvecs = cache.load_flips()
    if meta.get("setting") != setting and ids:
        log("Model or frame positions changed since last time, so all embeddings are rebuilt")
        ids, vecs, fids, fvecs = [], np.zeros((0, 0), np.float32), [], None
        meta = {}
    done = meta.get("updated", {})
    fdone = meta.get("flip_updated", {})
    failed = meta.get("failed", {})
    # once --flips has been run, flip vectors are made for new markers automatically
    want_flips = args.flips or bool(fids)

    have = set(ids)
    fhave = set(fids)
    need_orig = {m["id"] for m in markers if not m.get("deleted")
                 and not (m["id"] in have and is_current(done, m))
                 and not (args.skip_failed and failed.get(m["id"]) in (image_key(m), m["updated_at"]))}
    if args.redo_blank:
        blank = {mid for mid, v in read_json(cache.root / "blank.json", {}).items() if v[1]}
        extra = {m["id"] for m in markers if m["id"] in blank and not m.get("deleted")}
        log(f"Re-fetching {len(extra)} markers judged blank")
        need_orig |= extra
    # markers saved while Stash still showed "Pending Generate" are tried again every time until a real preview comes
    placeholder = set()
    if ids:
        blank_flags(cache, ids, placeholder)
    placeholder = {m["id"] for m in markers if m["id"] in placeholder and not m.get("deleted")} - need_orig
    if placeholder:
        log(f"Trying again {len(placeholder)} markers whose image was Stash's \"Pending Generate\" placeholder")
        need_orig |= placeholder
    need_flip = set()
    if want_flips:
        need_flip = {m["id"] for m in markers
                     if (m["id"] in have or m["id"] in need_orig)
                     and not (m["id"] in fhave and is_current(fdone, m) and m["id"] not in need_orig)}
    todo = [m for m in markers if m["id"] in need_orig or m["id"] in need_flip]
    if args.limit:
        todo = todo[: args.limit]
    log(f"{len(todo)} to process ({len(need_orig)} embeddings"
        + (f", {len(need_flip)} flip embeddings" if want_flips else "") + ")")
    if not todo:
        write_json(cache.root / "pending_previews.json", [])
        write_json(cache.meta_path, {"setting": setting, "updated": done, "flip_updated": fdone, "failed": failed})
        log("No marker images need processing (tags and other info were updated).")
        return

    embedder = Embedder(args.model, args.pretrained, args.device)

    fidx = read_json(cache.frames_index, {})

    def load_one(m):
        """Saved frames -> else download -> extract and save frames. (marker, frames, failure reason, dl sec, decode sec)"""
        from PIL import Image
        t = time.time()
        local = None if (args.redo_blank and m["id"] in need_orig) else cache.load_frames(m, positions, fidx)
        if local:
            return m, local, None, 0.0, time.time() - t
        if m.get("deleted"):
            # no longer in Stash, so use the saved thumbnail (for flip vectors)
            f = cache.thumbs / f"{m['id']}.jpg"
            if not f.exists():
                return m, None, "deleted and no thumbnail", 0.0, 0.0
            return m, [Image.open(f).convert("RGB")], None, 0.0, time.time() - t
        data = stash.get_bytes(m["preview"])
        pend = is_pending_image(data)
        if data is None or pend:
            data = stash.get_bytes(m["screenshot"])
            if is_pending_image(data):
                data = None
        dl = time.time() - t
        if data is None:
            return m, None, ("PENDING" if pend else "could not get preview / screenshot"), dl, 0.0
        t = time.time()
        try:
            frames = extract_frames(data, positions)
            thumb = frames[0].copy()
            thumb.thumbnail((360, 360))
            thumb.save(cache.thumbs / f"{m['id']}.jpg", quality=80)
            cache.save_frames(m, positions, frames, fidx)
        except Exception as e:  # broken image etc.
            return m, None, f"decode failed: {e}", dl, time.time() - t
        return m, frames, None, dl, time.time() - t

    def embed_mean(groups):
        """groups: [[image,...], ...] -> mean vector of each group"""
        flat, owner = [], []
        for j, g in enumerate(groups):
            flat.extend(g)
            owner.extend([j] * len(g))
        if not flat:
            return []
        E = np.concatenate([embedder.embed(flat[b: b + args.batch]) for b in range(0, len(flat), args.batch)])
        owner = np.array(owner)
        out = []
        for j in range(len(groups)):
            v = E[owner == j].mean(axis=0)
            out.append(v / (np.linalg.norm(v) + 1e-12))
        return out

    chunk = max(args.batch, 1) * 4
    n_done = 0
    pending_ids = []   # still "Pending Generate" in Stash
    t_all = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for c in range(0, len(todo), chunk):
            part = todo[c: c + chunk]
            t = time.time()
            loaded = list(pool.map(load_one, part))
            timer.add("2_download+frame extraction (wall)", time.time() - t)
            for _, _, _, dl, dec in loaded:
                timer.add("  download (total)", dl)
                timer.add("  frame extraction (total)", dec)
            n_pend = 0
            for m, fr, err, _, _ in loaded:
                if err:
                    failed[m["id"]] = image_key(m)
                    if err == "PENDING":
                        n_pend += 1
                        pending_ids.append(m["id"])
                    else:
                        log(f"  ! {m['id']} {err}")
            if n_pend:
                log(f"  ! {n_pend} markers have no preview yet in Stash (\"Pending Generate\"); they will be fetched once Stash has generated them")
            ok = [(m, fr) for m, fr, err, _, _ in loaded if fr]

            t = time.time()
            orig = [(m, fr) for m, fr in ok if m["id"] in need_orig]
            new_ids = [m["id"] for m, _ in orig]
            new_vecs = embed_mean([fr for _, fr in orig])
            for m, _ in orig:
                done[m["id"]] = image_key(m)
                failed.pop(m["id"], None)
            timer.add("3_CLIP embedding", time.time() - t)

            t = time.time()
            flp = [(m, fr) for m, fr in ok if m["id"] in need_flip]
            f_ids, f_vecs = [], []
            if flp:
                groups = []
                for _, fr in flp:
                    vs = [flip_variants(im) for im in fr]           # 3 variants per frame
                    groups.extend([[v[k] for v in vs] for k in range(3)])
                E = embed_mean(groups)
                for j, (m, _) in enumerate(flp):
                    f_ids.append(m["id"])
                    f_vecs.append(np.stack(E[j * 3: j * 3 + 3]))
                    fdone[m["id"]] = image_key(m)
            timer.add("4_CLIP embedding (flips)", time.time() - t)

            n_done += len(part)
            el = time.time() - t_all
            eta = el / n_done * (len(todo) - n_done)
            log(f"  {n_done}/{len(todo)}  elapsed {el:.0f}s  eta {eta:.0f}s")

            # save as we go so nothing is lost if stopped
            ids, vecs = merge_embeddings(ids, vecs, new_ids, new_vecs)
            cache.save_embeddings(ids, vecs)
            if f_ids:
                fids, fvecs = merge_embeddings(fids, fvecs if fvecs is not None else np.zeros((0, 0)), f_ids, f_vecs)
                cache.save_flips(fids, fvecs)
            write_json(cache.meta_path, {"setting": setting, "updated": done, "flip_updated": fdone, "failed": failed})
            write_json(cache.frames_index, fidx)

    write_json(cache.root / "pending_previews.json", pending_ids)
    log("\n── Time taken ──")
    for k, v in timer.report().items():
        log(f"  {k}: {v:.1f}s")
    log(f"{len(failed)} failed / {len(ids)} embedded" + (f" / {len(fids)} flipped" if fids else ""))


def merge_embeddings(ids, vecs, new_ids, new_vecs):
    if not new_ids:
        return ids, vecs
    nv = np.stack(new_vecs).astype(np.float32)
    if len(ids) == 0:
        return list(new_ids), nv
    pos = {mid: i for i, mid in enumerate(ids)}
    vecs = vecs.copy()
    add_ids, add_vecs = [], []
    for mid, v in zip(new_ids, nv):
        if mid in pos:
            vecs[pos[mid]] = v
        else:
            add_ids.append(mid)
            add_vecs.append(v)
    if add_ids:
        vecs = np.concatenate([vecs, np.stack(add_vecs)])
        ids = ids + add_ids
    return ids, vecs


# ───────────────────────────── Clustering ─────────────────────────────

def disk_version():
    """VERSION.txt as it is now: differs from VERSION when the files were updated but the server not restarted"""
    try:
        return (HERE / "VERSION.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return VERSION


def fmt_time(sec):
    """seconds -> m:ss or h:mm:ss"""
    sec = int(sec or 0)
    h, m, x = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{x:02d}" if h else f"{m}:{x:02d}"


def tag_index(markers):
    """All tags: id -> {name, count (as marker tag), scount (as tag of the marker's scene)}"""
    tags = {}
    for m in markers:
        for key, field in (("count", "tags"), ("scount", "scene_tags")):
            for t in m.get(field) or []:
                e = tags.setdefault(t["id"], {"id": t["id"], "name": t["name"], "count": 0, "scount": 0})
                e[key] += 1
    return tags


def tag_matrix(tag_lists, min_count, N):
    """Tag multi-hot -> TF-IDF -> (reduce dimensions if needed) -> unit-length rows"""
    from sklearn.decomposition import TruncatedSVD
    df = {}
    for ts in tag_lists:
        for x in ts:
            df[x] = df.get(x, 0) + 1
    vocab = sorted(x for x, c in df.items() if c >= min_count)
    vpos = {x: i for i, x in enumerate(vocab)}
    T = np.zeros((N, len(vocab)), np.float32)
    for r, ts in enumerate(tag_lists):
        for x in ts:
            if x in vpos:
                T[r, vpos[x]] = 1.0
    if vocab:
        idf = np.log((1 + N) / (1 + np.array([df[x] for x in vocab], np.float32))) + 1
        T *= idf
        if len(vocab) > 256:
            T = TruncatedSVD(n_components=128, random_state=0).fit_transform(T).astype(np.float32)
        T /= (np.linalg.norm(T, axis=1, keepdims=True) + 1e-12)
    empty = (np.abs(T).sum(axis=1) == 0) if vocab else np.ones(N, bool)
    return T, df, vocab, empty


def label_tags(members, tag_lists, df, N, k, exclude=(), min_share=0.1):
    """Cluster name = tags typical of the cluster (share in cluster × rarity overall)"""
    cnt = {}
    for r in members:
        for x in tag_lists[r]:
            cnt[x] = cnt.get(x, 0) + 1
    scored = []
    for x, c in cnt.items():
        if c < 2 or x in exclude:
            continue
        share = c / len(members)
        lift = share / (df[x] / N)
        if share < min_share or lift < 1.3:  # tags about as common as overall don't name a cluster
            continue
        scored.append((share * math.log(1 + lift), x, share))
    scored.sort(reverse=True)
    return scored[:k]


def build_features(markers, emb_ids, emb_vecs, ignored: set, params: dict, exclude=frozenset(), flips=None):
    """Features shared by clustering and search. Leaves out excluded markers (blank etc.)"""
    p = {**DEFAULT_PARAMS, **(params or {})}
    w = float(min(max(p["image_weight"], 0.0), 1.0))
    by_id = {m["id"]: m for m in markers}
    rows = [i for i, mid in enumerate(emb_ids) if mid in by_id and mid not in exclude]
    ids = [emb_ids[i] for i in rows]
    img = emb_vecs[rows] if rows else np.zeros((0, 1), np.float32)
    N = len(ids)

    # Tags: drop ignored and rarely used tags, multi-hot -> TF-IDF
    mtags = [[x["id"] for x in by_id[mid]["tags"] if x["id"] not in ignored] for mid in ids]
    stags = [[x["id"] for x in by_id[mid].get("scene_tags") or [] if x["id"] not in ignored] for mid in ids]
    T, df, vocab, m_empty = tag_matrix(mtags, p["min_tag_count"], N)
    TS, sdf, svocab, s_empty = tag_matrix(stags, p["min_tag_count"], N)

    # Make each block unit length, then concatenate with weights
    #   cosine = w_img*cos(image) + w_mtag*cos(marker tags) + w_stag*cos(scene tags)
    r = float(min(max(p.get("scene_tag_ratio", 0.3), 0.0), 1.0))
    w_img = max(w, 0.02)  # so no row becomes a zero vector when a block is empty
    w_tag = 1 - w
    blocks = [math.sqrt(w_img) * img]
    if vocab and w_tag * (1 - r) > 0:
        blocks.append(math.sqrt(w_tag * (1 - r)) * T)
    if svocab and w_tag * r > 0:
        blocks.append(math.sqrt(w_tag * r) * TS)
    X = np.hstack(blocks).astype(np.float32)

    # Flip vectors (if any). Markers without them use the original (= same as ignoring flips)
    FL, flip_missing = None, N
    if flips and flips[0]:
        fpos = {mid: i for i, mid in enumerate(flips[0])}
        FL = np.repeat(img[:, None, :], 3, axis=1).copy()
        flip_missing = 0
        for row, mid in enumerate(ids):   # NB: don't overwrite r (the scene tag share)
            if mid in fpos:
                FL[row] = flips[1][fpos[mid]]
            else:
                flip_missing += 1
    weights = (w_img, w_tag * (1 - r), w_tag * r)
    assert all(0 <= x <= 1 for x in weights), weights
    return {"p": p, "ids": ids, "img": img, "X": X, "mtags": mtags, "stags": stags,
            "T": T if vocab else None, "TS": TS if svocab else None,
            "w": weights,
            "FL": FL, "flip_missing": flip_missing,
            "df": df, "sdf": sdf, "vocab": vocab, "svocab": svocab, "N": N,
            "no_tag_rows": int(m_empty.sum())}


def image_sim(F, rows=None, flip=False):
    """Image similarity matrix (len(rows) × N). With flip=True, use the best of the flipped forms"""
    img = F["img"]
    A = img if rows is None else img[rows]
    S = A @ img.T
    if flip and F["FL"] is not None:
        FL = F["FL"] if rows is None else F["FL"][rows]
        for k in range(3):
            S = np.maximum(S, FL[:, k, :] @ img.T)
    return S


def self_sim(F):
    """Each marker's similarity with itself (rows without tags get only the image weight)"""
    w_img, w_m, w_s = F["w"]
    d = np.full(F["N"], w_img, np.float32)
    for M, wk in ((F["T"], w_m), (F["TS"], w_s)):
        if M is not None and wk > 0:
            d += wk * (M * M).sum(axis=1)
    return d


def combined_sim(F, rows=None, flip=False, mode="combined"):
    """similarity = w_img*image + w_mtag*marker tags + w_stag*scene tags"""
    S_img = image_sim(F, rows, flip)
    if mode == "image":
        return S_img
    w_img, w_m, w_s = F["w"]
    S = w_img * S_img
    for M, wk in ((F["T"], w_m), (F["TS"], w_s)):
        if M is not None and wk > 0:
            A = M if rows is None else M[rows]
            S = S + wk * (A @ M.T)
    return S


def _dev_full_sim(F, X, flip):
    """All-pairs similarity in the full features (flip-aware when on), cosine-normalised, float32"""
    if flip:
        S = combined_sim(F, flip=True)
        S = np.maximum(S, S.T)
        d = np.sqrt(np.maximum(self_sim(F), 1e-12))
        S /= d[:, None]
        S /= d[None, :]
    else:
        U = X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-12)
        S = U @ U.T
    S = 0.5 * (S + S.T)   # float rounding can leave it a hair asymmetric (HDBSCAN refuses that)
    return S.astype(np.float32)


def _dev_hub(S, k=10):
    """Hubness fix (CSLS): sim - (mean sim to own k nearest)/2 for both sides, so markers close to everyone count less"""
    T = S.copy(); np.fill_diagonal(T, -np.inf)
    k = max(1, min(k, len(S) - 1))
    r = np.partition(T, -k, axis=1)[:, -k:].mean(axis=1)
    H = S - 0.5 * r[:, None] - 0.5 * r[None, :]
    return (0.5 * (H + H.T)).astype(np.float32)


def _dev_small_to_noise(labels, min_size):
    """Groups smaller than Min cluster size are not clusters (as with HDBSCAN); labels renumbered from 0"""
    out = np.full(len(labels), -1)
    nxt = 0
    for lab in sorted(set(labels.tolist())):
        if lab < 0:
            continue
        idx = np.flatnonzero(labels == lab)
        if len(idx) >= min_size:
            out[idx] = nxt; nxt += 1
    return out


def _dev_assign(S, labels, k=10):
    """Leftovers to the group most of their k nearest grouped markers are in, when they are about as close to it as
    that group's own members are to each other (its 10th percentile). Returns new labels and the count moved."""
    lab = labels.copy()
    noise = np.flatnonzero(labels < 0)
    grouped = np.flatnonzero(labels >= 0)
    if not len(noise) or not len(grouped):
        return lab, 0
    def score(i, members):   # mean similarity to its k closest members of a group (itself left out)
        v = S[i, members]
        v = v[members != i]
        kk = min(k, len(v))
        return float(np.partition(v, -kk)[-kk:].mean()) if kk else -1.0
    floor = {}
    for g in set(labels[grouped].tolist()):
        mem = np.flatnonzero(labels == g)
        sc = [score(i, mem) for i in mem]
        floor[g] = float(np.percentile(sc, 10))
    moved = 0
    for i in noise:
        sims = S[i, grouped]
        kk = min(k, len(grouped))
        near = grouped[np.argpartition(sims, -kk)[-kk:]]
        vals, cnt = np.unique(labels[near], return_counts=True)
        g = int(vals[np.argmax(cnt)])
        if score(i, np.flatnonzero(labels == g)) >= floor[g]:
            lab[i] = g; moved += 1
    return lab, moved


def cluster(markers, emb_ids, emb_vecs, ignored: set, params: dict, exclude=frozenset(), flips=None, no_umap=False, dev=None):
    """dev (developer copy only): {"method": "umap" (default) | "raw" (HDBSCAN on the full features, no UMAP) |
    "graph" (k-nearest-neighbour graph, Leiden or Louvain communities) | "ward" (Ward's agglomerative), "hub": bool
    (CSLS hubness fix for raw / graph / leftovers), "assign": bool (leftovers to a near group), "k", "res", "groups"}"""
    from sklearn.cluster import HDBSCAN
    import umap

    dev = dict(dev or {})
    method = dev.get("method") or ("raw" if no_umap else "umap")
    timer = Timer()
    t = time.time()
    F = build_features(markers, emb_ids, emb_vecs, ignored, params, exclude, flips)
    p, ids, X, N = F["p"], F["ids"], F["X"], F["N"]
    mtags, stags, df, sdf = F["mtags"], F["stags"], F["df"], F["sdf"]
    vocab, svocab, no_tag_rows = F["vocab"], F["svocab"], F["no_tag_rows"]
    if N < max(p["min_cluster_size"] * 2, 10):
        raise RuntimeError(f"Too few embedded markers ({N}). Run fetch first")
    timer.add("features", time.time() - t)

    flip = bool(p.get("flip_invariant")) and F["FL"] is not None
    mcs = int(p["min_cluster_size"])
    k = int(dev.get("k") or 15)
    S = None   # full-feature similarity, made when a method or the leftovers need it
    def full():
        nonlocal S
        if S is None:
            t0 = time.time()
            S = _dev_full_sim(F, X, flip)
            if dev.get("hub"):
                S = _dev_hub(S)
            timer.add("similarity", time.time() - t0)
        return S
    prob = np.ones(N)
    assigned = 0
    t = time.time()
    if method == "graph":
        Sg = full()
        T = Sg.copy(); np.fill_diagonal(T, -np.inf)
        kk = max(1, min(k, N - 1))
        nb = np.argpartition(T, -kk, axis=1)[:, -kk:]
        edges = {}
        lo = float(np.min(T[np.arange(N)[:, None], nb]))
        for i in range(N):
            for j in nb[i]:
                a_, b_ = (i, int(j)) if i < j else (int(j), i)
                edges[(a_, b_)] = max(edges.get((a_, b_), 0.0), float(Sg[i, j]) - lo + 1e-3)   # weights > 0
        res = float(dev.get("res") or 1.0)
        try:
            import igraph as ig, leidenalg
            g = ig.Graph(n=N, edges=list(edges.keys())); g.es["weight"] = list(edges.values())
            part = leidenalg.find_partition(g, leidenalg.RBConfigurationVertexPartition, weights="weight",
                                            resolution_parameter=res, seed=42)
            raw_lab = np.array(part.membership); dev["algo"] = "leiden"
        except ImportError:
            import networkx as nx
            G = nx.Graph(); G.add_nodes_from(range(N))
            G.add_weighted_edges_from((a_, b_, w_) for (a_, b_), w_ in edges.items())
            comms = nx.community.louvain_communities(G, weight="weight", resolution=res, seed=42)
            raw_lab = np.empty(N, int)
            for ci, c in enumerate(comms):
                raw_lab[list(c)] = ci
            dev["algo"] = "louvain"
        # a community under Min cluster size joins the community it has the most link weight to, repeated, so pieces
        # of a split group find each other or a big neighbour (a library smaller than the one Detail was tuned on
        # splits into pieces otherwise); only pieces with no link outside themselves stay unclustered
        core = raw_lab.copy()
        for _ in range(20):
            sizes = np.bincount(raw_lab, minlength=raw_lab.max() + 1)
            small = sizes < mcs
            small[sizes == 0] = False
            if not small.any():
                break
            pull = defaultdict(lambda: defaultdict(float))
            for (a_, b_), w_ in edges.items():
                ca, cb = raw_lab[a_], raw_lab[b_]
                if ca != cb:
                    if small[ca]:
                        pull[ca][cb] += w_
                    if small[cb]:
                        pull[cb][ca] += w_
            if not pull:
                break
            for c in sorted(pull, key=lambda c: sizes[c]):   # smallest first; a target may have moved already
                if sizes[c] == 0 or not small[c]:
                    continue
                to = max(pull[c].items(), key=lambda kv: kv[1])[0]
                if sizes[to] == 0:   # merged away in this round: next round sees where it went
                    continue
                raw_lab[raw_lab == c] = to
                sizes = np.bincount(raw_lab, minlength=len(sizes))
        moved = raw_lab != core
        prob[moved] = -0.5   # joined: after the core members of their group
        dev["joined"] = int(moved.sum())
        labels = _dev_small_to_noise(raw_lab, mcs)
        timer.add(dev["algo"], time.time() - t)
    elif method == "ward":
        from sklearn.cluster import AgglomerativeClustering
        U = X / np.maximum(np.linalg.norm(X, axis=1, keepdims=True), 1e-12)   # Ward needs vectors: flips not used
        n_groups = max(2, min(int(dev.get("groups") or 150), N - 1))
        raw_lab = AgglomerativeClustering(n_clusters=n_groups, linkage="ward").fit_predict(U)
        labels = _dev_small_to_noise(raw_lab, mcs)
        timer.add("ward", time.time() - t)
    else:
        if method == "raw":
            Z = np.clip(1.0 - full(), 0.0, None).astype(np.float64)
            np.fill_diagonal(Z, 0.0)
        elif flip:
            # flip-aware similarity for all pairs, given to UMAP as a distance matrix
            Sf = _dev_full_sim(F, X, True)
            D = np.clip(1.0 - Sf, 0.0, 2.0); np.fill_diagonal(D, 0.0); del Sf
            timer.add("similarity(flip)", time.time() - t); t = time.time()
            Z = umap.UMAP(n_neighbors=int(p["n_neighbors"]), n_components=10, min_dist=0.0,
                          metric="precomputed", random_state=42).fit_transform(D)
            del D
        else:
            Z = umap.UMAP(n_neighbors=int(p["n_neighbors"]), n_components=10, min_dist=0.0,
                          metric="cosine", random_state=42).fit_transform(X)
        timer.add("distances" if method == "raw" else "UMAP", time.time() - t)
        t = time.time()
        hd = HDBSCAN(min_cluster_size=mcs, min_samples=int(p["min_samples"]) if p["min_samples"] else None,
                     **({"metric": "precomputed"} if method == "raw" else {}))
        labels = hd.fit_predict(Z)
        prob = getattr(hd, "probabilities_", np.ones(N)).copy()
        timer.add("HDBSCAN", time.time() - t)
    if dev.get("assign") and (labels < 0).any():
        t = time.time()
        before = labels < 0
        labels, assigned = _dev_assign(full(), labels)
        prob[before & (labels >= 0)] = -1.0   # placed from the leftovers: at the end of their group
        timer.add("leftovers", time.time() - t)
    del S

    # cluster name = tags typical of the cluster (share in cluster × rarity overall)
    names = {}
    for m in markers:
        for x in list(m["tags"]) + list(m.get("scene_tags") or []):
            names[x["id"]] = x["name"]
    clusters = []
    for lab in sorted(set(labels.tolist())):
        members = np.where(labels == lab)[0]
        top = label_tags(members, mtags, df, N, 6)
        stop = label_tags(members, stags, sdf, N, 4, exclude={x for _, x, _ in top}, min_share=0.25)
        order = members[np.argsort(-prob[members])]
        clusters.append({
            "label": int(lab),
            "size": int(len(members)),
            "tags": [{"id": x, "name": names.get(x, x), "share": round(sh, 2)} for _, x, sh in top],
            "scene_tags": [{"id": x, "name": names.get(x, x), "share": round(sh, 2)} for _, x, sh in stop],
            "members": [ids[r] for r in order],
        })
    noise = [c for c in clusters if c["label"] == -1]
    clusters = sorted([c for c in clusters if c["label"] != -1], key=lambda c: -c["size"]) + noise

    return {
        "clusters": clusters,
        "stats": {
            "markers": N,
            "clusters": len([c for c in clusters if c["label"] != -1]),
            "noise": noise[0]["size"] if noise else 0,
            "vocab": len(vocab),
            "scene_vocab": len(svocab),
            "ignored": len(ignored),
            "no_tag_rows": no_tag_rows,
            "excluded_blank": len(exclude),
            "flip": flip,
            "flip_missing": F["flip_missing"] if flip else None,
            "method": method, "hub": bool(dev.get("hub")), "assigned": assigned, "algo": dev.get("algo"),
            "joined": dev.get("joined", 0),
            "timings": timer.report(),
            "params": p,
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
    }


# ───────────────────────────── Blank detection ─────────────────────────────

BLANK_VER = 2   # 2: also detects Stash's "Pending Generate" image


def is_pending_image(data):
    """Stash answers a marker preview / screenshot that hasn't been generated with a 500x240 PNG reading "Pending Generate" (HTTP 200)"""
    return (isinstance(data, (bytes, bytearray)) and data[:8] == b"\x89PNG\r\n\x1a\n"
            and int.from_bytes(data[16:20], "big") == 500 and int.from_bytes(data[20:24], "big") == 240)


def blank_flags(cache: "Cache", ids, pending_out=None):
    """Detect thumbnails that are almost a single dark color or Stash's "Pending Generate" image (previews not
    generated yet). Cached by thumbnail mtime. pending_out (a set) receives the "Pending Generate" ones"""
    from PIL import Image
    path = cache.root / "blank.json"
    old = read_json(path, {})
    out, changed = {}, False
    for mid in ids:
        f = cache.thumbs / f"{mid}.jpg"
        if not f.exists():
            continue
        mt = f.stat().st_mtime
        o = old.get(mid)
        if o and o[0] == mt and len(o) >= 4 and o[2] == BLANK_VER:
            out[mid] = o
            continue
        pending = False
        try:
            im = Image.open(f)
            a = np.asarray(im.convert("L"), np.float32)
            # the placeholder becomes a 360x173 thumbnail: nearly all black with a little gray text
            pending = bool(im.size == (360, 173) and a.mean() < 12 and (a < 12).mean() > 0.9)
            blank = pending or bool(a.mean() < 45 and a.std() < 12)  # almost one dark color
        except Exception:
            blank = False
        out[mid] = [mt, blank, BLANK_VER, pending]
        changed = True
    if changed or len(out) != len(old):
        write_json(path, out)
    if pending_out is not None:
        pending_out.update(mid for mid, v in out.items() if len(v) >= 4 and v[3])
    return {mid for mid, v in out.items() if v[1]}


# ───────────────────────────── Search and checks ─────────────────────────────

def _unit(M):
    return M / (np.linalg.norm(M, axis=-1, keepdims=True) + 1e-12)


def similar(F, by_id, pos, neg, k=60, mode="image", hide_same_scene=True, neg_weight=0.5, match="mean", flip=False,
            allowed=None, total=None):
    """Markers close to the seeds (pos) and far from the negative examples (neg)
    match="mean": mean similarity over seeds (finds what they have in common)
    match="max" : best similarity to any one seed (for sets with several kinds)
    flip=True   : also use the flipped forms of the seeds (mirror, vertical, 180°)"""
    ids = F["ids"]
    idx = {mid: i for i, mid in enumerate(ids)}
    P = [idx[m] for m in pos if m in idx]
    Q = [idx[m] for m in neg if m in idx]
    if not P:
        raise RuntimeError("Seed markers are not available (blank preview or not embedded)")
    # Mean(dot(q, x)) == dot(mean(q), x); no seed-by-library matrix needed.
    # Flip mean and Any are nonlinear: reduce bounded blocks instead.
    def aggregate(rows):
        if match != "max" and (not flip or F["FL"] is None):
            img = F["img"]
            value = img @ img[rows].mean(axis=0)
            if mode != "image":
                value *= F["w"][0]
                for M, wk in ((F["T"], F["w"][1]), (F["TS"], F["w"][2])):
                    if M is not None and wk > 0:
                        value += wk * (M @ M[rows].mean(axis=0))
            return value
        out = np.full(len(ids), -np.inf if match == "max" else 0, np.float32)
        for j in range(0, len(rows), 64):
            a = combined_sim(F, rows[j:j+64], flip, mode)
            if match == "max": np.maximum(out, a.max(axis=0), out=out)
            else: out += a.sum(axis=0)
        return out if match == "max" else out / len(rows)
    score = aggregate(P)
    if Q:
        score = score - neg_weight * aggregate(Q)
    skip = set(P) | set(Q)
    seed_scenes = {by_id[ids[i]]["scene_id"] for i in P} if hide_same_scene else set()
    out = []
    for i in np.argsort(-score):
        if i in skip:
            continue
        if seed_scenes and by_id[ids[i]]["scene_id"] in seed_scenes:
            continue
        if allowed is not None and ids[i] not in allowed:   # take the top among those matching the filter
            continue
        out.append({"id": ids[i], "score": round(float(score[i]), 3)})
        if len(out) >= k:
            break
    if total is not None:   # how many could be shown in all (for the page list)
        total.append(sum(1 for i in range(len(ids)) if i not in skip
                         and not (seed_scenes and by_id[ids[i]]["scene_id"] in seed_scenes)
                         and (allowed is None or ids[i] in allowed)))
    return out


def neighbor_check(F, by_id, k=10):
    """Among the k nearest by image, share with the same primary tag, compared with picking at random"""
    ids, img, N = F["ids"], _unit(F["img"]), F["N"]
    prim = [by_id[m]["primary_tag"] for m in ids]
    scene = [by_id[m]["scene_id"] for m in ids]
    codes = {t: i for i, t in enumerate(sorted(set(prim)))}
    pc = np.array([codes[t] for t in prim])
    sc = np.array([hash(x) for x in scene])
    counts = np.bincount(pc)
    res = {}
    variants = ["all", "other_videos"] + (["other_videos_flip"] if F["FL"] is not None and F["flip_missing"] < N else [])
    for variant in variants:
        hit = np.zeros(N, np.float32)
        for c in range(0, N, 512):
            rows = np.arange(c, min(c + 512, N))
            S = image_sim(F, rows, flip=variant.endswith("_flip"))
            r = np.arange(S.shape[0])
            S[r, c + r] = -np.inf  # itself
            if variant.startswith("other_videos"):
                S[sc[c:c + 512, None] == sc[None, :]] = -np.inf
            nn = np.argpartition(-S, kth=min(k, N - 1) - 1, axis=1)[:, :k]
            hit[c:c + 512] = (pc[nn] == pc[c:c + 512, None]).mean(axis=1)
        res[variant] = hit
    # mean chance that k random picks share the primary tag
    chance = float(((counts * (counts - 1)) / max(N - 1, 1)).sum() / N)
    tags = []
    for t, ci in codes.items():
        mask = pc == ci
        n = int(mask.sum())
        if n < 5:
            continue
        ch = (n - 1) / max(N - 1, 1)
        row = {"tag": t, "n": n,
               "p_all": round(float(res["all"][mask].mean()), 3),
               "p_other": round(float(res["other_videos"][mask].mean()), 3),
               "chance": round(ch, 3)}
        if "other_videos_flip" in res:
            row["p_flip"] = round(float(res["other_videos_flip"][mask].mean()), 3)
        tags.append(row)
    tags.sort(key=lambda x: -x["n"])
    return {"k": k, "N": N,
            "p_all": round(float(res["all"].mean()), 3),
            "p_other": round(float(res["other_videos"].mean()), 3),
            "p_flip": round(float(res["other_videos_flip"].mean()), 3) if "other_videos_flip" in res else None,
            "flip_missing": F["flip_missing"] if F["FL"] is not None else None,
            "chance": round(chance, 3),
            "tags": tags}


# ───────────────────────────── Web server ─────────────────────────────

class FetchJob:
    """Run fetch in a separate process from the UI and keep its output"""
    PROG = __import__("re").compile(r"^\s+(\d+)/(\d+)\s+elapsed")

    def __init__(self, tag="fetch"):
        self.tag = tag
        self.proc, self.lines, self.progress = None, [], None
        self.started = self.ended = self.code = None
        self.opts = {}

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, app, opts):
        import subprocess
        extra = []
        if opts.get("flips"):
            extra.append("--flips")
        if opts.get("redo_blank"):
            extra.append("--redo-blank")
        prefix = (json.loads(os.environ["MARKER_CLUSTER_FETCH_CMD"]) if os.environ.get("MARKER_CLUSTER_FETCH_CMD")
                  else [sys.executable, str(Path(__file__).resolve())])
        model = opts.get("model") or app.cache.model
        pretrained = opts.get("pretrained") or app.cache.pretrained
        extra += ["--model", model, "--pretrained", pretrained]
        cmd = prefix + ["--stash-url", app.args.stash_url, "--cache-dir", str(app.cache.root), "fetch"] + extra
        self.start_cmd(app, cmd, opts)

    def start_cmd(self, app, cmd, opts, threads=0, low=False):
        """threads: a cap on the CPU threads of the numeric libraries (0: none); low: below-normal priority"""
        import subprocess
        env = os.environ.copy()
        env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
        if threads:
            for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
                env[k] = str(threads)
        kw = {}
        if low:   # other work on this PC goes first
            if os.name == "nt":
                kw["creationflags"] = 0x00004000   # BELOW_NORMAL_PRIORITY_CLASS
            else:
                kw["preexec_fn"] = lambda: os.nice(10)
        if app.args.api_key:
            env["STASH_API_KEY"] = app.args.api_key   # keep it off the command line
        self.lines, self.progress, self.code, self.ended = [], None, None, None
        self.started, self.opts = time.strftime("%H:%M:%S"), opts
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1, **kw)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in self.proc.stdout:
            line = line.rstrip()
            log(f"[{self.tag}] " + line)
            self.lines.append(line)
            self.lines = self.lines[-300:]
            mm = self.PROG.match(line)
            if mm:
                self.progress = [int(mm.group(1)), int(mm.group(2))]
        self.code = self.proc.wait()
        self.ended = time.strftime("%H:%M:%S")

    def status(self):
        err = next((l.split("[ERROR]", 1)[1].strip() for l in reversed(self.lines) if "[ERROR]" in l), None)
        return {"running": self.running(), "lines": self.lines[-14:], "progress": self.progress, "error": err,
                "code": self.code, "started": self.started, "ended": self.ended, "opts": self.opts}


PAIR_REST = 4 * 3600   # the same two markers meet at most once in 4 hours


def gem_score(marker_ratings, scene_ratings, scenes):
    """Rarity-weighted quality of a performer, 0-100 (None without rated markers).
    quality: 70 % the best three marker ratings (missing ones count as 40, so one lucky marker isn't enough)
             + 30 % the average Stash rating of their rated scenes (the marker part when there are none);
    density: rated markers per scene (3 or more per scene is full marks);
    rarity:  fewer scenes count for more (1 scene 1, 2 scenes 0.5, 4 scenes 0.33, 16 scenes 0.2),
             because scenes can't be added but markers can.
    gem = quality x (0.6 + 0.4 density) x (0.6 + 0.4 rarity)"""
    if not marker_ratings:
        return None
    top = sorted(marker_ratings, reverse=True)[:3]
    qm = (sum(top) + 40 * (3 - len(top))) / 3
    qs = sum(scene_ratings) / len(scene_ratings) if scene_ratings else qm
    q = 0.7 * qm + 0.3 * qs
    n = max(1, scenes)
    dens = min(1.0, math.log2(1 + len(marker_ratings) / n) / 2)
    rare = 1 / (1 + math.log2(n))
    return round(q * (0.6 + 0.4 * dens) * (0.6 + 0.4 * rare), 1)


class App:
    def __init__(self, args):
        self.args = args
        root = Path(args.cache_dir)
        self.cache = Cache(root)
        want = read_json(self.cache.ui_path, {}).get("model")
        avail = self.cache.models()
        if want and any(x["model"] == want[0] and x["pretrained"] == want[1] for x in avail):
            self.cache.set_model(*want)
        elif avail and not any(x["key"] == self.cache.key for x in avail):
            self.cache.set_model(avail[0]["model"], avail[0]["pretrained"])
        self.lock = threading.Lock()
        self.fetch = FetchJob()
        self.text_job = FetchJob("text")   # text vectors (separate module text_embed.py)
        self.sprite_job = FetchJob("sprites")   # sprite vectors (sprites.py)
        self.text_index = {}
        self.reload()

    def text_idx(self, model_id):
        import text_embed as te
        path = te.model_dir(self.cache.root, model_id) / "vectors.npz"
        if not path.exists():
            raise RuntimeError("No text vectors for this model yet. Build them first.")
        cur = self.text_index.get(model_id)
        if cur is None or cur.mtime != path.stat().st_mtime:
            old_enc = cur._enc if cur else None
            cur = te.TextIndex(self.cache.root, model_id)
            cur._enc = old_enc if model_id != "tfidf" else None   # neural models are slow to load, so reuse
            self.text_index[model_id] = cur
        return cur

    def perf_set_members(self, sid):
        """Performer set ID -> set of performer IDs (None if none)"""
        if not sid:
            return None
        import performers as pf
        st = next((x for x in pf.load_sets(self.cache.root)["sets"] if x["id"] == int(sid)), None)
        return set(st["members"]) if st else None

    def perf_sets_light(self):
        import performers as pf
        return [{"id": x["id"], "name": x["name"], "count": len(x["members"])} for x in pf.load_sets(self.cache.root)["sets"]]

    def best_text_model(self):
        import text_embed as te
        return te.preferred_model(self.cache.root)

    def sprite_idx(self):
        # Prevent simultaneous HTTP requests from loading the same multi-GB index twice.
        lock = self.__dict__.setdefault("_sprite_load_lock", threading.Lock())
        with lock:
            return self._load_sprite_idx()

    def _load_sprite_idx(self):
        import sprites as sp
        d = sp.model_dir(self.cache.root, self.cache.model, self.cache.pretrained)
        mt = (d / "index.json").stat().st_mtime_ns if (d / "index.json").exists() else 0
        key = (self.cache.key, mt)
        prior = getattr(self, "_sprite_key", None)
        # A running build checkpoints every few scenes. Keep the previous in-memory
        # snapshot until this managed job finishes instead of reloading gigabytes at every checkpoint.
        if prior and prior[0] == key[0] and getattr(self, "sprite_job", None) and self.sprite_job.running():
            return self._sprite
        if prior != key:
            t = time.time()
            self._sprite = sp.SpriteIndex(self.cache.root, self.cache.model, self.cache.pretrained)
            self._sprite_key = key
            log(f"Loaded sprite index ({len(self._sprite.scene_ids)} scenes, {len(self._sprite.V)} frames, {time.time() - t:.1f}s)")
        return self._sprite

    def clip_text(self, texts):
        """CLIP text vectors (unit) for 'Look' searches, from the same model as the image vectors.
        The text tower is loaded on first use and kept; the image tower is dropped to save memory."""
        lock = self.__dict__.setdefault("_clip_text_lock", threading.Lock())
        with lock:
            key = (self.cache.model, self.cache.pretrained)
            if self.__dict__.get("_clip_text_key") != key:
                import torch, open_clip
                t = time.time()
                model, _, _ = open_clip.create_model_and_transforms(self.cache.model, pretrained=self.cache.pretrained, device="cpu")
                model.visual = torch.nn.Identity()   # only encode_text is used
                model.eval()
                self._clip_text = (torch, model, open_clip.get_tokenizer(self.cache.model))
                self._clip_text_key, self._clip_text_vecs = key, {}
                log(f"[CLIP] text tower {key[0]} / {key[1]} loaded for Look search ({time.time() - t:.1f}s)")
            torch, model, tok = self._clip_text
            missing = [x for x in dict.fromkeys(texts) if x not in self._clip_text_vecs]
            if missing:
                with torch.no_grad():
                    v = model.encode_text(tok(missing)).float()
                    v = (v / v.norm(dim=-1, keepdim=True)).numpy().astype(np.float32)
                for x, row in zip(missing, v):
                    self._clip_text_vecs[x] = row
                while len(self._clip_text_vecs) > 256:
                    self._clip_text_vecs.pop(next(iter(self._clip_text_vecs)))
            return np.stack([self._clip_text_vecs[x] for x in texts])

    def member_vectors(self, ids, flip):
        """List of marker IDs -> (vectors, flip vectors or None). Markers without vectors are skipped"""
        pos = {m: i for i, m in enumerate(self.emb_ids)}
        rows = [pos[m] for m in ids if m in pos and m not in self.blank]
        if not rows:
            return None, None
        Q = self.emb_vecs[rows].astype(np.float32)
        QF = None
        if flip and self.flips[0]:
            fpos = {m: i for i, m in enumerate(self.flips[0])}
            QF = np.repeat(Q[:, None, :], 3, axis=1).copy()
            for k, r in enumerate(rows):
                j = fpos.get(self.emb_ids[r])
                if j is not None:
                    QF[k] = self.flips[1][j]
        return Q, QF

    def vtt_cues(self, scene):
        """Fetch and remember the scene's VTT so result frames can be shown"""
        import sprites as sp
        cache = self.__dict__.setdefault("_vtt", {})
        if scene["id"] not in cache:
            data = Stash(self.args.stash_url, self.args.api_key).get_bytes(scene.get("vtt", ""))
            cache[scene["id"]] = sp.parse_vtt(data.decode("utf-8", "replace")) if data else []
        return cache[scene["id"]]

    def scene_frames(self, scene_id):
        """A scene's sprite frames and markers, straight from Stash (no vectorizing needed)"""
        import sprites as sp
        q = ("query($id: ID!) { findScene(id: $id) { id title files { path duration } studio { name } performers { name } "
             "paths { sprite vtt } scene_markers { id title seconds end_seconds primary_tag { name } } } }")
        try:
            sc = Stash(self.args.stash_url, self.args.api_key).gql(q, {"id": scene_id})["findScene"]
        except Exception:   # older Stash without end_seconds
            sc = Stash(self.args.stash_url, self.args.api_key).gql(q.replace(" end_seconds", ""), {"id": scene_id})["findScene"]
        if not sc:
            return None
        cache = self.__dict__.setdefault("_vtt_scene", {})
        vtt = (sc.get("paths") or {}).get("vtt") or ""
        hit = cache.get(scene_id)
        if not hit or time.time() - hit[0] > 300:   # re-read after 5 min (the sprite may have been regenerated)
            data = Stash(self.args.stash_url, self.args.api_key).get_bytes(vtt) if vtt else None
            cues = sp.parse_vtt(data.decode("utf-8", "replace")) if data else []
            spr = (sc.get("paths") or {}).get("sprite") or ""
            ver = hashlib.md5(data + spr.encode()).hexdigest()[:10] if data else ""
            if cues:   # "no sprite" is not kept: it may be generated any moment
                cache[scene_id] = (time.time(), cues, ver)
            hit = (time.time(), cues, ver)
        _, cues, ver = hit
        f = (sc.get("files") or [{}])[0]
        return {"id": sc["id"], "title": sc.get("title") or os.path.basename(f.get("path") or "") or sc["id"],
                "studio": (sc.get("studio") or {}).get("name", ""), "performers": [x["name"] for x in sc.get("performers") or []],
                "dur": f.get("duration") or 0, "has_sprite": bool(cues), "sv": ver,
                "cues": [list(c) for c in cues],
                "markers": sorted([{"id": m["id"], "s": m["seconds"], "e": m.get("end_seconds"),
                                    "t": m.get("title") or (m.get("primary_tag") or {}).get("name", "")}
                                   for m in sc.get("scene_markers") or []], key=lambda m: m["s"])}

    def thumb_ver(self):
        """Changes when a fetch rewrites thumbnails, so browsers drop their cached copies"""
        try:
            return int(self.cache.emb_path.stat().st_mtime)
        except OSError:
            return 0

    def scenes_state(self):
        """Everything the Scenes page needs: Stash's scene list (from Refresh list) plus the markers we have per scene"""
        import sprites as sp
        data = read_json(sp.root(self.cache.root) / "scenes.json", {})
        scenes = data.get("scenes", [])
        emb = set(self.emb_ids)
        hid = self.hidden()   # Hidden markers don't count here either
        mk, mtags = {}, {}
        for m in self.markers:
            if m["id"] not in emb or m.get("deleted") or m["id"] in hid:
                continue
            sid = str(m["scene_id"])
            r = self.meta.get(m["id"], {}).get("rating")
            mk.setdefault(sid, []).append([m["id"], m["seconds"], m.get("title") or m.get("primary_tag") or "", r])
            names = mtags.setdefault(sid, set())
            names.update([m.get("primary_tag") or "", m.get("title") or ""] + [x["name"] for x in m.get("tags") or []])
        for v in mk.values():
            v.sort(key=lambda x: x[1])
        by_marker = {m["id"]: str(m["scene_id"]) for m in self.markers}
        sets = [{"id": x["id"], "name": x["name"],
                 "scenes": sorted({by_marker[str(i)] for i in x.get("pos", []) if str(i) in by_marker and str(i) not in hid})}
                for x in self.sets["sets"]]
        public = self.stash_public()
        return {"scenes": scenes, "fetched": data.get("fetched"), "has_play": data.get("has_play", True),
                "old_list": bool(scenes) and "updated" not in scenes[0],
                "tv": self.thumb_ver(), "markers": mk, "loss": self.loss_sums()[0], "mtags": {k: sorted(x for x in v if x) for k, v in mtags.items()},
                "sets": sets, "perf_sets": self.perf_sets_light(), "player": self.player,
                "stash_url": public, "stream_key": self.args.api_key or "", "palias": self.perf_aliases(),
                "wtext": self.watch_text("s")}   # Feedback comments, for the filter box

    def perf_img(self, pid):
        """A performer's picture from Stash, small and kept in cache/pimg (for Feedback)."""
        if not str(pid).isdigit():
            return None
        d = self.cache.root / "pimg"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{pid}.jpg"
        if f.exists() and time.time() - f.stat().st_mtime < 7 * 86400:
            return f.read_bytes()
        raw = Stash(self.args.stash_url, self.args.api_key).get_bytes(f"/performer/{pid}/image")
        if not raw:
            return f.read_bytes() if f.exists() else None
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            if im.width > 240:
                im = im.resize((240, max(1, round(im.height * 240 / im.width))), Image.LANCZOS)
            buf = io.BytesIO(); im.save(buf, "JPEG", quality=82); out = buf.getvalue()
        except Exception:
            out = raw
        f.write_bytes(out)
        return out

    def scene_shot(self, sid):
        """The scene's screenshot, shrunk to 480 px wide and kept on disk (a new file when Stash's screenshot changes)"""
        import sprites as sp
        lp = sp.root(self.cache.root) / "scenes.json"
        mt = lp.stat().st_mtime if lp.exists() else 0
        if getattr(self, "_shot_mt", None) != mt:
            self._shot_mt = mt
            self._shot_url = {s["id"]: s.get("shot") for s in read_json(lp, {}).get("scenes", [])}
        url = self._shot_url.get(sid)
        stash = Stash(self.args.stash_url, self.args.api_key)
        if not url:
            try:
                sc = stash.gql("query($id: ID!) { findScene(id: $id) { paths { screenshot } } }", {"id": sid})["findScene"] or {}
                url = (sc.get("paths") or {}).get("screenshot")
            except Exception:
                url = None
        if not url:
            return None
        d = self.cache.root / "shots"
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"{sid}-{hashlib.md5(url.encode()).hexdigest()[:8]}.jpg"
        if f.exists():
            return f.read_bytes()
        raw = stash.get_bytes(url)
        if not raw:
            return None
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            if im.width > 480:
                im = im.resize((480, max(1, round(im.height * 480 / im.width))), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=80)
            out = buf.getvalue()
        except Exception:
            out = raw
        for old in d.glob(f"{sid}-*.jpg"):
            old.unlink(missing_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(out)
        replace_file(tmp, f)
        return out

    def perf_idx(self):
        """Performer index. Rebuilt when the source data, image vectors or text vectors change"""
        import performers as pf
        import text_embed as te
        dpath = pf.perf_root(self.cache.root) / "data.json"
        if not dpath.exists():
            raise RuntimeError("No performer data yet. Tap Update from Stash.")
        tmodel, tmt = None, 0
        tmodel = te.preferred_model(self.cache.root)
        if tmodel:
            tmt = (te.text_root(self.cache.root) / tmodel / "vectors.npz").stat().st_mtime
        sidx = self.sprite_idx() if pf.LOOK_ON else None   # Look is off: the multi-GB sprite vectors aren't needed here
        key = (dpath.stat().st_mtime, self.cache.key, len(self.emb_ids), self.loaded_mtimes, tmodel, tmt,
               self._sprite_key if pf.LOOK_ON else None,
               hash(frozenset(self.ignored)), self.meta_ver, hash(self.hidden()))
        self._perf_sec = 0
        lock = self.__dict__.setdefault("_perf_lock", threading.RLock())
        with lock:   # a page and the background refresh may ask at the same time: build once
            return self._perf_build(pf, te, dpath, tmodel, sidx, key)

    def _perf_build(self, pf, te, dpath, tmodel, sidx, key):
        if getattr(self, "_perf_key", None) != key:
            t = time.time()
            tidx = self.text_idx(tmodel) if tmodel else None
            over = {mid: [x["id"] for x in md["performers"]] for mid, md in self.meta.items() if md.get("performers") is not None}
            self._perf = pf.PerfIndex(read_json(dpath, {}), self.markers, self.emb_ids, self.emb_vecs, tidx, sidx,
                                      frozenset(self.ignored), marker_perfs=over, hidden=self.hidden())
            self._perf.text_model, self._perf.built = tmodel, read_json(dpath, {}).get("built", "")
            self._perf.gdir = pf.perf_root(self.cache.root) / "groups"   # saved Groups results
            self._perf_key = key
            self._perf_sec = self._perf_last_build = round(time.time() - t, 2)
            log(f"Built performer index ({len(self._perf.ids)} performers, views {self._perf.available()}, {time.time() - t:.1f}s)")
        return self._perf

    def _mtimes(self):
        return tuple(f.stat().st_mtime if f.exists() else 0
                     for f in (self.cache.markers_path, self.cache.emb_path, self.cache.flip_path))

    def reload_if_changed(self):
        """Use new data without restarting, even after fetch was run in another window"""
        if self._mtimes() != self.loaded_mtimes:
            keep = (self.ignored, self.params, self.explore, self.player, self.perf_weights, self.allow_write, self.preview_kind)
            self.reload()
            (self.ignored, self.params, self.explore, self.player, self.perf_weights, self.allow_write,
             self.preview_kind) = keep
            log(f"Reloaded data: {len(self.markers)} markers / {len(self.emb_ids)} embeddings")
            return True
        return False

    def reload(self):
        self.loaded_mtimes = self._mtimes()
        self.markers = read_json(self.cache.markers_path, [])
        # Marker Clusters' own data per marker (never written to Stash): rating 0-100, performer override
        self.meta_path = self.cache.root / "marker_meta.json"
        self.meta = read_json(self.meta_path, {})
        self.meta_ver = getattr(self, "meta_ver", 0) + 1
        self.check_changed()
        if getattr(self, "mcprev", None):   # MC preview videos of markers changed in Stash are made again
            self.mcprev.check(self.markers)
        self.emb_ids, self.emb_vecs = self.cache.load_embeddings()
        self.flips = self.cache.load_flips()   # (ids, vecs) / ([], None)
        if not hasattr(self, "tuned"):   # tuned image space for Auto and sprite search (tuned.py); None = plain CLIP
            import tuned
            self.tuned = tuned.load(self.cache.model, self.cache.pretrained)
            if self.tuned is not None and self.emb_vecs is not None and len(self.emb_vecs) and self.tuned.TV.shape[1] != self.emb_vecs.shape[1]:
                self.tuned = None   # vectors of another size: plain CLIP
            if self.tuned:
                log(f"Auto and sprite search use the tuned image space ({tuned.FILE.name})")
        ui = read_json(self.cache.ui_path, {})
        self.ignored = set(ui.get("ignored", []))
        self.params = {**DEFAULT_PARAMS, **ui.get("params", {})}
        self.explore = ui.get("explore", {})
        self.player = ui.get("player", {"mode": "one", "id": "infuse"})
        self.preview_kind = ui.get("preview_kind", "webp")   # marker details: "webp" (animated image) or "video" (mp4)
        self.bk_job = None   # a backup being saved on the PC (Settings → Backup)
        self.backup_dir = ui.get("backup_dir", "")   # where backups go on the PC ("" = <program>/backups)
        self.mcprev_auto = bool(ui.get("mcprev_auto", True))   # make Marker Clusters' own preview when a marker gets a rating
        self.allow_write = bool(ui.get("allow_write", False))   # tag editing writes to Stash; off unless turned on in Settings
        self.perf_weights = ui.get("perf_weights")
        self.sets_path = self.cache.root / "sets.json"
        self.sets = read_json(self.sets_path, {"next_id": 1, "sets": []})
        self.result = read_json(self.cache.model_dir / "result.json", None)
        t = time.time()
        self.blank = blank_flags(self.cache, self.emb_ids)
        if self.blank:
            log(f"Judged blank (preview not generated etc.): {len(self.blank)} -> left out of clusters and search ({time.time() - t:.1f}s)")
        self._feat_key, self._feat = None, None

    def scene_info(self):
        """{scene id: [studio, code]} from the scene list the Sprites page keeps (sprites/scenes.json); cached by file time"""
        import sprites as sp
        f = sp.root(self.cache.root) / "scenes.json"
        try:
            mt = f.stat().st_mtime
        except OSError:
            return {}
        if getattr(self, "_scn", (None,))[0] != mt:
            out = {}
            for x in read_json(f, {}).get("scenes", []):
                st, cd = x.get("studio") or "", x.get("code") or ""
                if st or cd:
                    out[str(x["id"])] = [st, cd]
            self._scn = (mt, out)
        return self._scn[1]

    def perf_aliases(self):
        """{performer name: [aliases set in Stash]} for the filter boxes (from the performer list, Performers →
        Update from Stash); kept until that file changes"""
        f = self.cache.root / "performers" / "data.json"
        try:
            mt = f.stat().st_mtime
        except OSError:
            return {}
        if getattr(self, "_palias", (None,))[0] != mt:
            d = read_json(f, {})
            self._palias = (mt, {p["name"]: p["aliases"] for p in d.get("performers", []) if p.get("aliases")})
        return self._palias[1]

    def perf_listing(self, idx):
        """The performer list plus numbers from Marker Clusters' own ratings, for sorting:
        mk_max (best marker rating), mk_sum (their total), mk_rated (rated markers), sc_rated / sc_avg (rated scenes in Stash and their
        average), and gem: quality made rarer by few scenes (see gem_score)"""
        import sprites as sp
        hid = self.hidden()
        mk = {}
        for m in self.markers:
            if m.get("deleted") or m["id"] in hid:
                continue
            r = self.meta.get(m["id"], {}).get("rating")
            if r is None:
                continue
            for x in self.eff_perfs(m):
                mk.setdefault(str(x.get("id")), []).append(r)
        sc = {}
        for x in read_json(sp.root(self.cache.root) / "scenes.json", {}).get("scenes", []):
            if x.get("rating") is not None:
                for pid in x.get("pids") or []:
                    sc.setdefault(str(pid), []).append(x["rating"])
        out, lsum = [], self.loss_sums()[1]
        for p in idx.listing():
            rs = sorted(mk.get(p["id"], []), reverse=True)
            ss = sc.get(p["id"], [])
            extra = {"mk_rated": len(rs), "mk_max": rs[0] if rs else None, "mk_sum": sum(rs) if rs else None,
                     "sc_rated": len(ss), "sc_avg": round(sum(ss) / len(ss)) if ss else None}
            extra["gem"] = gem_score(rs, ss, p.get("lib_scenes") or 0)
            if lsum.get(p["id"]):
                extra["loss"] = lsum[p["id"]]
            out.append({**p, **extra})
        return out

    def bk_dir(self):
        """The backup folder: the one chosen in Settings → Backup, otherwise <program>/backups"""
        return Path(self.backup_dir) if self.backup_dir else HERE / "backups"

    def bk_find(self, name):
        """A backup by file name, in the chosen folder or the program's own"""
        name = os.path.basename(name or "")
        if not (name.startswith("marker-cluster-backup-") and name.endswith(".zip")):
            return None
        for d in (self.bk_dir(), HERE / "backups"):
            if (d / name).is_file():
                return d / name
        return None

    def hidden(self):
        """Markers in the special Custom cluster "Hidden" (sets.json "hidden"): left out of clustering and
        similar-marker search, and hidden everywhere in Marker Clusters except Custom → Hidden"""
        return frozenset(str(x) for x in self.sets.get("hidden", []))

    def gone_hide(self):
        """With Gone on (Settings → Gone), markers deleted in Stash are kept for the Gone page only: left out of
        clustering, search and every list here. Off: they stay in, marked Deleted, as before."""
        import gone
        f = gone.root(self.cache.root) / "gone.json"
        key = (f.stat().st_mtime if f.exists() else 0, len(self.markers))
        if getattr(self, "_gone_key", None) != key:
            on = gone.opts(self.cache.root)["on"]
            self._gone_hide = frozenset(m["id"] for m in self.markers if m.get("deleted")) if on else frozenset()
            self._gone_key = key
        return self._gone_hide

    def exclude(self):
        base = frozenset(self.blank) if self.params.get("exclude_blank", True) else frozenset()
        return base | self.hidden() | self.gone_hide()

    def features(self):
        key = json.dumps([sorted(self.ignored), self.params, len(self.emb_ids), len(self.flips[0]),
                          sorted(self.exclude())], sort_keys=True)
        if key != self._feat_key:
            self._feat = build_features(self.markers, self.emb_ids, self.emb_vecs,
                                        self.ignored, self.params, self.exclude(), self.flips)
            self._feat_key = key
        return self._feat

    def eff_perfs(self, m):
        """Performers of a marker: its own override if set here, otherwise its scene's performers"""
        o = self.meta.get(m["id"], {}).get("performers")
        return o if o is not None else (m.get("performers") or [])

    def all_performers(self):
        """Every performer we know: fetched performer data, plus everyone on a marker's scene"""
        import performers as pf
        out = {}
        dpath = pf.perf_root(self.cache.root) / "data.json"
        for p in read_json(dpath, {}).get("performers", []) if dpath.exists() else []:
            out[str(p["id"])] = p["name"]
        for m in self.markers:
            for x in m.get("performers") or []:
                out.setdefault(str(x["id"]), x["name"])
        return [{"id": k, "name": v} for k, v in sorted(out.items(), key=lambda kv: kv[1].lower())]

    def set_marker_meta(self, mid, data):
        """Save rating and/or performer override for one marker in marker_meta.json (local only)"""
        mid = str(mid)
        m = next((x for x in self.markers if x["id"] == mid), None)
        if m is None:
            return None, "Unknown marker."
        cur = dict(self.meta.get(mid, {}))
        if "rating" in data:
            v = data["rating"]
            if v is None or v == "":
                cur.pop("rating", None); cur.pop("r0", None); cur.pop("s0", None)
                if self.losses()["n"].pop(mid, None) is not None:   # Clear: its losses go too
                    write_json(self.cache.root / "losses.json", self._loss)
            else:
                cur["rating"] = max(0, min(100, int(round(float(v)))))
                cur["r0"] = cur["rating"]   # set by hand: the starting point for battle ratings
                cur.pop("s0", None)
                if self.battle_log()["log"]:   # battles have begun: the number means "where that rating is shown now"
                    import ranking
                    others = {k: x for k, x in self.battle_fit(save=False).items() if k != mid}
                    st = ranking.strength_at(cur["rating"], others)
                    if st is not None:
                        cur["s0"] = round(st, 4)
        if "performers" in data:
            ids = data["performers"]
            if ids is None:
                cur.pop("performers", None)   # back to the scene's performers
            else:
                names = {p["id"]: p["name"] for p in self.all_performers()}
                cur["performers"] = [{"id": str(i), "name": names.get(str(i), str(i))} for i in dict.fromkeys(map(str, ids))]
        if cur.get("rating") is None and "performers" not in cur and cur.get("r0") is None:
            self.meta.pop(mid, None)
        else:
            cur["updated"] = time.strftime("%Y-%m-%d %H:%M")
            self.meta[mid] = cur
        write_json(self.meta_path, self.meta)
        self.meta_ver += 1
        if "rating" in data:
            self.dud_sync(set(self.loss_apply()) | {mid})   # rated above 5 by hand: its losses are cleared too
        mp = getattr(self, "mcprev", None)
        if mp and self.mcprev_auto and cur.get("rating") is not None and not m.get("deleted"):
            mp.enqueue([mid], front=True)   # rated: make its own quick-loading preview
        return self.ui_marker_meta(m), None

    # ── Held tag edits (marker details add / remove, tags copied in battles), gathered per marker. The first
    # edit of a marker opens its batch; every edit (request) joins it and restarts the wait, and TAG_HOLD seconds
    # after the last one the batch is written to Stash in one go (one read, one write), in the background.
    # Undo of a request while it waits: that request is taken out of the batch; Stash never sees it. Once sent,
    # Undo does nothing here (Settings → Recent edits undoes written edits). The page
    # shows the edits at once (tags_now applies the waiting ones). Waiting batches are kept in
    # cache/tag_pending.json, so a restart in between still writes them.
    TAG_HOLD = 6   # s after the marker's last edit (the page's Undo toast is a little shorter, so Undo is in time)
    def perf_refresh(self):
        """Background refresh of the Performers caches made for Groups (performer index, then the Groups result
        for the settings used last), about once an hour, so the page opens on a ready result.
        The two steps are spaced (PERF_BG_GAP) so they don't run together. A step waits while the Performers page
        was used recently or a fetch, sprite build or preview job is running. Nothing old is ever served:
        the index is rebuilt only when its sources changed, and saved results carry the data's fingerprint."""
        if getattr(self, "_perf_bg", None):
            return
        self._perf_bg = True

        def quiet():
            mc = getattr(self, "mcprev", None)
            busy_prev = bool(mc and (mc.current or mc.queue))
            return (time.time() - getattr(self, "_perf_used", 0) > PERF_BG_IDLE and not self.fetch.running()
                    and not self.sprite_job.running() and not busy_prev)

        def work():
            import performers as pf
            nxt = {"index": time.time() + PERF_BG_GAP, "groups": time.time() + 2 * PERF_BG_GAP}
            while True:
                time.sleep(min(60, PERF_BG_GAP))
                try:
                    root = pf.perf_root(self.cache.root)
                    if not (root / "data.json").exists():
                        continue
                    now = time.time()
                    if now >= nxt["index"] and quiet():
                        old = getattr(self, "_perf_key", None)
                        self.perf_idx()
                        if self._perf_key != old:
                            log(f"Background: performer index rebuilt ({self._perf_sec}s)")
                        nxt["index"] = now + PERF_BG_EVERY
                        nxt["groups"] = max(nxt["groups"], now + PERF_BG_GAP)   # spaced from the index step
                        continue
                    last = read_json(root / "groups" / "last.json", None)
                    if last and now >= nxt["groups"] and quiet():
                        old = getattr(self, "_perf_key", None)
                        idx = self.perf_idx()
                        if self._perf_key != old:   # the index had to be rebuilt first: Groups waits one gap
                            log(f"Background: performer index rebuilt ({self._perf_sec}s)")
                            nxt["groups"] = now + PERF_BG_GAP
                            continue
                        w = {**pf.DEFAULT_WEIGHTS, **(last.get("weights") or {})}
                        r = idx.groups(w, int(last.get("min_size", 5)), int(last.get("min_scenes", 2)), remember=False)
                        if not r["timing"].get("reused"):
                            log(f"Background: Groups computed ({r['timing'].get('total')}s)")
                        nxt["groups"] = now + PERF_BG_EVERY
                        nxt["index"] = max(nxt["index"], now + PERF_BG_GAP)
                except Exception as e:
                    log(f"Background performer refresh: {e}")
                    nxt = {k: time.time() + PERF_BG_EVERY for k in nxt}

        threading.Thread(target=work, daemon=True, name="perf-refresh").start()

    # ── Liked / Disliked: markers ("m") and scenes ("s") to come back to; ↗ opens their details.
    #    v = "up" (👍 worth coming back to) or "down" (👎 not wanted: to clear out later) ──
    def watch_text(self, k):
        """Feedback comments as text for the filter boxes: {id: all its comments joined}, for markers "m", scenes "s"
        or performers "p". (Gone's notes are Gone's own; they are not here.)"""
        return {x["id"]: " ".join(c.get("text") or "" for c in x.get("comments") or [])
                for x in self._watch()["items"] if x["k"] == k and x.get("comments")}

    def _watch(self):
        """Feedback items: {k: "m" | "s", id, v: "up" | "down" | None, vt: when v was set, added: first seen (epoch s),
        last: latest activity, comments: [{t: epoch s, text}]}. An item with no thumb and no comment is dropped.
        Items from before 1.44 (added as text, one "note") are converted when read."""
        if not hasattr(self, "_wl"):
            wl = read_json(self.cache.root / "likes.json", {"items": []})
            for x in wl["items"]:
                if isinstance(x.get("added"), str):
                    try:
                        x["added"] = int(time.mktime(time.strptime(x["added"], "%Y-%m-%d %H:%M")))
                    except ValueError:
                        x["added"] = int(time.time())
                x.setdefault("v", "up")
                x.setdefault("vt", x["added"] if x["v"] else None)
                x.setdefault("comments", [])
                if x.get("note"):
                    x["comments"].append({"t": x["added"], "text": x.pop("note")})
                x.setdefault("last", max([x["added"]] + [c["t"] for c in x["comments"]]))
            self._wl = wl
            self._wl_lock = threading.Lock()
        return self._wl

    def watch_state(self):
        wl = self._watch()
        import sprites as sp
        from collections import defaultdict
        by_id = {m["id"]: m for m in self.markers}
        stitle = {str(x["id"]): x.get("title") or os.path.basename(x.get("file") or "") or "" for x in
                  read_json(sp.root(self.cache.root) / "scenes.json", {}).get("scenes", [])}
        import performers as pf_mod
        pname = {str(p["id"]): p for p in read_json(pf_mod.perf_root(self.cache.root) / "data.json", {}).get("performers", [])}
        mk_of = defaultdict(int)
        for m in self.markers:
            if not m.get("deleted"):
                mk_of[str(m["scene_id"])] += 1
        out = []
        # order: items not placed by hand first (latest activity first), then the ones placed by hand, in their order
        pos = {key: i for i, key in enumerate(wl.get("order") or [])}
        def okey(x):
            i = pos.get(f'{x["k"]}:{x["id"]}')
            return (0, -x.get("last", 0)) if i is None else (1, i)
        for it in sorted(wl["items"], key=okey):
            e = dict(it)
            if f'{it["k"]}:{it["id"]}' in pos:
                e["pl"] = 1   # placed by hand (in My order); the rest are new, shown above it
            if it["k"] == "m":
                m = by_id.get(it["id"])
                if m:
                    e.update(t=m.get("title") or m.get("primary_tag") or "", sc=str(m["scene_id"]), s=m.get("seconds", 0),
                             r=self.meta.get(it["id"], {}).get("rating"), d=bool(m.get("deleted")),
                             st=stitle.get(str(m["scene_id"]), ""), pf=[x["name"] for x in self.eff_perfs(m)])
                else:
                    e["gone"] = True
            elif it["k"] == "p":
                pf = pname.get(it["id"])
                e.update(t=(pf or {}).get("name") or "", dis=(pf or {}).get("dis") or "", sn=(pf or {}).get("scenes"), r=(pf or {}).get("rating"))
                if pf is None:
                    e["gone"] = True
            else:
                e.update(t=stitle.get(it["id"], ""), mk=mk_of.get(it["id"], 0))
            out.append(e)
        return {"items": out, "tv": self.thumb_ver(), "now": int(time.time()), "ordered": bool(wl.get("order"))}

    def uniqueness(self, k=5):
        """{marker id: 1 - mean similarity to its k closest markers in other scenes}, in the space Auto uses (tuned
        when present). High = nothing much like it elsewhere. Blank markers and ones without vectors are left out."""
        key = (len(self.emb_ids), self.emb_ids[-1] if self.emb_ids else None, getattr(self.tuned, "key", None), len(self.blank),
               len(self.gone_hide()))
        if getattr(self, "_uniq_key", None) == key:
            return self._uniq
        t = time.time()
        sc_of = {m["id"]: str(m.get("scene_id")) for m in self.markers}
        gh = self.gone_hide()
        rows = [i for i, m in enumerate(self.emb_ids) if m not in self.blank and m not in gh]
        if len(rows) <= k:
            return {"scores": {}, "k": k}
        V = np.asarray(self.emb_vecs, np.float32)[rows]
        U = self.tuned(V) if self.tuned is not None else V / np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-12)
        ids = [self.emb_ids[i] for i in rows]
        sc = np.array([sc_of.get(m, "") for m in ids], dtype=object)
        out = {}
        for a in range(0, len(ids), 1000):
            S = U[a:a + 1000] @ U.T
            S[sc[a:a + 1000][:, None] == sc[None, :]] = -2.0   # itself and its own scene don't count
            top = -np.partition(-S, k - 1, axis=1)[:, :k]
            for m, v in zip(ids[a:a + 1000], 1.0 - top.mean(axis=1)):
                out[m] = round(float(v), 4)
        self._uniq_key, self._uniq = key, {"scores": out, "k": k, "engine": "tuned" if self.tuned is not None else "clip"}
        log(f"Uniqueness of {len(out)} markers ({time.time() - t:.1f}s)")
        return self._uniq

    def watch_order(self, order=None, reset=False):
        """Feedback list in the order set by hand (drag and drop): keys "m:<id>" / "s:<id>". reset: latest activity first again."""
        wl = self._watch()
        if reset:
            wl.pop("order", None)
        else:
            have = {f'{x["k"]}:{x["id"]}' for x in wl["items"]}
            wl["order"] = [k for k in dict.fromkeys(str(x) for x in order or []) if k in have]
        write_json(self.cache.root / "likes.json", wl)
        return self.watch_state()

    def _witem(self, k, iid, make=False):
        wl = self._watch()
        it = next((x for x in wl["items"] if x["k"] == k and x["id"] == iid), None)
        if it is None and make:
            now = int(time.time())
            it = {"k": k, "id": iid, "v": None, "vt": None, "added": now, "last": now, "comments": []}
            wl["items"].append(it)
        return it

    def _wsave(self, it):
        wl = self._watch()
        if it is not None and not it["v"] and not it["comments"]:
            wl["items"] = [x for x in wl["items"] if x is not it]
        write_json(self.cache.root / "likes.json", wl)

    def watch_set(self, k, iid, v):
        """👍 / 👎 / off. Taking the thumb off keeps the item while it has comments (a neutral item)."""
        if k not in ("m", "s", "p") or not iid or v not in ("up", "down", None):
            raise ValueError("bad item")
        self._watch()
        with self._wl_lock:
            it = self._witem(k, iid, make=bool(v))
            if it is not None:
                now = int(time.time())
                it["v"], it["vt"], it["last"] = v, (now if v else None), now
                self._wsave(it)
        return {"ok": True, "v": v, "n": len(self._wl["items"])}

    def watch_comment(self, k, iid, text=None, drop=None):
        """Add a comment ({text}) or remove one ({drop: its time}); a comment alone makes a neutral item."""
        if k not in ("m", "s", "p") or not iid:
            raise ValueError("bad item")
        self._watch()
        with self._wl_lock:
            if drop is not None:
                it = self._witem(k, iid)
                if it is None:
                    return {"ok": False, "error": "no such item"}
                it["comments"] = [c for c in it["comments"] if c["t"] != int(drop)]
            else:
                text = str(text or "").strip()[:1000]
                if not text:
                    return {"ok": False, "error": "empty comment"}
                it = self._witem(k, iid, make=True)
                now = int(time.time())
                t = max([now] + [c["t"] + 1 for c in it["comments"]])   # unique per item (used to remove one)
                it["comments"].append({"t": t, "text": text})
                it["last"] = t
            self._wsave(it)
            gone = it not in self._wl["items"]
        return {"ok": True, "item": None if gone else it}

    # ── Scene Gem hunt: when each scene was last shown (unseen ones are drawn first), scenes without a preview ──
    def shunt(self, seen=None, nopreview=None):
        p = self.cache.root / "scene_hunt.json"
        lock = self.__dict__.setdefault("_sh_lock", threading.Lock())
        with lock:
            d = read_json(p, {"seen": {}, "nopreview": {}})
            now = int(time.time())
            if seen or nopreview:
                for x in seen or []:
                    d["seen"][x] = now
                if nopreview:
                    d["nopreview"][str(nopreview)] = now
                write_json(p, d)
            # a missing preview is checked again after a week (it may have been generated since)
            d["nopreview"] = {k: v for k, v in d["nopreview"].items() if now - v < 7 * 86400}
            return d

    def tagq(self):
        if not hasattr(self, "_tq"):
            p = self.cache.root / "tag_pending.json"
            d = read_json(p, {})
            self._tq = {"jobs": [j for j in d.get("jobs", []) if j.get("reqs")], "next": d.get("next", 1),
                        "err": None, "cur": None, "fail": {}, "lock": threading.RLock(), "ev": threading.Event(), "path": p}
            threading.Thread(target=self._tq_worker, daemon=True, name="tag-edits").start()
        return self._tq

    def _tq_save(self):
        q = self._tq
        write_json(q["path"], {"jobs": q["jobs"], "next": q["next"]})

    def tagq_add(self, mid, add=(), remove=(), label=""):
        """One request (some tags to add / remove on one marker). Returns its id (for Undo)"""
        q = self.tagq()
        mid = str(mid)
        with q["lock"]:
            rid = q["next"]; q["next"] += 1
            req = {"id": rid, "add": [str(t) for t in add], "remove": [str(t) for t in remove], "label": label}
            b = next((j for j in q["jobs"] if j.get("mid") == mid), None)
            if b is None:
                b = {"mid": mid, "reqs": []}
                q["jobs"].append(b)
            b["reqs"].append(req)
            b["due"] = time.time() + self.TAG_HOLD   # wait again from the last edit
            self._tq_save()
        q["ev"].set()
        return rid

    def tagq_undo(self, rid):
        """Take a request back out of its waiting batch (Stash never sees it). "sent" when it is no longer waiting"""
        q = self.tagq()
        with q["lock"]:
            for b in q["jobs"]:
                for r in b.get("reqs", []):
                    if r["id"] == rid:
                        b["reqs"].remove(r)
                        if not b["reqs"]:
                            q["jobs"].remove(b)
                        self._tq_save()
                        return "dropped"
        return "sent"

    def tagq_state(self, rid=None):
        q = self.tagq()
        with q["lock"]:
            err, q["err"] = q["err"], None
            out = {"n": sum(len(b.get("reqs", [])) for b in q["jobs"]) + (len(q["cur"]["reqs"]) if q["cur"] else 0),
                   **({"err": err} if err else {})}
            if rid is not None:
                held = any(r["id"] == rid for b in q["jobs"] + ([q["cur"]] if q["cur"] else []) for r in b.get("reqs", []))
                out["job"] = "held" if held else "failed" if rid in q["fail"] else "done"
                if rid in q["fail"]:
                    out["err"] = q["fail"][rid]
            return out

    @staticmethod
    def _net(reqs):
        """The batch's requests in order → {tag: (remove?, request id, label)}: the last request about a tag decides"""
        ops = {}
        for r in reqs:
            for t in r["remove"]:
                ops.pop(t, None); ops[t] = (True, r["id"], r.get("label") or "")
            for t in r["add"]:
                ops.pop(t, None); ops[t] = (False, r["id"], r.get("label") or "")
        return ops

    def tags_now(self, m):
        """A marker's tag ids with the waiting (not yet written) edits applied"""
        g = [str(x["id"]) for x in m.get("tags") or []]
        q = getattr(self, "_tq", None)
        if not q:
            return g
        with q["lock"]:
            for b in ([q["cur"]] if q["cur"] else []) + q["jobs"]:
                if b.get("mid") == m["id"]:
                    for t, (rm, _r, _l) in self._net(b["reqs"]).items():
                        if rm:
                            g = [x for x in g if x != t]
                        elif t not in g:
                            g.append(t)
        return g

    def _tq_retry(self, fn):
        """Run one Stash edit; while a fetch holds the lock, wait for it (up to 10 minutes)"""
        for _ in range(120):
            self.reload_if_changed()   # a fetch that finished meanwhile: work on its new marker list
            res, err = fn()
            if err and "fetch is running" in err:
                time.sleep(5)
                continue
            return res, err
        return None, "a fetch kept running"

    def edit_marker_tags(self, mid, ops):
        """Write one marker's tag changes in one go: ops {tag: (remove?, request id, label)}. The marker's tags are read
        fresh from Stash first; the primary tag is never touched. Each changed tag is its own logged edit (so it can
        be undone alone). Returns ({tag: edit id}, error)"""
        lock = FileLock(self.cache.root / "fetch.lock")
        if not lock.acquire():
            return None, "A fetch is running. Edit tags after it finishes."
        try:
            m = next((x for x in self.markers if x["id"] == mid), None)
            if m is None or m.get("deleted") or not m.get("scene_id"):
                return {}, None
            st = Stash(self.args.stash_url, self.args.api_key)
            q = "query($id: ID!) { findScene(id: $id) { scene_markers { id primary_tag { id name } tags { id name } } } }"
            c = next((x for x in (st.gql(q, {"id": m["scene_id"]})["findScene"] or {}).get("scene_markers") or []
                      if str(x["id"]) == mid), None)
            if c is None:
                return {}, None
            tids = [str(t["id"]) for t in c.get("tags") or []]
            prim = str((c.get("primary_tag") or {}).get("id", ""))
            new, changed = list(tids), []
            for t, (rm, _r, _l) in ops.items():
                if rm and t in new:
                    new.remove(t); changed.append(t)
                elif not rm and t not in new and t != prim:
                    new.append(t); changed.append(t)
            out = {}
            if changed:
                c = st.set_marker_tags(mid, new)
                m.update({k: v for k, v in slim_marker({**c, "scene": {}}).items() if k in ("tags", "primary_tag")})
                write_json(self.cache.markers_path, self.markers)
                self.loaded_mtimes = self._mtimes()   # our own write: no full reload needed
                self._feat_key = None                 # tags changed: rebuild features on the next Re-cluster
                for t in changed:
                    rm, _r, label = ops[t]
                    out[t] = self.log_tag_edit({"op": "remove" if rm else "add", "tag": t, "tag_name": self.tag_name(t),
                                                "markers": [mid], "label": label})["id"]
            return out, None
        except Exception as e:
            return None, f"Stash refused the change: {e}"[:200]
        finally:
            lock.release()

    def _tq_worker(self):
        q = self._tq
        while True:
            with q["lock"]:
                now = time.time()
                job = next((j for j in q["jobs"] if j.get("due", 0) <= now), None)
                if job:
                    q["jobs"].remove(job)
                    q["cur"] = job
                wait = None if job else min((j.get("due", 0) for j in q["jobs"]), default=None)
            if not job:
                q["ev"].wait(30 if wait is None else max(0.05, wait - time.time()))
                q["ev"].clear()
                continue
            try:
                ops = self._net(job["reqs"])
                if not ops:
                    continue
                res, err = self._tq_retry(lambda: self.edit_marker_tags(job["mid"], ops))
                with q["lock"]:
                    if err:
                        for r in job["reqs"]:
                            q["fail"][r["id"]] = f"Tag edit failed: {err}"[:200]
                        q["err"] = f"Tag edit failed: {err}"[:200]
                    while len(q["fail"]) > 300:
                        q["fail"].pop(next(iter(q["fail"])))
                if res:
                    log(f"Tags: marker {job['mid']} " + " ".join(("−" if ops[t][0] else "+") + self.tag_name(t) for t in res))
            except Exception as e:
                q["err"] = f"Tag edit failed: {e}"[:200]
            finally:
                with q["lock"]:
                    q["cur"] = None
                    self._tq_save()

    def battle_log(self):
        """Battle results (cache/battles.json): who met whom and when, so the same pair waits a while before meeting again"""
        if not hasattr(self, "_blog"):
            self._blog = read_json(self.cache.root / "battles.json", {"log": []})
        return self._blog

    # Losses (cache/losses.json): a counter for markers rated 5 or less (or unrated) that lose a battle. Draws don't
    # count; it is cleared once the marker's rating goes above 5, so losses between well-rated markers never count.
    # Used to grey out duds (rated <= 5 with 3+ losses), make losing unrated markers rarer in Gem hunt and to sort
    # scenes / performers / markers by losses (finding what to delete in Stash).
    LOSS_MAX_R = 5
    def losses(self):
        if not hasattr(self, "_loss"):
            self._loss = read_json(self.cache.root / "losses.json", {"n": {}, "gem": []})
            self._loss.setdefault("n", {}); self._loss.setdefault("gem", [])
        return self._loss

    def loss_of(self, mid):
        """Losses that count now: 0 once the rating is above 5"""
        r = self.meta.get(mid, {}).get("rating")
        return self.losses()["n"].get(mid, 0) if r is None or r <= self.LOSS_MAX_R else 0

    def loss_apply(self, loser=None):
        """Add a loss (if the loser is unrated or rated 5 or less) and clear the counters of markers now above 5.
        Returns {id: count before (None = none)} so it can be taken back"""
        L, prev = self.losses()["n"], {}
        if loser is not None:
            r = self.meta.get(loser, {}).get("rating")
            if r is None or r <= self.LOSS_MAX_R:
                prev[loser] = L.get(loser); L[loser] = L.get(loser, 0) + 1
        for k in list(L):
            r = self.meta.get(k, {}).get("rating")
            if r is not None and r > self.LOSS_MAX_R:
                prev.setdefault(k, L[k]); del L[k]
        if prev:
            write_json(self.cache.root / "losses.json", self._loss)
        return prev

    def is_dud(self, mid):
        """Rated 5 or less and lost 3+ times since: greyed out, no thumbnail video"""
        r = self.meta.get(str(mid), {}).get("rating")
        return r is not None and r <= self.LOSS_MAX_R and self.losses()["n"].get(str(mid), 0) >= 3

    def dud_sync(self, ids):
        """These markers' losses or ratings changed: delete the videos of duds; make them again for ones that stopped being duds"""
        mp = getattr(self, "mcprev", None)
        if not mp:
            return
        ids = [str(x) for x in ids]
        n = mp.drop([x for x in ids if self.is_dud(x)])
        if n:
            log(f"Deleted {n} thumbnail video(s) of greyed-out marker(s)")
        if self.mcprev_auto:
            live = {m["id"] for m in self.markers if not m.get("deleted")}
            mp.enqueue([x for x in ids if x in live and self.meta.get(x, {}).get("rating") is not None], front=True)

    def loss_restore(self, prev):
        L = self.losses()["n"]
        for k, v in (prev or {}).items():
            if v is None:
                L.pop(k, None)
            else:
                L[k] = v
        write_json(self.cache.root / "losses.json", self._loss)

    def loss_map(self):
        """{id: losses that count} for every marker with some (the pages swap theirs for this after a battle)"""
        return {k: n for k in self.losses()["n"] if (n := self.loss_of(k))}

    def gem_loss(self, mid):
        """Gem hunt: the starting marker beat an unrated challenger (nothing else is saved)"""
        mid = str(mid)
        g = self.losses()["gem"]
        g.append(self.loss_apply(mid)); del g[:-200]
        write_json(self.cache.root / "losses.json", self._loss)
        return self.loss_of(mid)

    def gem_undo(self):
        g = self.losses()["gem"]
        if g:
            self.loss_restore(g.pop())

    def loss_sums(self):
        """Losses per scene and per performer (markers not deleted or hidden)"""
        hid, sc, pf = self.hidden(), {}, {}
        for m in self.markers:
            if m.get("deleted") or m["id"] in hid:
                continue
            n = self.loss_of(m["id"])
            if n:
                k = str(m["scene_id"]); sc[k] = sc.get(k, 0) + n
                for x in self.eff_perfs(m):
                    k = str(x.get("id")); pf[k] = pf.get(k, 0) + n
        return sc, pf

    def battle_fit(self, save=True):
        """Work out every rated marker's rating again from all battle results (ranking.py).
        save=True writes the new ratings (marker_meta.json). Returns {id: (rating, strength, sd, battles)}"""
        import ranking
        hid = self.hidden()
        alive = {m["id"] for m in self.markers if not m.get("deleted") and m["id"] not in hid}   # Hidden ones keep their rating, untouched
        ids = [k for k, v in self.meta.items() if v.get("rating") is not None and k in alive]
        for k in ids:   # the hand rating is the starting point; ratings from before battles count as hand ratings
            self.meta[k].setdefault("r0", self.meta[k]["rating"])
        res = ranking.fit(ids, {k: self.meta[k].get("r0") for k in ids},
                          [(e["a"], e["b"], e["w"]) for e in self.battle_log()["log"] if e.get("w") is not None],
                          {k: self.meta[k].get("s0") for k in ids})
        if save:
            changed = 0
            for k, (r, *_rest) in res.items():
                if self.meta[k].get("rating") != r:
                    self.meta[k]["rating"] = r; changed += 1
            write_json(self.meta_path, self.meta)
            self.meta_ver += 1
        return res

    def battle_result(self, a, b, w, promote=None, bm=None):
        """Record one battle and rate everything again. promote: an unrated starting marker that won or drew its
        first battle and so becomes rated (by battles only, no hand rating); a list for a division's title match
        (both may be unrated). bm: the division whose title match this was"""
        a, b = str(a), str(b)
        if isinstance(promote, list):
            promote = [str(x) for x in promote] or None
        elif promote:
            promote = str(promote)
        for k in ([promote] if isinstance(promote, str) else promote or []):
            cur = self.meta.setdefault(k, {})
            cur["rating"] = 50; cur["r0"] = None; cur["updated"] = time.strftime("%Y-%m-%d %H:%M")
        lg = self.battle_log()
        e = {"t": round(time.time()), "a": a, "b": b, "w": float(w), **({"promote": promote} if promote else {}),
             **({"bm": str(bm)} if bm else {})}
        lg["log"].append(e)
        lg["log"] = lg["log"][-20000:]
        res = self.battle_fit()
        lp = self.loss_apply(b if float(w) == 1 else a if float(w) == 0 else None)   # after the new ratings
        if lp:
            e["lp"] = lp
            self.dud_sync(lp)
        write_json(self.cache.root / "battles.json", lg)
        if promote and getattr(self, "mcprev", None) and self.mcprev_auto:
            self.mcprev.enqueue([promote], front=True)
        return res

    def battle_undo(self):
        lg = self.battle_log()
        if not lg["log"]:
            return None, self.battle_fit(save=False)
        e = lg["log"].pop()
        write_json(self.cache.root / "battles.json", lg)
        if e.get("lp"):
            self.loss_restore(e["lp"])
            self.dud_sync(e["lp"])
        pr = e.get("promote")
        for k in ([pr] if isinstance(pr, str) else pr or []):   # it was rated by that battle: back to unrated
            cur = self.meta.get(k, {})
            cur.pop("rating", None); cur.pop("r0", None); cur.pop("s0", None)
            if not cur or set(cur) <= {"updated"}:
                self.meta.pop(k, None)
        return e, self.battle_fit()

    # Bookmarks (cache/bookmarks.json): a Wall filter saved under a name, with its own rating from battles fought
    # inside it. Members are worked out by the Wall page each time (the filter is live); the server keeps the
    # filter, the battles, and the members last sent (for the battle page). The overall rating is the starting
    # point of a bookmark's rating; a bookmark's battles never reach the overall rating, losses or anything else.
    def bm_store(self):
        if not hasattr(self, "_bm"):
            self._bm = read_json(self.cache.root / "bookmarks.json", {"bms": [], "log": {}})
            self._bm.setdefault("bms", []); self._bm.setdefault("log", {})
            self._bm_members = {}
        return self._bm

    def bm_save_store(self):
        write_json(self.cache.root / "bookmarks.json", self._bm)

    def bm_get(self, bid, deleted=False):
        return next((b for b in self.bm_store()["bms"] if b["id"] == str(bid) and (deleted or not b.get("deleted"))), None)

    def bm_list(self):
        st = self.bm_store()
        return [{**b, "battles": len(st["log"].get(b["id"], []))} for b in st["bms"] if not b.get("deleted")]

    def bm_name_taken(self, name, bid=None):
        """Another division (not deleted) already has this name (case and width ignored): a suggestion, else None"""
        names = {norm_text(b["name"]) for b in self.bm_list() if b["id"] != str(bid or "")}
        if norm_text(name) not in names:
            return None
        k = 2
        while norm_text(f"{name} {k}") in names:
            k += 1
        return f"{name} {k}"

    def bm_rename(self, bid, name):
        b = self.bm_get(bid)
        name = str(name or "").strip()[:60]
        if not b or not name or self.bm_name_taken(name, bid):
            return None
        b["name"] = name   # the id stays, so its battles and title history stay with it
        self.bm_save_store()
        return b

    def bm_save(self, name, flt, auto=None, bid=None):
        """New bookmark (or bid: replace that one's filter). flt: the Wall controls; auto: the members of the Auto
        cluster in the filter, so it can be found again after a re-cluster"""
        st = self.bm_store()
        name = str(name or "").strip()[:60] or "Bookmark"
        keep = ("lset", "lps", "lshow", "lq", "scope")
        flt = {k: str(flt.get(k) or "") for k in keep}
        auto = [str(x) for x in (auto or [])][:20000] or None
        b = self.bm_get(bid) if bid else None
        if b:   # a new filter for the same division (its battles stay)
            b.update(name=name, filter=flt, auto=auto)
        else:
            nid = max([int(x["id"]) for x in st["bms"]] or [0]) + 1
            b = {"id": str(nid), "name": name, "filter": flt, "auto": auto, "hue": (nid - 1) % 8,   # its own color (the page's palette)
                 "created": time.strftime("%Y-%m-%d %H:%M")}
            st["bms"].append(b)
        self.bm_save_store()
        return b

    def bm_order(self, ids):
        """The Divisions tab's order, as the person arranged it: these first in this order, any others after"""
        st = self.bm_store()
        rank = {str(x): i for i, x in enumerate(ids or [])}
        st["bms"].sort(key=lambda b: rank.get(b["id"], len(rank)))
        self.bm_save_store()

    def bm_hue(self, bid, hue=None, orb=None):
        """A division's color, one of the page's eight (--dv0..7), or its orb's symbol (a name in icons.js, MC_ORBS)"""
        b = self.bm_get(bid)
        if orb is not None:
            if not b or not re.fullmatch(r"[a-z][a-z-]{0,23}", str(orb)):
                return None
            b["orb"] = str(orb)
            self.bm_save_store()
            return b
        try:
            hue = int(hue)
        except (TypeError, ValueError):
            return None
        if not b or not 0 <= hue <= 7:
            return None
        b["hue"] = hue
        self.bm_save_store()
        return b

    def bm_reset(self, bid):
        """A fresh start for a division's ranking: its battles move to an archive (kept for later analysis), the ladder
        and the title history start again from the overall rating. Title matches already in the overall rating stay."""
        bid = str(bid)
        st = self.bm_store()
        if not self.bm_get(bid):
            return False
        log = st["log"].get(bid) or []
        if log:
            st.setdefault("archive", {}).setdefault(bid, []).append({"t": round(time.time()), "log": log})
        st["log"][bid] = []
        st.setdefault("ladder", {}).pop(bid, None)
        self.bm_save_store()
        return True

    def bm_delete(self, bid):
        """Gone from the list; its battles are kept (each is a choice made in that context, for later analysis)"""
        b = self.bm_get(bid)
        if b:
            b["deleted"] = time.strftime("%Y-%m-%d %H:%M")
            self._bm_members.pop(str(bid), None)
            self.bm_save_store()

    def bm_members(self, bid, ids=None):
        """The members as the Wall page last worked them out (ids given: remember them). Without any: everyone
        who has fought in the bookmark"""
        bid = str(bid)
        self.bm_store()
        if ids is not None:
            alive = {m["id"] for m in self.markers if not m.get("deleted")}
            self._bm_members[bid] = [str(x) for x in ids if str(x) in alive]
        got = self._bm_members.get(bid)
        if got is None:
            got = sorted({x for e in self.bm_store()["log"].get(bid, []) for x in (e["a"], e["b"])})
        return got

    def bm_fit(self, bid, ids=None):
        """The bookmark's rating of its members: Bradley-Terry on its own battles, starting from the overall rating
        (unrated ones from the middle). Returns {id: (rating, strength, sd, battles)}"""
        import ranking
        ids = self.bm_members(bid, ids)
        log = self.bm_store()["log"].get(str(bid), [])
        return ranking.fit(ids, {k: self.meta.get(k, {}).get("rating") for k in ids},
                           [(e["a"], e["b"], e["w"]) for e in log])

    # The ladder (bookmarks.json "ladder": {division id: [marker ids, #1 first]}): a division's ranking. It starts
    # from the overall rating (rated ones by the division's fit, unrated ones below); new members join at the
    # bottom. A challenger that beats the one directly above takes its place; #1 is the champion, who only fights
    # a challenger that has just beaten #2 (a title match, which also counts as an overall battle, won or lost).
    def bm_ladder(self, bid, ids=None):
        bid = str(bid)
        st = self.bm_store()
        lads = st.setdefault("ladder", {})
        old = lads.get(bid) or []
        known = ids is not None or bid in self._bm_members
        members = self.bm_members(bid, ids)
        if known:
            mem = set(members)
            cur = [x for x in old if x in mem]
        else:   # members not sent since the server started: keep the ladder as it is
            cur = list(old)
        have = set(cur)
        new = [x for x in members if x not in have]
        if new:
            rated = lambda k: self.meta.get(k, {}).get("rating")
            if not cur:   # a new ladder: the division's fit (from the overall rating and any battles), unrated ones below
                res = self.bm_fit(bid, members)
                new.sort(key=lambda k: (rated(k) is None, -(res.get(k) or (0, 0))[0], -(res.get(k) or (0, 0))[1], k))
            else:
                new.sort(key=lambda k: (rated(k) is None, -(rated(k) or 0), k))
            cur += new
        if cur != old:
            lads[bid] = cur
            self.bm_save_store()
        return cur

    def bm_result(self, bid, a, b, w, q=None, place=None):
        """One bout. q: a qualifying bout of that marker (nothing moves); place (with q, on its last bout): it goes
        in right above this marker ("" = at the bottom)"""
        bid, a, b, w = str(bid), str(a), str(b), float(w)
        lad = self.bm_ladder(bid)
        for x in (a, b):
            if x not in lad:
                lad.append(x)
        if q:
            q = str(q)
            log = self.bm_store()["log"].setdefault(bid, [])
            e = {"t": round(time.time()), "a": a, "b": b, "w": w, "sw": False, "q": 1}
            if place is not None:
                i = lad.index(q)
                e["mv"] = [q, lad[i - 1] if i > 0 else None]
                lad.pop(i)
                lad.insert(lad.index(str(place)) if str(place) in lad else len(lad), q)
            e["champ"] = lad[0]
            self.bm_store()["ladder"][bid] = lad
            log.append(e)
            del log[:-20000]
            self.bm_save_store()
            return self.bm_fit(bid)
        ia, ib = lad.index(a), lad.index(b)
        dfd, chal = (a, b) if ia < ib else (b, a)
        idd, ic = min(ia, ib), max(ia, ib)
        won = (chal == a and w == 1) or (chal == b and w == 0)
        log = self.bm_store()["log"].setdefault(bid, [])
        e = {"t": round(time.time()), "a": a, "b": b, "w": w, "sw": won, **({"title": 1} if idd == 0 else {})}
        if won:   # the challenger takes the place of the one it beat (the ones between move down one)
            e["mv"] = [chal, lad[ic - 1]]
            lad.pop(ic); lad.insert(idd, chal)
        if idd == 0:   # a title match counts in the overall rating too, won or lost (unrated ones get rated by it)
            self.battle_result(a, b, w, [x for x in (a, b) if self.meta.get(x, {}).get("rating") is None], bm=bid)
            e["xo"] = 1
        e["champ"] = lad[0]   # the title holder right after this battle, kept as it was (the title history)
        self.bm_store()["ladder"][bid] = lad
        log.append(e)
        del log[:-20000]
        self.bm_save_store()
        return self.bm_fit(bid)

    @staticmethod
    def bm_top(res):
        return max(res, key=lambda k: (res[k][0], res[k][1])) if res else None

    def bm_reigns(self, bid):
        """The title history from the champion kept with each battle: [{id, from, to, defenses}], oldest first.
        A defense: a battle the champion fought and was still champion after it."""
        out = []
        for e in self.bm_store()["log"].get(str(bid), []):
            c = e.get("champ")
            if not c:
                continue
            if not out or out[-1]["id"] != c:
                if out:
                    out[-1]["to"] = e["t"]
                out.append({"id": c, "from": e["t"], "to": None, "defenses": 0})
            elif c in (e["a"], e["b"]) and (e.get("title") or "sw" not in e):   # ladder battles: title matches only
                out[-1]["defenses"] += 1
        return out

    def bm_summary(self, members):
        """Divisions tab: per division, its top five by its own rating, the champion's reign and the title history.
        members: {division id: [marker ids as the page worked them out]}"""
        out = []
        for b in self.bm_list():
            ids = members.get(b["id"]) if isinstance(members, dict) else None
            ids = ids if isinstance(ids, list) else None
            res = self.bm_fit(b["id"], ids)
            top = [k for k in self.bm_ladder(b["id"], ids) if k in res]
            reigns = self.bm_reigns(b["id"])
            cur = top[0] if top else None
            show, form = set(top[:10]), {}   # last five results of the ones shown (W / L / D, oldest first)
            fought = set()   # members with at least one bout here
            for e in self.bm_store()["log"].get(b["id"], []):
                fought.update((e["a"], e["b"]))
                for x, sc in ((e["a"], e["w"]), (e["b"], 1 - e["w"])):
                    if x in show:
                        f = form.setdefault(x, [])
                        f.append("W" if sc == 1 else "L" if sc == 0 else "D"); del f[:-5]
            reign = reigns[-1] if reigns and reigns[-1]["id"] == cur and reigns[-1]["to"] is None else None
            out.append({"id": b["id"], "name": b["name"], "filter": b["filter"], "members": len(res), "fought": len(fought & set(res)), "battles": b["battles"],
                        "hue": b.get("hue", (int(b["id"]) - 1) % 8), "orb": b.get("orb"),
                        "top": [[k, res[k][0], res[k][3]] for k in top[:10]],
                        "champ": cur, "defenses": reign["defenses"] if reign else 0, "since": reign["from"] if reign else None,
                        "lineage": reigns[::-1][:30], "form": {k: "".join(v) for k, v in form.items()}})
        return out

    def bm_undo(self, bid):
        bid = str(bid)
        log = self.bm_store()["log"].get(bid, [])
        e = log.pop() if log else None
        if e:
            lad = self.bm_store().setdefault("ladder", {}).get(bid)
            if e.get("mv") and lad is not None:   # the challenger goes back below the one that was above it
                chal, above = e["mv"]
                if chal in lad:
                    lad.remove(chal)
                    lad.insert(lad.index(above) + 1 if above in lad else len(lad), chal)
            if e.get("xo"):   # and the title match leaves the overall rating
                ol = self.battle_log()["log"]
                if ol and ol[-1].get("bm") == bid and {ol[-1]["a"], ol[-1]["b"]} == {e["a"], e["b"]}:
                    self.battle_undo()
            self.bm_save_store()
        return e, self.bm_fit(bid)

    def bm_board(self, bid, ids=None):
        """The division battle page: the ladder, each member's last five results and bouts, the champion's defenses"""
        bid = str(bid)
        lad = self.bm_ladder(bid, ids)
        byid = {m["id"]: m for m in self.markers if not m.get("deleted")}
        scn = self.scene_info()   # scene id → [studio, code]
        info = {}
        for k in lad:
            m = byid.get(k)
            if not m:
                continue
            md = self.ui_marker_meta(m)
            cd = scn.get(str(m["scene_id"]), ["", ""])[1]
            info[k] = {"id": k, "t": m["title"], "p": m["primary_tag"], "s": m["seconds"], "sc": m["scene_id"],
                       "st": m["scene_title"] or os.path.basename(m["path"]), "pf": md["pf"], "r": md.get("r"),
                       **({"cd": cd} if cd else {}),
                       **({"pk": md["pk"]} if md.get("pk") else {})}
        form, bouts, last, wl = {}, {}, {}, {}
        blog = self.bm_store()["log"].get(bid, [])
        for n, e in enumerate(blog):
            for x, sc in ((e["a"], e["w"]), (e["b"], 1 - e["w"])):
                bouts[x] = bouts.get(x, 0) + 1
                last[x] = n
                r = wl.setdefault(x, [0, 0])
                if sc == 1: r[0] += 1
                elif sc == 0: r[1] += 1
                f = form.setdefault(x, [])
                f.append("W" if sc == 1 else "L" if sc == 0 else "D")
                del f[:-5]
        reigns = self.bm_reigns(bid)
        lad = [k for k in lad if k in info]
        # to qualify (place by halving): never fought here, or not since as many bouts as there are members
        # (the champion never; #2 does (1.48.96): chosen, it goes straight to the title match, otherwise it would only
        # ever meet a climber on its sixth straight win and could sit at #2 for good)
        need = [k for k in lad[1:] if k not in last or len(blog) - 1 - last[k] >= len(lad)]
        cur = lad[0] if lad else None
        reign = reigns[-1] if reigns and reigns[-1]["id"] == cur and reigns[-1]["to"] is None else None
        b = self.bm_get(bid) or {}
        return {"bm": {"id": bid, "name": b.get("name", ""), "hue": b.get("hue", (int(bid) - 1) % 8 if bid.isdigit() else 0), "orb": b.get("orb")},
                "lad": lad, "need": need, "info": info, "form": {k: "".join(v) for k, v in form.items() if k in info},
                "bouts": {k: v for k, v in bouts.items() if k in info}, "n": len(blog),
                "wl": {k: v for k, v in wl.items() if k in info},
                "defenses": reign["defenses"] if reign else 0, "tv": self.thumb_ver(), "preview_kind": self.preview_kind,
                "version": {"running": VERSION, "files": disk_version()}}

    def bm_ranks(self):
        """Marker details' division badges: every division's saved ladder and who has fought there. Read only: the page
        leaves out the ones that no longer match the filter (bm_ladder would change the saved ladder)"""
        st = self.bm_store()
        return [{"id": b["id"], "name": b["name"], "filter": b["filter"], "auto": b.get("auto"),
                 "hue": b.get("hue", (int(b["id"]) - 1) % 8), "orb": b.get("orb"), "lad": st.get("ladder", {}).get(b["id"]) or [],
                 "fought": sorted({x for e in st["log"].get(b["id"], []) for x in (e["a"], e["b"])})} for b in self.bm_list()]

    def perf_divisions(self, pid):
        """Performer details: for each division with this performer's markers, the best place among them, read from
        the saved ladder (changes nothing). Counted as the Divisions tab and marker details count: the ladder as the
        Wall page last sent its members (since the server started; else as saved), deleted markers left out, members
        not on it yet below it by the overall rating. Returns [{id, name, hue, orb, n, at, m (that marker), on (it has
        fought there)}], fought ones first"""
        pid, st = str(pid), self.bm_store()
        alive = {m["id"]: m for m in self.markers if not m.get("deleted")}
        mine = {k for k, m in alive.items() if any(str(x.get("id")) == pid for x in self.eff_perfs(m))}
        if not mine:
            return []
        rated = lambda k: self.meta.get(k, {}).get("rating")
        out = []
        for b in self.bm_list():
            bid = b["id"]
            known = bid in self._bm_members
            mem = [x for x in (self._bm_members.get(bid) or []) if x in alive] if known else None
            lad = [x for x in st.get("ladder", {}).get(bid) or [] if x in alive and (mem is None or x in set(mem))]
            if known:
                have = set(lad)
                lad += sorted((x for x in mem if x not in have), key=lambda k: (rated(k) is None, -(rated(k) or 0), k))
            at = next((i for i, x in enumerate(lad) if x in mine), None)
            if at is None:
                continue
            fought = {x for e in st["log"].get(bid, []) for x in (e["a"], e["b"])}
            out.append({"id": bid, "name": b["name"], "hue": b.get("hue", (int(bid) - 1) % 8), "orb": b.get("orb"),
                        "n": len(lad), "at": at + 1, "m": lad[at], "on": lad[at] in fought})
        return sorted(out, key=lambda d: not d["on"])

    def bm_nominees(self):
        """Division ladders' champions (rated) and their top three unrated members: brought into the overall battles"""
        champs, unrated = set(), set()
        for b in self.bm_list():
            lad = self.bm_store().get("ladder", {}).get(b["id"]) or []
            if lad:
                champs.add(lad[0])
            unrated |= {k for k in lad[:3] if self.meta.get(k, {}).get("rating") is None}
        return champs, unrated

    def battle_data(self, mid, pf=None, mode=None, bm=None):
        """The marker to place and every rated marker it can be compared with (ratings are Marker Clusters' own).
        pf: a performer's battle instead: its markers (rated or not) go first, starting from one of them at random"""
        if pf:
            import random
            hid0 = self.hidden()
            mine = [m["id"] for m in self.markers if not m.get("deleted") and m["id"] not in hid0
                    and any(str(x.get("id")) == str(pf) for x in self.eff_perfs(m))]
            if not mine:
                return 404, {"error": "This performer has no markers here."}
            mid = random.choice(mine)
        ign = {str(x) for x in self.ignored}
        scn = self.scene_info()   # scene id → [studio, code]
        def ui(m):
            md = self.ui_marker_meta(m)
            tg = self.tags_now(m)
            sd, cd = scn.get(str(m["scene_id"]), ["", ""])
            stg = [str(x["id"]) for x in m.get("scene_tags") or [] if str(x["id"]) not in ign]
            return {"id": m["id"], "t": m["title"], "p": m["primary_tag"], "s": m["seconds"], "sc": m["scene_id"],
                    "tg": tg, **({"stg": stg} if stg else {}), **({"cd": cd} if cd else {}), **({"L": md["L"]} if md.get("L") else {}),
                    "st": m["scene_title"] or os.path.basename(m["path"]), "pf": md["pf"], "r": md.get("r"),
                    **({"mv": 1} if md.get("mv") else {}), **({"pk": md["pk"]} if md.get("pk") else {})}
        byid = {m["id"]: m for m in self.markers}
        if mid not in byid:
            return 404, {"error": "That marker is not in Marker Clusters."}
        if mode == "scenemates":   # Gem hunt: a challenger lost, so the other unrated markers of its scene come next
            hid, sc = self.hidden(), str(byid[mid]["scene_id"])
            mates = [m for m in self.markers if str(m["scene_id"]) == sc and m["id"] != mid and not m.get("deleted")
                     and m["id"] not in hid and m["id"] not in self.blank and self.meta.get(m["id"], {}).get("rating") is None]
            mates.sort(key=lambda m: m["seconds"])
            return 200, {"mates": [{**ui(m), "g": []} for m in mates]}
        if bm:
            fitted = self.bm_fit(bm)
            if mid not in fitted:
                return 404, {"error": "That marker is not in this bookmark (any more)."}
            ui0 = ui
            def ui(m):   # the bookmark's rating in place of the overall one; losses are the overall rating's, not shown
                d = ui0(m); d.pop("L", None)
                if m["id"] in fitted: d["r"] = fitted[m["id"]][0]
                return d
        else:
            fitted = self.battle_fit(save=False)
        # groups for preferring similar opponents: the Auto cluster ("a<label>", not Unclustered) and Custom clusters ("c<id>")
        groups = {}
        for c in (self.result or {}).get("clusters", []):
            if c.get("label", -1) != -1:
                for x in c.get("members", []):
                    groups.setdefault(x, []).append(f"a{c['label']}")
        for st in self.sets.get("sets", []):
            for x in st.get("pos", []):
                groups.setdefault(str(x), []).append(f"c{st['id']}")
        size = {}   # rated members per group: a group with few rated markers gets less of a bonus
        for k in fitted:
            for g in groups.get(k, []):
                size[g] = size.get(g, 0) + 1
        champs = set() if bm else self.bm_nominees()[0]   # division champions come up more often on top (Rating battle)
        pool = [{**ui(m), "sd": round(fitted[m["id"]][2], 3), "n": fitted[m["id"]][3], "g": groups.get(m["id"], []),
                 **({"nom": 1} if m["id"] in champs else {})}
                for m in self.markers if m["id"] != mid and m["id"] in fitted]
        blog = self.bm_store()["log"].get(str(bm), []) if bm else self.battle_log()["log"]
        met = {}   # how often each pair has met (all time), so a small group doesn't bring the same opponents back again and again
        for e in blog:
            k = ":".join(sorted([e["a"], e["b"]])); met[k] = met.get(k, 0) + 1
        now = time.time()
        recent = sorted({":".join(sorted([e["a"], e["b"]])) for e in blog if now - e.get("t", 0) < PAIR_REST})
        hid = self.hidden()
        sc = str(byid[mid]["scene_id"])
        same = (lambda m: any(str(x.get("id")) == str(pf) for x in self.eff_perfs(m))) if pf else (lambda m: str(m["scene_id"]) == sc)
        scene = [{**ui(m), "g": groups.get(m["id"], [])} for m in self.markers   # scene / performer battle: the group's other markers, rated or not
                 if m["id"] != mid and same(m) and not m.get("deleted") and m["id"] not in hid]
        unrated = []
        if mode == "challenge":   # challenger battle: up to GEM_N unrated markers at random (not hidden, deleted or blank)
            import random
            GEM_N = 7   # as many as the battles that rate a marker
            cands = [m for m in self.markers if m["id"] != mid and m["id"] not in fitted and not m.get("deleted")
                     and m["id"] not in hid and m["id"] not in self.blank]
            # markers from a scene that already has a rated marker come up half as often (weighted draw without
            # replacement: the GEM_N largest random()**(1/weight))
            rated_sc = {str(byid[x]["scene_id"]) for x in fitted if x in byid}
            # and each loss takes another 10% off (10 losses: it no longer comes up)
            wt = lambda m: (0.5 if str(m["scene_id"]) in rated_sc else 1.0) * max(0.0, 1 - 0.1 * self.loss_of(m["id"]))
            cands = [(m, wt(m)) for m in cands]
            picked = [m for m, w in sorted(((m, w) for m, w in cands if w > 0),
                                           key=lambda x: random.random() ** (1 / x[1]), reverse=True)[:GEM_N]]
            # up to 3 of them are unrated markers in the top three of a division's ladder (nominated)
            nset = self.bm_nominees()[1]
            nom = [m for m, w in cands if w > 0 and m["id"] in nset]
            random.shuffle(nom)
            nom = nom[:3]
            if nom:
                ids0 = {m["id"] for m in nom}
                picked = (nom + [m for m in picked if m["id"] not in ids0])[:GEM_N]
                random.shuffle(picked)
            unrated = [{**ui(m), "g": groups.get(m["id"], [])} for m in picked]
        names = {k: v["name"] for k, v in tag_index(self.markers).items() if k not in ign}
        return 200, {"anchor": {**ui(byid[mid]), "g": groups.get(mid, [])}, "pool": pool,
                     "tagnames": names, "ignored": sorted(ign), "allow_write": self.allow_write, "scene": scene, "unrated": unrated, "group_size": size, "met": met, "preview_kind": self.preview_kind, "tv": self.thumb_ver(),
                     "recent": recent, "pair_rest_h": PAIR_REST / 3600,
                     **({"bm": {"id": str(bm), "name": (self.bm_get(bm) or {}).get("name", "")}} if bm else {}),
                     "version": {"running": VERSION, "files": disk_version()}}

    def ui_marker_meta(self, m):
        """The fields the page shows for rating and performers"""
        md = self.meta.get(m["id"], {})
        ps = self.eff_perfs(m)
        out = {"pf": [x["name"] for x in ps], "pi": [x["id"] for x in ps]}
        if md.get("rating") is not None:
            out["r"] = md["rating"]
        n = self.loss_of(m["id"])
        if n:
            out["L"] = n   # losses that count (see losses)
        mp = getattr(self, "mcprev", None)
        if mp and mp.has(m["id"]):
            out["mv"] = 1   # Marker Clusters' own thumbnail video exists (the list adds ?mc=1 so an older cached one is not used)
        if getattr(self, "pver", {}).get(m["id"]):
            out["pk"] = self.pver[m["id"]]   # changed in Stash this many times: part of the preview addresses
        if md.get("performers") is not None:
            out["po"] = [[x["id"], x["name"]] for x in m.get("performers") or []]   # scene's own, for "use scene performers"
        return out

    def scene_code(self, scene_id):
        """Studio code and title of a scene (cached)"""
        c = self.__dict__.setdefault("_codes", {})
        if scene_id not in c:
            try:
                q = "query($id: ID!) { findScene(id: $id) { code title } }"
                sc = Stash(self.args.stash_url, self.args.api_key).gql(q, {"id": scene_id})["findScene"] or {}
            except Exception:
                sc = {}
            c[scene_id] = (sc.get("code") or "", sc.get("title") or "")
        return c[scene_id]

    def download_name(self, m, suffix=""):
        """<studio code> <hh-mm-ss> m<marker id>.mp4 (scene title or file name when there is no code)"""
        code, title = self.scene_code(m.get("scene_id"))
        head = code or title or m.get("scene_title") or os.path.splitext(os.path.basename(m.get("path") or ""))[0]
        sec = int(m.get("seconds") or 0)
        base = f"{head} {sec // 3600:02d}-{sec % 3600 // 60:02d}-{sec % 60:02d} m{m['id']}{suffix}"
        return "".join(c for c in base if c not in '\\/:*?"<>|').strip()[:150] + ".mp4"

    def find_ffmpeg(self):
        """ffmpeg for cutting clips: FFMPEG in settings, then PATH, then the copy Stash downloaded"""
        import shutil
        cands = [os.environ.get("FFMPEG") or "", shutil.which("ffmpeg") or ""]
        try:   # newer Stash reports its ffmpeg path
            cands.append(Stash(self.args.stash_url, self.args.api_key)
                         .gql("query { configuration { general { ffmpegPath } } }")["configuration"]["general"].get("ffmpegPath") or "")
        except Exception:
            pass
        home = Path.home()
        exe = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
        cands += [str(home / ".stash" / exe), str(home / ".stash" / "ffmpeg" / exe),
                  str(Path(os.environ.get("APPDATA", "")) / "stash" / exe) if os.name == "nt" else ""]
        return next((c for c in cands if c and os.path.isfile(c)), None)

    @staticmethod
    def watermark_font():
        """A font file for the watermark, preferring ones with Japanese glyphs (scene titles can be Japanese)"""
        if os.name == "nt":
            fd = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            cands = [fd / n for n in ("meiryo.ttc", "YuGothM.ttc", "msgothic.ttc", "arial.ttf", "segoeui.ttf")]
        elif sys.platform == "darwin":
            cands = [Path(p) for p in ("/System/Library/Fonts/ヒラギノ角ゴシック W4.ttc", "/System/Library/Fonts/Hiragino Sans GB.ttc",
                                       "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
                                       "/System/Library/Fonts/Helvetica.ttc")]
        else:
            cands = [Path(p) for p in ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",   # Debian, Ubuntu
                                       "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc")]   # Arch
            try:   # elsewhere: ask the system for one with Japanese glyphs
                import subprocess
                f = subprocess.run(["fc-match", "-f", "%{file}", "sans:lang=ja"], capture_output=True, text=True, timeout=10).stdout.strip()
                cands += [Path(f)] if f else []
            except (OSError, subprocess.SubprocessError):
                pass
            cands.append(Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
        return next((str(c) for c in cands if c.is_file()), None)

    def watermark_vf(self, m, txt, start, before=""):
        """ffmpeg -vf burning "<studio code>  <running time>" in at the bottom right. txt: a file for the text;
        start: the marker time, so the clock shows the time in the original video. Returns (vf, error)"""
        font = self.watermark_font()
        if not font:
            return None, "No font found for the watermark."
        code, title = self.scene_code(m.get("scene_id"))
        head = "".join(c for c in (code or title or m.get("scene_title") or "") if c not in "%\\")[:60]
        # %{pts:gmtime:<start>:...} prints the time in the original video, counting up as the clip plays
        txt.write_text(f"{head}  %{{pts:gmtime:{start:.3f}:%H\\:%M\\:%S}}", encoding="utf-8")
        esc = lambda pth: "'" + str(pth).replace("\\", "/").replace(":", "\\:").replace("'", "\\'") + "'"
        return (before + f"drawtext=fontfile={esc(font)}:textfile={esc(txt)}:expansion=normal:fontsize=max(12\\,h*0.035):"
                "fontcolor=white@0.75:shadowcolor=black@0.55:shadowx=2:shadowy=2:x=w-tw-h*0.03:y=h-th-h*0.03"), None

    def watermark_preview(self, m, src):
        """Stash's small preview video with the same watermark as the original-quality one (its size kept; quick,
        the preview is small). Kept in clips/ like the other cuts. Returns (path, error)"""
        out = self.cache.root / "clips" / f"{m['id']}.pwm.mp4"
        if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
            return out, None
        ff = self.find_ffmpeg()
        if not ff:
            return None, "ffmpeg not found. Install ffmpeg, or set FFMPEG in settings to the ffmpeg Stash uses."
        out.parent.mkdir(exist_ok=True)
        vf, err = self.watermark_vf(m, out.with_suffix(".txt"), float(m.get("seconds") or 0))   # Stash's previews start at the marker
        if err:
            return None, err
        tmp = out.with_suffix(".part.mp4")
        import subprocess
        cmd = [ff, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0?",
               "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(tmp)]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except Exception as e:
            return None, f"ffmpeg could not make the watermarked preview: {e}"
        if p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
            os.replace(tmp, out)
            self.trim_previews()
            return out, None
        try:
            tmp.unlink()
        except OSError:
            pass
        err = ((p.stderr or "").strip().splitlines()[-1:] or [f"exit {p.returncode}"])[0]
        return None, f"ffmpeg could not make the watermarked preview: {err[:200]}"

    def cut_clip(self, m, wm=False):
        """Cut the marker's stretch from the original video.
        wm=False: no re-encoding (seconds; the start may move back a little to the previous keyframe).
        wm=True : re-encode at up to 1080p with "<studio code>  <running time>" burned in at the bottom right
                  (slower; starts exactly at the marker). Returns (path, error)"""
        out = self.cache.root / "clips" / (f"{m['id']}.wm.mp4" if wm else f"{m['id']}.mp4")
        if out.exists():
            return out, None
        ff = self.find_ffmpeg()
        if not ff:
            return None, "ffmpeg not found. Install ffmpeg, or set FFMPEG in settings to the ffmpeg Stash uses."
        start = float(m.get("seconds") or 0)
        end = m.get("end_seconds")
        dur = float(end) - start if end and float(end) > start else 20.0   # like Stash's marker previews
        src = m.get("path") or ""
        if not (src and os.path.isfile(src)):   # Stash on another computer: read the original over Stash's stream
            src = f"{self.args.stash_url.rstrip('/')}/scene/{m['scene_id']}/stream"
            if self.args.api_key:
                src += f"?apikey={self.args.api_key}"
        out.parent.mkdir(exist_ok=True)
        tmp = out.with_suffix(".part.mp4")
        import subprocess
        base = [ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.3f}", "-i", src, "-t", f"{dur:.3f}",
                "-map", "0:v:0", "-map", "0:a:0?", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart"]
        tries = [["-c", "copy"], ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]]   # retry with AAC audio if mp4 refuses it
        if wm:
            vf, err = self.watermark_vf(m, out.with_suffix(".txt"), start,
                                        "scale='if(gt(iw,ih),-2,min(1080,iw))':'if(gt(iw,ih),min(1080,ih),-2)',")   # shorter side at most 1080
            if err:
                return None, err
            tries = [["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                      "-c:a", "aac", "-b:a", "192k"]]
        err = ""
        for codec in tries:
            try:
                p = subprocess.run(base + codec + [str(tmp)], capture_output=True, text=True, timeout=900)
            except Exception as e:
                err = str(e); continue
            if p.returncode == 0 and tmp.exists() and tmp.stat().st_size > 1000:
                os.replace(tmp, out)
                self.trim_previews()
                return out, None
            err = (p.stderr or "").strip().splitlines()[-1:] or [f"exit {p.returncode}"]
            err = err[0]
        try:
            tmp.unlink()
        except OSError:
            pass
        return None, f"ffmpeg could not {'make the watermarked clip' if wm else 'cut the clip'}: {err[:200]}"

    def check_changed(self):
        """Markers moved or made longer/shorter in Stash: drop their kept Stash previews and clips (fetched again when
        next shown), and count the change so the page asks for the new file instead of a copy the browser kept"""
        path = self.cache.root / "preview_keys.json"
        keys = read_json(path, {})
        changed, dirty = [], False
        for m in self.markers:
            if m.get("deleted"):
                continue
            k, old = image_key(m), keys.get(m["id"])
            if old is None:
                keys[m["id"]] = [k, 0]; dirty = True
            elif old[0] != k:
                keys[m["id"]] = [k, old[1] + 1]; dirty = True
                changed.append(m["id"])
        for mid in changed:
            for f in (self.cache.root / "previews" / f"{mid}.webp", self.cache.root / "previews" / f"{mid}.mp4",
                      self.cache.root / "clips" / f"{mid}.mp4", self.cache.root / "clips" / f"{mid}.wm.mp4"):
                try:
                    f.unlink()
                except OSError:
                    pass
        if dirty:
            write_json(path, keys)
        if changed:
            log(f"{len(changed)} marker(s) changed in Stash: their kept previews will be fetched again")
        self.pver = {mid: v[1] for mid, v in keys.items() if v[1]}

    def trim_previews(self, limit=1 << 30):
        """Keep the preview cache under about 1 GB, removing the least recently written files first"""
        d, c = self.cache.root / "previews", self.cache.root / "clips"
        files = sorted([*d.glob("*.webp"), *d.glob("*.mp4"), *c.glob("*.mp4")], key=lambda f: f.stat().st_mtime)
        total = sum(f.stat().st_size for f in files)
        while files and total > limit:
            f = files.pop(0)
            total -= f.stat().st_size
            try:
                f.unlink()
            except OSError:
                pass

    def stash_tags(self):
        """All tags in Stash (not only those on markers), for adding to a marker. Cached for 5 minutes"""
        now = time.time()
        if not getattr(self, "_stash_tags", None) or now - self._stash_tags[0] > 300:
            st = Stash(self.args.stash_url, self.args.api_key)
            self._stash_tags = (now, [{"id": str(t["id"]), "name": t["name"], "aliases": t.get("aliases") or []}
                                      for t in st.all_tags()])
        return self._stash_tags[1]

    def edit_marker_tag(self, marker_ids, tag_id, remove=False, log_label=None):
        """Add (or remove) one tag on many markers in Stash, then update the local copy.
        Each marker's tags are read fresh from Stash first (one read per scene); the primary tag is never touched.
        Returns ({changed, unchanged, skipped, failed, edit}, error). Changes are logged so they can be undone"""
        tag_id = str(tag_id)
        ids = [str(i) for i in dict.fromkeys(marker_ids)]
        res = {"changed": [], "unchanged": [], "skipped": [], "failed": []}
        lock = FileLock(self.cache.root / "fetch.lock")
        if not lock.acquire():
            return None, "A fetch is running. Edit tags after it finishes."
        try:
            byid = {x["id"]: x for x in self.markers}
            st = Stash(self.args.stash_url, self.args.api_key)
            scenes = {}
            for i in ids:
                m = byid.get(i)
                if m is None or m.get("deleted") or not m.get("scene_id"):
                    res["skipped"].append(i)
                else:
                    scenes.setdefault(m["scene_id"], []).append(m)
            for sid, ms in scenes.items():
                try:
                    q = "query($id: ID!) { findScene(id: $id) { scene_markers { id primary_tag { id name } tags { id name } } } }"
                    cur = {str(x["id"]): x for x in ((st.gql(q, {"id": sid})["findScene"] or {}).get("scene_markers") or [])}
                except Exception as e:
                    res["failed"] += [(m["id"], str(e)[:200]) for m in ms]
                    continue
                for m in ms:
                    c = cur.get(m["id"])
                    if c is None:
                        res["skipped"].append(m["id"]); continue
                    tids = [str(t["id"]) for t in c.get("tags") or []]
                    prim = str((c.get("primary_tag") or {}).get("id", ""))
                    if remove:
                        new = [t for t in tids if t != tag_id]
                    else:
                        new = tids if (tag_id in tids or tag_id == prim) else tids + [tag_id]
                    if new != tids:
                        try:
                            c = st.set_marker_tags(m["id"], new)
                        except Exception as e:
                            res["failed"].append((m["id"], str(e)[:200])); continue
                        res["changed"].append(m["id"])
                    else:
                        res["unchanged"].append(m["id"])
                    m.update({k: v for k, v in slim_marker({**c, "scene": {}}).items() if k in ("tags", "primary_tag")})
            if res["changed"]:
                write_json(self.cache.markers_path, self.markers)
                self.loaded_mtimes = self._mtimes()   # our own write: no full reload needed
                self._feat_key = None                 # tags changed: rebuild features on the next Re-cluster
                known = {t["id"]: t["name"] for t in (getattr(self, "_stash_tags", None) or (0, []))[1]}
                known.update({k: v["name"] for k, v in tag_index(self.markers).items()})
                name = known.get(tag_id, tag_id)
                res["edit"] = self.log_tag_edit({"op": "remove" if remove else "add", "tag": tag_id, "tag_name": name,
                                                 "markers": res["changed"], "label": log_label or ""})
            return res, None
        finally:
            lock.release()

    def edit_scene_tag(self, scene_ids, tag_id, remove=False, log_label=None):
        """Add (or remove) one tag on many scenes in Stash (bulkSceneUpdate), then update the local copies
        (scene list, and the scene tags kept with the markers). Only scenes whose tags really change are
        sent and logged, so an undo touches exactly those. Returns ({changed, unchanged, skipped, failed, edit}, error)"""
        import sprites as sp
        tag_id = str(tag_id)
        ids = [str(i) for i in dict.fromkeys(scene_ids)]
        res = {"changed": [], "unchanged": [], "skipped": [], "failed": []}
        lock = FileLock(self.cache.root / "fetch.lock")
        if not lock.acquire():
            return None, "A fetch is running. Edit tags after it finishes."
        try:
            st = Stash(self.args.stash_url, self.args.api_key)
            cur = {}
            for i in range(0, len(ids), 200):
                q = "query($ids: [ID!]) { findScenes(ids: $ids, filter: {per_page: -1}) { scenes { id tags { id name } } } }"
                for sc in st.gql(q, {"ids": ids[i:i + 200]})["findScenes"]["scenes"]:
                    cur[str(sc["id"])] = sc
            todo = []
            for i in ids:
                sc = cur.get(i)
                if sc is None:
                    res["skipped"].append(i)
                    continue
                has = tag_id in {str(t["id"]) for t in sc.get("tags") or []}
                (todo if has == remove else res["unchanged"]).append(i)
            mode = "REMOVE" if remove else "ADD"
            m = ("mutation($ids: [ID!], $t: [ID!]) { bulkSceneUpdate(input: {ids: $ids, tag_ids: {ids: $t, mode: %s}}) "
                 "{ id tags { id name } } }" % mode)
            new_tags = {}
            for i in range(0, len(todo), 100):
                part = todo[i:i + 100]
                try:
                    for sc in st.gql(m, {"ids": part, "t": [tag_id]})["bulkSceneUpdate"] or []:
                        new_tags[str(sc["id"])] = [{"id": str(t["id"]), "name": t["name"]} for t in sc.get("tags") or []]
                    res["changed"] += part
                except Exception as e:
                    res["failed"] += [(x, str(e)[:200]) for x in part]
            if res["changed"]:
                changed = set(res["changed"])
                # the marker copies keep their scene's tags (used for clustering)
                for mk in self.markers:
                    sid = str(mk.get("scene_id"))
                    if sid in changed and sid in new_tags:
                        mk["scene_tags"] = new_tags[sid]
                write_json(self.cache.markers_path, self.markers)
                self.loaded_mtimes = self._mtimes()
                self._feat_key = None
                lp = sp.root(self.cache.root) / "scenes.json"
                data = read_json(lp, {})
                for sc in data.get("scenes", []):
                    if sc["id"] in changed and sc["id"] in new_tags:
                        sc["tags"] = [t["name"] for t in new_tags[sc["id"]]]
                        sc["tids"] = [t["id"] for t in new_tags[sc["id"]]]
                if data:
                    write_json(lp, data)
                name = next((t["name"] for ts in new_tags.values() for t in ts if t["id"] == tag_id), None) \
                    or self.tag_name(tag_id)
                res["edit"] = self.log_tag_edit({"op": "remove" if remove else "add", "kind": "scene", "tag": tag_id,
                                                 "tag_name": name, "markers": [], "scenes": res["changed"],
                                                 "label": log_label or ""})
            return res, None
        finally:
            lock.release()

    def tag_name(self, tag_id):
        known = {t["id"]: t["name"] for t in (getattr(self, "_stash_tags", None) or (0, []))[1]}
        known.update({k: v["name"] for k, v in tag_index(self.markers).items()})
        return known.get(str(tag_id), str(tag_id))

    # ── Missing tags (pairing.html) ──
    def _pairing_data(self, target):
        import sprites as sp
        emb = set(self.emb_ids)
        ms = [{"id": m["id"], "scene_id": str(m["scene_id"]), "tags": [str(t["id"]) for t in m.get("tags") or []],
               "scene_tags": [str(t["id"]) for t in m.get("scene_tags") or []]}
              for m in self.markers if m["id"] in emb and not m.get("deleted") and m["id"] not in self.hidden()]   # Hidden ones count nowhere
        names = {k: v["name"] for k, v in tag_index(self.markers).items()}
        scenes = []
        if target == "scenes":
            scenes = read_json(sp.root(self.cache.root) / "scenes.json", {}).get("scenes", [])
            for s in scenes:
                for i, n in zip(s.get("tids") or [], s.get("tags") or []):
                    names.setdefault(i, n)
        return ms, scenes, names

    def pairing_tags(self, target):
        """The tags to choose from, with how often they are used"""
        ms, scenes, names = self._pairing_data(target)
        cnt = {}
        if target == "scenes":
            for s in scenes:
                for t in s.get("tids") or []:
                    cnt[t] = cnt.get(t, 0) + 1
            other = {}
            for m in ms:
                for t in m["tags"]:
                    other[t] = other.get(t, 0) + 1
        else:
            for m in ms:
                for t in m["tags"]:
                    cnt[t] = cnt.get(t, 0) + 1
            other = {}
            for m in ms:
                for t in m["scene_tags"]:
                    other[t] = other.get(t, 0) + 1
        ids = set(cnt) | set(other)
        ign = {str(x) for x in self.ignored}
        out = [{"id": i, "name": names.get(i, i), "count": cnt.get(i, 0), "other": other.get(i, 0),
                **({"ignored": True} if i in ign else {})} for i in ids]
        out.sort(key=lambda t: (t.get("ignored", False), -t["count"], -t["other"], t["name"].lower()))
        need_refresh = target == "scenes" and bool(scenes) and "tids" not in scenes[0]
        return {"tags": out, "scenes_listed": len(scenes), "old_list": need_refresh}

    def pairing_text_scores(self, q):
        """Text closeness of every scene (with text vectors) to the words typed, like Sprite search: ({scene id: score}, model)"""
        q = (q or "").strip()
        if not q:
            return None, None
        model = self.best_text_model()
        if not model:
            raise RuntimeError("No text vectors yet. Build them on the Text similarity page.")
        tidx = self.text_idx(model)
        V, H = tidx.field("both")
        qv = tidx.encoder().encode([q], query=True)[0]
        ts = V @ qv
        return {sid: float(ts[i]) for sid, i in tidx.pos.items() if H[i]}, model

    def pairing_filter(self, target, f, scenes):
        """The Markers tab's filters (text, performer group, show, Custom cluster) as a set of ids, or None"""
        import unicodedata
        f = f or {}
        norm = lambda x: unicodedata.normalize("NFKC", x or "").lower()
        toks = norm(f.get("q")).split()
        inc = [t for t in toks if not t.startswith("-")]
        exc = [t[1:] for t in toks if t.startswith("-") and len(t) > 1]
        ps = self.perf_set_members(f.get("ps")) if f.get("ps") else None
        show = f.get("show") or "all"
        cs = next((x for x in self.sets["sets"] if str(x["id"]) == str(f.get("set") or "")), None)
        pos = {str(i) for i in cs.get("pos", [])} if cs else None
        if not (inc or exc or ps is not None or show != "all" or pos is not None):
            return None
        names = {k: v["name"] for k, v in tag_index(self.markers).items()}
        ok = lambda hay: all(t in hay for t in inc) and not any(t in hay for t in exc)
        out = set()
        if target == "scenes":
            in_set = {str(m["scene_id"]) for m in self.markers if m["id"] in pos} if pos is not None else None
            mtags = {}
            for m in self.markers:
                mtags.setdefault(str(m["scene_id"]), set()).update(t["name"] for t in m.get("tags") or [])
            for sc in scenes:
                if in_set is not None and sc["id"] not in in_set:
                    continue
                if ps is not None and not set(sc.get("pids") or []) & ps:
                    continue
                if show == "rated" and sc.get("rating") is None or show == "unrated" and sc.get("rating") is not None:
                    continue
                if inc or exc:
                    hay = norm(" ".join([sc.get("title") or "", sc.get("code") or "", sc.get("studio") or "", sc.get("file") or "",
                                         *(sc.get("performers") or []), *(sc.get("tags") or []), *mtags.get(sc["id"], ())]))
                    if not ok(hay):
                        continue
                out.add(sc["id"])
            return out
        for m in self.markers:
            if pos is not None and m["id"] not in pos:
                continue
            perfs = self.eff_perfs(m)
            if ps is not None and not {str(p["id"]) for p in perfs} & ps:
                continue
            md = self.meta.get(m["id"], {})
            r = md.get("rating")
            if show == "rated" and r is None or show == "unrated" and r is not None or show == "po" and md.get("performers") is None:
                continue
            if inc or exc:
                hay = norm(" ".join([m.get("title") or "", m.get("scene_title") or "", os.path.basename(m.get("path") or ""),
                                     m.get("primary_tag") or "", *[t["name"] for t in m.get("tags") or []],
                                     *[t["name"] for t in m.get("scene_tags") or []], *[p["name"] for p in perfs]]))
                if not ok(hay):
                    continue
            out.add(m["id"])
        return out

    def pairing_recommend(self, target, tags, W, filt=None, text_q="", alpha=1.0, show_dismissed=False):
        import pairing as pr
        ms, scenes, names = self._pairing_data(target)
        tscore, tmodel = self.pairing_text_scores(text_q)
        only = self.pairing_filter(target, filt, scenes)
        ign = {str(x) for x in self.ignored}
        if target == "scenes":
            recs = pr.recommend_scenes(scenes, ms, tags, names,
                                       {sc["id"]: sc.get("rating") for sc in scenes}, only, ign, W)
            byid = {s["id"]: s for s in scenes}
            mcount = {}
            for m in ms:
                mcount[m["scene_id"]] = mcount.get(m["scene_id"], 0) + 1
            items = [{**r, "title": byid[r["id"]].get("title") or byid[r["id"]].get("file") or f"Scene {r['id']}",
                      "sub": " · ".join(x for x in (byid[r["id"]].get("code"), byid[r["id"]].get("studio"),
                                                     byid[r["id"]].get("date")) if x),
                      "shot": byid[r["id"]].get("shot") or "", "mk": mcount.get(r["id"], 0)} for r in recs]
        else:
            hid = self.hidden()
            ms = [m for m in ms if m["id"] not in hid]
            recs = pr.recommend_markers(ms, tags, names,
                                        {k: v.get("rating") for k, v in self.meta.items()}, only, ign, W)
            byid = {m["id"]: m for m in self.markers}
            items = []
            for r in recs:
                m = byid[r["id"]]
                items.append({**r, "title": m.get("title") or m.get("primary_tag") or "",
                              "sub": f"{fmt_time(m['seconds'])} · {m.get('scene_title') or ''}", "scene": str(m["scene_id"])})
        no_text = 0
        if tscore is not None:
            # like Sprite search: (tag evidence) x (text closeness ^ strength). Nothing is dropped: a scene
            # without text vectors gets the middle text score, so it is ordered by its tags alone
            vals = sorted(tscore.values())
            mid = vals[len(vals) // 2] if vals else 0.0
            for it in items:
                sid = it["id"] if target == "scenes" else it["scene"]
                t = tscore.get(sid)
                if t is None:
                    no_text += 1
                it["text"] = round(t if t is not None else mid, 3)
                it["rank"] = (0.05 + it["score"]) * max(it["text"], 0.0) ** alpha
            num = lambda i: int(i) if str(i).isdigit() else 0
            items.sort(key=lambda r: (-r["rank"], -r["score"], -num(r["id"])))
        for it in items:
            it.pop("part", None)
            it.pop("rank", None)
        gone = pr.Dismissed(self.cache.root).get(target, tags)
        n_gone = sum(1 for it in items if it["id"] in gone)
        if show_dismissed:
            for it in items:
                if it["id"] in gone:
                    it["dismissed"] = True
        else:
            items = [it for it in items if it["id"] not in gone]
        with_reasons = sum(1 for it in items if it["score"] > 0)
        return {"items": items[:1500], "total": len(items), "with_reasons": with_reasons, "dismissed": n_gone, "text_model": tmodel, "no_text": no_text,
                "filtered": only is not None,
                "names": {t: names.get(t, t) for t in tags}, "tv": self.thumb_ver()}

    def tag_edits(self):
        return read_json(self.cache.root / "tag_edits.json", {"next_id": 1, "edits": []})

    def log_tag_edit(self, e):
        log_ = self.tag_edits()
        e = {"id": log_["next_id"], "time": time.strftime("%Y-%m-%d %H:%M"), **e}
        log_["next_id"] += 1
        log_["edits"] = (log_["edits"] + [e])[-200:]   # keep the last 200 operations
        write_json(self.cache.root / "tag_edits.json", log_)
        return e

    def undo_tag_edit(self, edit_id):
        """Undo a logged edit: remove an added tag from exactly the markers that got it (or re-add a removed one)"""
        log_ = self.tag_edits()
        e = next((x for x in log_["edits"] if x["id"] == int(edit_id)), None)
        if e is None:
            return None, "That edit is not in the log."
        if e.get("undone"):
            return None, "That edit was already undone."
        if e.get("kind") == "scene":
            res, err = self.edit_scene_tag(e["scenes"], e["tag"], remove=(e["op"] == "add"),
                                           log_label=f"Undo of #{e['id']}")
        else:
            res, err = self.edit_marker_tag(e["markers"], e["tag"], remove=(e["op"] == "add"),
                                            log_label=f"Undo of #{e['id']}")
        if err:
            return None, err
        log_ = self.tag_edits()   # re-read: the undo itself was just logged
        for x in log_["edits"]:
            if x["id"] == e["id"]:
                x["undone"] = time.strftime("%Y-%m-%d %H:%M")
        write_json(self.cache.root / "tag_edits.json", log_)
        return res, None

    def save_ui(self):
        write_json(self.cache.ui_path, {"ignored": sorted(self.ignored), "params": self.params,
                                        "explore": self.explore, "player": self.player,
                                        "model": [self.cache.model, self.cache.pretrained],
                                        "perf_weights": self.perf_weights, "allow_write": self.allow_write,
                                        "preview_kind": self.preview_kind, "mcprev_auto": self.mcprev_auto,
                                        "backup_dir": self.backup_dir})

    def stash_public(self):
        """Stash's address for links in the browser. Stash on this PC and no address set: the name the browser itself
        uses for this PC (the LAN IP found at the start doesn't answer over Tailscale away from home)"""
        a = self.args
        host = getattr(REQ, "host", None)
        if getattr(a, "stash_public_auto", False) and host:
            p = urlparse(a.stash_url)
            return f"{p.scheme}://{host}:{p.port or 9999}"
        return (a.stash_public_url or a.stash_url).rstrip("/")

    def state(self):
        emb = set(self.emb_ids)
        gh = self.gone_hide()
        tags = sorted(tag_index(self.markers).values(), key=lambda t: (-t["count"], -t["scount"]))
        public = self.stash_public()
        return {
            "markers": {m["id"]: {
                "t": m["title"], "s": m["seconds"], "sc": m["scene_id"], "st": m["scene_title"],
                "p": m["primary_tag"], "g": self.tags_now(m),
                "sg": [x["id"] for x in m.get("scene_tags") or []],
                **self.ui_marker_meta(m),
                "f": os.path.basename(m["path"]),
                **({"d": m.get("deleted_at") or 1} if m.get("deleted") else {}),
            } for m in self.markers if m["id"] in emb and m["id"] not in gh},
            "palias": self.perf_aliases(),   # performer name -> aliases from Stash, for the filter boxes
            "wtext": self.watch_text("m"),   # Feedback comments on markers, for the filter boxes
            "tags": tags,
            "ignored": sorted(self.ignored),
            "params": self.params,
            "defaults": DEFAULT_PARAMS,
            "result": self.result,
            "stash_url": public,
            "blank": sorted(self.blank),
            "tv": self.thumb_ver(),
            "explore": self.explore,
            "flips": len(self.flips[0]),
            "perf_sets": self.perf_sets_light(),
            "restartable": os.environ.get("MC_LOOP") == "1",
            "player": self.player,
            "allow_write": self.allow_write,
            "preview_kind": self.preview_kind,
            "version": {"running": VERSION, "files": disk_version()},
            "model": {"key": self.cache.key, "model": self.cache.model, "pretrained": self.cache.pretrained},
            "models": self.cache.models(),
            "presets": MODEL_PRESETS,
            # when giving an external player the Stash video URL, add apikey if auth is needed
            "stream_key": self.args.api_key or "",
            "fetch": self.fetch.status(),
            "sets": self.sets["sets"],
            "scn": self.scene_info(),   # scene id → [studio, code], for the filter boxes
            "hidden": sorted(self.hidden()),
        }


def make_handler(app: App):
    index_path = HERE / "index.html"
    import auth as au
    from http.cookies import SimpleCookie
    gate = au.Auth(app.cache.root)
    any_source = bool(getattr(app.args, "any_source", False))
    # In-memory only, bounded. A key contains effective examples and index/metadata revisions.
    recommend_cache = OrderedDict()
    recommend_cache_lock = threading.Lock()
    find_cache = OrderedDict()
    find_cache_lock = threading.Lock()
    def file_rev(path):
        try:
            s = path.stat(); return (s.st_mtime_ns, s.st_size)
        except FileNotFoundError: return (0, 0)

    if gate.enabled:
        log(f"Password on: {len(gate.data['devices'])} device(s) signed in (this PC never needs it)")

    class H(BaseHTTPRequestHandler):
        def send_response(self, code, message=None):
            super().send_response(code, message)
            self.send_header("X-Marker-Clusters", VERSION)   # tells the Stash plugin which program answered

        def log_message(self, fmt, *a):
            if "/thumbs/" not in (a[0] if a else ""):
                sys.stderr.write("[http] " + fmt % a + "\n")

        def send(self, code, body: bytes, ctype="application/json; charset=utf-8", cache=False):
            if ctype.startswith("text/html"):   # a new theme / icons file → browsers fetch it again
                for name, attr in (("theme.css", b'href="/theme.css"'), ("icons.js", b'src="/icons.js"'), ("watch.js", b'src="/watch.js"'), ("nav.js", b'src="/nav.js"'), ("psearch.js", b'src="/psearch.js"')):
                    if attr in body:
                        tf = HERE / name
                        body = body.replace(attr, attr[:-1] + b'?v=%d"' % (int(tf.stat().st_mtime) if tf.exists() else 0), 1)
            for dev_f in (PRIVACY_JS, DEV_JS):   # developer copy only: blur for screenshots, developer readouts
                if ctype.startswith("text/html") and dev_f.exists():
                    tag = b'<script src="/%s"></script>' % dev_f.name.encode()
                    body = body.replace(b"</body>", tag + b"</body>", 1) if b"</body>" in body else body + tag
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def send_ranged(self, f: Path, ctype, filename=None):
            """Serve a file with byte-range support (Safari needs it to play <video>)"""
            size = f.stat().st_size
            rng = self.headers.get("Range") or ""
            m = __import__("re").match(r"bytes=(\d*)-(\d*)$", rng.strip())
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    a = int(m.group(1)); b = int(m.group(2)) if m.group(2) else size - 1
                else:   # the last N bytes
                    a = max(0, size - int(m.group(2))); b = size - 1
                b = min(b, size - 1)
                if a > b or a >= size:
                    self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers(); return
                with open(f, "rb") as fh:
                    fh.seek(a); body = fh.read(b - a + 1)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            else:
                body = f.read_bytes()
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Accept-Ranges", "bytes")
            if filename:   # download instead of play (ASCII fallback + UTF-8 name)
                from urllib.parse import quote as _q
                ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in filename)
                self.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{_q(filename)}')
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(body)

        def json(self, code, obj, headers=None):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        # ── access control ──
        def cookie_token(self):
            try:
                c = SimpleCookie(self.headers.get("Cookie") or "")
                return c[au.COOKIE].value if au.COOKIE in c else None
            except Exception:
                return None

        def blocked(self, path):
            """True when the request was answered with a refusal or a sign-in redirect"""
            ip = self.client_address[0]
            try:
                own = self.connection.getsockname()[0]
            except Exception:
                own = None
            # this PC: 127.0.0.1, or any of its own addresses (e.g. Stash calling our Tailscale address)
            self.local = au.is_local(ip) or (own is not None and ip == own)
            REQ.host = au.pc_host(self.headers.get("Host"))   # for links to Stash (App.stash_public)
            if not any_source and not au.source_ok(ip):
                self.send(403, b"Marker Clusters accepts connections only from this PC, the local network and Tailscale.",
                          "text/plain; charset=utf-8")
                return True
            self.dev = gate.device(self.cookie_token(), ip) if gate.enabled else None
            if not gate.enabled or self.local or self.dev or path in ("/login", "/api/login", "/favicon.ico", "/theme.css"):
                return False
            if path.startswith("/api/") or self.command != "GET":
                self.json(401, {"error": "Sign in with the password first", "login": True}, {"X-MC-Login": "1"})
            elif path == "/" or path.endswith(".html") or "." not in path.rsplit("/", 1)[-1]:   # a page
                from urllib.parse import quote as _q
                self.send_response(302)
                self.send_header("Location", "/login?next=" + _q(self.path, safe=""))
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send(401, b"", "text/plain")
            return True

        def restore_backup(self):
            """Body: the backup zip itself, or JSON {"name": one in <program>/backups}"""
            import backup as bk
            import tempfile
            if app.fetch.running() or app.sprite_job.running():
                return self.json(409, {"error": "Wait until fetch / sprite vectorizing has finished."})
            n = int(self.headers.get("Content-Length") or 0)
            tmp = None
            try:
                if (self.headers.get("Content-Type") or "").startswith("application/json"):
                    name = os.path.basename(json.loads(self.rfile.read(n) or b"{}").get("name") or "")
                    src = app.bk_find(name)
                    if not src:
                        return self.json(404, {"error": "No such backup."})
                else:
                    fd, tmp = tempfile.mkstemp(suffix=".zip", dir=str(app.cache.root))
                    with os.fdopen(fd, "wb") as out:
                        left = n
                        while left > 0:
                            chunk = self.rfile.read(min(1 << 20, left))
                            if not chunk:
                                break
                            out.write(chunk)
                            left -= len(chunk)
                    src = Path(tmp)
                    bk.make(app.cache.root, HERE, VERSION, full=False, label="before-restore", out_dir=app.bk_dir())   # just in case
                res = bk.restore(src, app.cache.root, HERE)
            except (ValueError, __import__("zipfile").BadZipFile) as e:
                return self.json(400, {"error": str(e)})
            except Exception as e:
                return self.json(500, {"error": f"Restore failed: {e}"})
            finally:
                if tmp:
                    Path(tmp).unlink(missing_ok=True)
            log(f"Restored {res['restored']} files from a backup made {res['created']} (version {res['from_version']})")
            res["restartable"] = os.environ.get("MC_LOOP") == "1"
            return self.json(200, res)

        def device_cookie(self, token):
            return {"Set-Cookie": f"{au.COOKIE}={token}; Max-Age={au.COOKIE_AGE}; Path=/; HttpOnly; SameSite=Lax"}

        def auth_post(self, path, data):
            ip = self.client_address[0]
            if path == "/api/login":
                if not gate.enabled:
                    return self.json(200, {"ok": True})
                w = gate.wait_left(ip)
                if w:
                    return self.json(429, {"error": f"Too many wrong passwords. Try again in {w} s", "wait": w})
                if not gate.check_password(data.get("password")):
                    gate.failed(ip)
                    w = gate.wait_left(ip)
                    return self.json(403, {"error": "Wrong password" + (f". Wait {w} s before trying again" if w else "")})
                gate.succeeded(ip)
                tok = gate.add_device(data.get("name"), self.headers.get("User-Agent"), ip)
                log(f"Device signed in: {au.device_name(self.headers.get('User-Agent'))} from {ip}")
                return self.json(200, {"ok": True}, self.device_cookie(tok))
            if path == "/api/auth/password":
                pw = data.get("password") or ""
                if gate.enabled and not self.local and not gate.check_password(data.get("current")):
                    gate.failed(ip)
                    return self.json(403, {"error": "The current password is wrong"})
                if len(pw) < au.MIN_LEN:
                    return self.json(400, {"error": f"Use at least {au.MIN_LEN} characters"})
                gate.set_password(pw)
                hdr = None
                if not self.local:   # keep the device that set it signed in
                    tok = gate.add_device(data.get("name"), self.headers.get("User-Agent"), ip)
                    hdr = self.device_cookie(tok)
                    self.dev = gate.device(tok)
                log("Password set; all other devices must sign in again")
                return self.json(200, gate.status(self.dev, self.local), hdr)
            if path == "/api/auth/off":
                if gate.enabled and not self.local and not gate.check_password(data.get("current")):
                    gate.failed(ip)
                    return self.json(403, {"error": "The current password is wrong"})
                gate.clear_password()
                log("Password removed")
                return self.json(200, gate.status(None, self.local))
            if path == "/api/auth/revoke":
                gate.revoke(str(data.get("id") or ""))
                return self.json(200, gate.status(self.dev, self.local))
            if path == "/api/auth/rename":
                gate.rename(str(data.get("id") or ""), data.get("name"))
                return self.json(200, gate.status(self.dev, self.local))
            return self.json(404, {"error": "not found"})

        def body(self):
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            if self.blocked(path):
                return
            if path == "/login":
                if not gate.enabled or self.local or self.dev:
                    nxt = (parse_qs(urlparse(self.path).query).get("next") or ["/"])[0]
                    self.send_response(302)
                    self.send_header("Location", nxt if nxt.startswith("/") and not nxt.startswith("//") else "/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self.send(200, (HERE / "login.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/auth":
                return self.json(200, gate.status(self.dev, self.local))
            if path in ("/setup", "/setup.html"):   # Stash connection and plugin (also after the first run)
                return self.send(200, (HERE / "setup.html").read_bytes(), "text/html; charset=utf-8")
            if path.startswith("/api/setup/"):
                import firstrun
                code, obj = firstrun.api(app.args, None, path, {}, self.local)
                return self.json(code, obj)
            if path == "/api/version":
                return self.json(200, {"version": VERSION})
            if path == "/api/auto":
                return self.json(200, app.auto.status())
            if path == "/api/backup/status":   # a backup being saved on the PC
                return self.json(200, app.bk_job or {})
            if path == "/api/backup/list":
                d = app.bk_dir()
                fs = {}
                for dd in (d, HERE / "backups"):   # the chosen folder, plus older ones left in the program's folder
                    if dd.is_dir():
                        for f in dd.glob("marker-cluster-backup-*.zip"):
                            fs.setdefault(f.name, f)
                items = [{"name": f.name, "size": f.stat().st_size, "t": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                          "folder": str(f.parent)} for f in sorted(fs.values(), key=lambda f: f.stat().st_mtime, reverse=True)]
                return self.json(200, {"backups": items, "folder": str(d), "chosen": app.backup_dir, "default": str(HERE / "backups")})
            if path == "/api/backup/download":
                import backup as bk
                q = parse_qs(urlparse(self.path).query)
                name = (q.get("name") or [""])[0]
                if name:   # one that is already there
                    f = app.bk_find(name)
                    if not f:
                        return self.send(404, b"")
                else:
                    try:
                        f = bk.make(app.cache.root, HERE, VERSION, full=(q.get("full") or ["0"])[0] == "1")
                    except Exception as e:
                        return self.json(500, {"error": f"Could not make the backup: {e}"})
                return self.send_ranged(f, "application/zip", filename=f.name)
            if path == "/api/visage":
                return self.json(200, app.visage.status())
            if path == "/api/visage/job":
                st = app.visage.get((parse_qs(urlparse(self.path).query).get("id") or [""])[0])
                return self.json(200, {"job": st})
            if path in ("/", "/index.html"):
                return self.send(200, index_path.read_bytes(), "text/html; charset=utf-8")
            if path in ("/text", "/text.html") and (HERE / "text.html").exists():
                return self.send(200, (HERE / "text.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/unique":   # Wall sort "Unlike any other": how far each marker is from its closest ones elsewhere
                return self.json(200, app.uniqueness())
            if path == "/api/text/current":   # the text model Text search uses now, for its language label
                import text_embed as te
                mid = app.best_text_model()
                m = next((x for x in te.TEXT_MODELS if x["id"] == mid), None)
                return self.json(200, {"id": mid, "lang": (m or {}).get("lang"),
                                       "name": ((m or {}).get("label") or "").split(" (")[0].split(" —")[0] or mid})
            if path == "/api/text/state":
                import importlib.util
                import text_embed as te
                public = app.stash_public()
                return self.json(200, {
                    "models": te.TEXT_MODELS, "built": te.built_models(app.cache.root),
                    "preferred": te.preferred_model(app.cache.root),
                    "ruri_ready": importlib.util.find_spec("sentence_transformers") is not None,
                    "scenes": read_json(te.text_root(app.cache.root) / "scenes.json", []),
                    "job": app.text_job.status(), "stash_url": public, "stream_key": app.args.api_key or ""})
            if path in ("/performers", "/performers.html") and (HERE / "performers.html").exists():
                return self.send(200, (HERE / "performers.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/perf/sets":
                return self.json(200, {"sets": app.perf_sets_light()})
            if path == "/api/perf/sets/members":
                sid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                ms = app.perf_set_members(sid) if sid else None
                return self.json(200, {"members": sorted(ms) if ms else []})
            if path == "/api/perf/state":
                app._perf_used = time.time()
                public = app.stash_public()
                base = {"stash_url": public, "stream_key": app.args.api_key or "", "image_model": app.cache.model}
                try:
                    app.reload_if_changed()
                    idx = app.perf_idx()
                except Exception as e:
                    return self.json(200, {**base, "error": str(e), "performers": []})
                import performers as pf
                return self.json(200, {**base, "performers": app.perf_listing(idx), "views": idx.available(),
                                       "weights": {**pf.DEFAULT_WEIGHTS, **(app.perf_weights or {})},
                                       "default_weights": pf.DEFAULT_WEIGHTS, "text_model": idx.text_model, "built": idx.built,
                                       "look_parts": [x for x in ("markers", "sprites") if x in idx.views],
                                       "sets": pf.load_sets(app.cache.root)["sets"], "wtext": app.watch_text("p")})
            if path in ("/sprites", "/sprites.html") and (HERE / "sprites.html").exists():
                return self.send(200, (HERE / "sprites.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/sprites/state":
                import sprites as sp
                public = app.stash_public()
                data = read_json(sp.root(app.cache.root) / "scenes.json", {})
                index, speed = sp.status(app.cache.root, app.cache.model, app.cache.pretrained)
                st = {sid: ("missing" if v.get("missing") else "done") for sid, v in index.items()}
                frames = {sid: v.get("n") for sid, v in index.items() if v.get("n")}
                return self.json(200, {"scenes": data.get("scenes", []), "has_play": data.get("has_play", True),
                                       "fetched": data.get("fetched"), "status": st, "frames": frames, "speed": speed,
                                       "model": app.cache.model, "pretrained": app.cache.pretrained,
                                       "job": app.sprite_job.status(), "stash_url": public, "stream_key": app.args.api_key or ""})
            if (path in ("/review", "/review.html") or path.startswith("/api/review/")) and DEV_REVIEW.exists():
                import devreview   # developer copy only
                return devreview.get(self, app, path)
            if (path in ("/facets", "/facets.html") or path.startswith("/api/facets/")) and DEV_FACETS.exists():
                import devfacets   # developer copy only
                return devfacets.get(self, app, path)
            if path in ("/likes", "/likes.html"):   # the old name of Feedback
                path = "/feedback"
            if path == "/api/gone/state":   # is Gone on (for the page menu)
                import gone
                return self.json(200, gone.opts(app.cache.root))
            if path == "/api/gone":   # what was deleted in Stash (Gone page)
                import gone
                return self.json(200, gone.state(app))
            if path.startswith("/gone/img/"):   # a deleted scene's kept still (s_<id>.jpg) or a marker's thumbnail (m_<id>.jpg)
                import gone
                name = os.path.basename(path)
                if name.startswith("m_"):
                    f = app.cache.thumbs / (name[2:])
                else:
                    f = gone.root(app.cache.root) / "img" / name
                if f.suffix == ".jpg" and f.exists():
                    return self.send(200, f.read_bytes(), "image/jpeg", cache=True)
                return self.send(404, b"")
            for pg_ in ("feedback", "scenehunt", "gone"):   # Feedback (👍 / 👎 / comments), Scene Gem hunt, Gone
                if path in ("/" + pg_, f"/{pg_}.html") and (HERE / f"{pg_}.html").exists():
                    return self.send(200, (HERE / f"{pg_}.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/find", "/find.html") and (HERE / "find.html").exists():
                return self.send(200, (HERE / "find.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/help", "/help.html") and (HERE / "help.html").exists():
                import re as _re
                def _ver(mo):   # each picture's file time in its address, so a phone never shows a cached older screenshot
                    f = HERE / "help_img" / mo.group(1)
                    return f"/help_img/{mo.group(1)}?v={int(f.stat().st_mtime) if f.exists() else 0}\""
                page = _re.sub(r'/help_img/([A-Za-z0-9_.-]+\.jpg)"', _ver, (HERE / "help.html").read_text(encoding="utf-8"))
                return self.send(200, page.encode("utf-8"), "text/html; charset=utf-8")
            if path == "/psearch.js" and (HERE / "psearch.js").exists():   # the 🔍 next to performer names (search links)
                return self.send(200, (HERE / "psearch.js").read_bytes(), "text/javascript; charset=utf-8")
            if path == "/api/plinks":   # web search links (Settings → Web search)
                return self.json(200, {"links": read_json(app.cache.root / "plinks.json", []), "encodings": PLINK_ENC})
            if path == "/api/plinks/go":   # one link with a name put in, encoded as that site wants; then off to the site
                qs = parse_qs(urlparse(self.path).query)
                links = read_json(app.cache.root / "plinks.json", [])
                try:
                    link = links[int(qs.get("i", ["-1"])[0])]
                except (ValueError, IndexError):
                    return self.json(404, {"error": "No such search link"})
                url = plink_fill(link["url"], qs.get("name", [""])[0], link.get("enc") or "utf-8")
                self.send_response(302); self.send_header("Location", url); self.send_header("Content-Length", "0")
                self.send_header("Referrer-Policy", "no-referrer"); self.end_headers()
                return
            if path == "/nav.js" and (HERE / "nav.js").exists():   # the page menu every page shares
                return self.send(200, (HERE / "nav.js").read_bytes(), "text/javascript; charset=utf-8")
            if path == "/watch.js" and (HERE / "watch.js").exists():   # the 👍 / 👎 (Liked / Disliked) buttons every page shares
                return self.send(200, (HERE / "watch.js").read_bytes(), "text/javascript; charset=utf-8")
            if path == "/icons.js" and (HERE / "icons.js").exists():   # the bundled line icons
                return self.send(200, (HERE / "icons.js").read_bytes(), "text/javascript; charset=utf-8")
            if path == "/theme.css" and (HERE / "theme.css").exists():   # the colors every page shares
                return self.send(200, (HERE / "theme.css").read_bytes(), "text/css; charset=utf-8")
            if path == "/privacy.js" and PRIVACY_JS.exists():
                return self.send(200, PRIVACY_JS.read_bytes(), "text/javascript; charset=utf-8")
            if path == "/devtools.js" and DEV_JS.exists():
                return self.send(200, DEV_JS.read_bytes(), "text/javascript; charset=utf-8")
            if path.startswith("/help_img/"):
                f = HERE / "help_img" / os.path.basename(path)
                if f.suffix == ".jpg" and f.exists():
                    return self.send(200, f.read_bytes(), "image/jpeg", cache=True)
                return self.send(404, b"")
            if path == "/api/state":
                app.reload_if_changed()
                return self.json(200, app.state())
            if path == "/api/update/check":
                import updater
                try:
                    info = updater.check(disk_version(), force=parse_qs(urlparse(self.path).query).get("force", [""])[0] == "1",
                                         cache_root=app.cache.root)
                    updater.set_opts(app.cache.root, checked=time.time(), latest=info["latest"])
                    o = updater.opts(app.cache.root)
                    return self.json(200, dict(info, auto=o["auto"], dev_repo=o["dev_repo"], has_token=o["has_token"]))
                except Exception as e:
                    return self.json(502, {"error": str(e) if isinstance(e, RuntimeError) else f"Could not reach GitHub: {e}"})
            if path == "/api/update/flag":
                import updater
                return self.json(200, updater.flag(app.cache.root, disk_version()))
            if path == "/api/update/state":
                import updater
                return self.json(200, dict(updater.state, restartable=os.environ.get("MC_LOOP") == "1"))
            if path == "/api/fetch/status":
                return self.json(200, app.fetch.status())
            if path.startswith("/preview/") or path.startswith("/tpreview/"):   # the marker's preview from Stash (webp animation or mp4 video), kept on disk;
                # /tpreview/ (thumbnails in the Markers list): Marker Clusters' own tiny video when made
                name = os.path.basename(path)
                mid, ext = (name.rsplit(".", 1) + [""])[:2]
                if ext not in ("webp", "mp4"):
                    return self.send(404, b"")
                f = app.cache.root / "previews" / f"{mid}.{ext}"
                mp = getattr(app, "mcprev", None)
                if ext == "mp4" and mp and mp.has(mid) and path.startswith("/tpreview/"):
                    return self.send_ranged(mp.path(mid), "video/mp4")   # Marker Clusters' own tiny thumbnail video
                if not f.exists():
                    m = next((x for x in app.markers if x["id"] == mid), None)
                    if m is None or m.get("deleted") or not m.get("preview"):
                        return self.send(404, b"")
                    url = m["preview"]
                    if ext == "mp4":   # Stash serves the video preview next to the webp: .../scene_marker/<id>/stream
                        url = url.rsplit("/", 1)[0] + "/stream"
                    try:
                        data = Stash(app.args.stash_url, app.args.api_key).get_bytes(url)
                    except Exception:
                        data = None
                    ok = data and (data[:4] == b"RIFF" if ext == "webp" else data[4:8] == b"ftyp")
                    if not ok:   # missing preview (not generated in Stash)
                        return self.send(404, b"")
                    f.parent.mkdir(exist_ok=True)
                    tmp = f.with_suffix(".tmp" + ext)
                    tmp.write_bytes(data)
                    os.replace(tmp, f)
                    app.trim_previews()
                if ext == "mp4":
                    fname = None
                    qy = urlparse(self.path).query or ""
                    if "dl=1" in qy:
                        m = next((x for x in app.markers if x["id"] == mid), None)
                        fname = app.download_name(m, " preview") if m else f"m{mid} preview.mp4"
                        if "wm=1" in qy and m:   # the small preview with the watermark
                            with app.__dict__.setdefault("_clip_lock", threading.Lock()):
                                g, err = app.watermark_preview(m, f)
                            if err:
                                log(f"Preview m{mid}: {err}")
                                return self.send(500, err.encode(), "text/plain; charset=utf-8")
                            return self.send_ranged(g, "video/mp4", app.download_name(m, " preview wm"))
                    return self.send_ranged(f, "video/mp4", fname)
                return self.send(200, f.read_bytes(), "image/webp", cache=True)
            if path in ("/division", "/division.html") and (HERE / "division.html").exists():
                return self.send(200, (HERE / "division.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/battle", "/battle.html") and (HERE / "battle.html").exists():
                return self.send(200, (HERE / "battle.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/pairing", "/pairing.html") and (HERE / "pairing.html").exists():
                return self.send(200, (HERE / "pairing.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/pairing/tags":
                tgt = (parse_qs(urlparse(self.path).query).get("target") or ["markers"])[0]
                return self.json(200, {**app.pairing_tags("scenes" if tgt == "scenes" else "markers"),
                                       "allow_write": app.allow_write, "perf_sets": app.perf_sets_light(),
                                       "weights": __import__("pairing").DEFAULT_W,
                                       "version": {"running": VERSION, "files": disk_version()},
                                       "sets": [{"id": x["id"], "name": x["name"], "count": len(x.get("pos", []))}
                                                for x in app.sets["sets"]]})
            if path in ("/scenes", "/scenes.html") and (HERE / "scenes.html").exists():
                return self.send(200, (HERE / "scenes.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/scenes/state":
                return self.json(200, app.scenes_state())
            if path == "/api/watch":   # Feedback: 👍 / 👎 / comments on markers and scenes (?k=&id= = that one item, raw)
                q = parse_qs(urlparse(self.path).query)
                if q.get("k") and q.get("id"):
                    app._watch()
                    return self.json(200, {"item": app._witem(q["k"][0], q["id"][0]), "now": int(time.time())})
                if q.get("brief"):   # just what the buttons need: thumb and comment count per item
                    return self.json(200, {"items": [{"k": x["k"], "id": x["id"], "v": x["v"], "n": len(x["comments"])}
                                                     for x in app._watch()["items"]]})
                return self.json(200, app.watch_state())
            if path == "/api/scenes/hunt":   # Scene Gem hunt: when each scene was last shown, and scenes with no preview
                return self.json(200, app.shunt())
            if path.startswith("/pimg/"):   # performer picture, small (Feedback)
                data = app.perf_img(os.path.basename(path).rsplit(".", 1)[0])
                return self.send(200, data, "image/jpeg", cache=True) if data else self.send(404, b"")
            if path.startswith("/shot/"):   # scene screenshot, small
                sid = os.path.basename(path).rsplit(".", 1)[0]
                data = app.scene_shot(sid)
                return self.send(200, data, "image/jpeg", cache=True) if data else self.send(404, b"")
            if path in ("/scene", "/scene.html") and (HERE / "scene.html").exists():
                return self.send(200, (HERE / "scene.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/scene_frames":
                sid = (parse_qs(urlparse(self.path).query).get("id") or [""])[0]
                try:
                    out = app.scene_frames(sid)
                except Exception as e:
                    return self.json(502, {"error": f"Could not read the scene from Stash: {e}"})
                if out is None:
                    return self.json(404, {"error": "Scene not found in Stash."})
                public = app.stash_public()
                return self.json(200, {**out, "stash_url": public, "player": app.player,
                                       "stream_key": app.args.api_key or ""})
            if path.startswith("/sprite/"):   # the scene's sprite sheet, fetched from Stash
                sid = os.path.basename(path).rsplit(".", 1)[0]
                try:
                    q = "query($id: ID!) { findScene(id: $id) { paths { sprite } } }"
                    sc = Stash(app.args.stash_url, app.args.api_key).gql(q, {"id": sid})["findScene"] or {}
                    url = (sc.get("paths") or {}).get("sprite")
                    data = Stash(app.args.stash_url, app.args.api_key).get_bytes(url) if url else None
                except Exception:
                    data = None
                if not data:
                    return self.send(404, b"")
                self.send_response(200)   # the page adds ?v=<version>; kept for an hour in case Stash regenerates it identically named
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=3600")
                self.end_headers()
                self.wfile.write(data)
                return
            if path.startswith("/clip/"):   # original-quality cut of the marker, for download
                mid = os.path.basename(path).rsplit(".", 1)[0]
                m = next((x for x in app.markers if x["id"] == mid), None)
                if m is None or m.get("deleted"):
                    return self.send(404, b"Marker not found", "text/plain")
                wm = "wm=1" in (urlparse(self.path).query or "")
                with app.__dict__.setdefault("_clip_lock", threading.Lock()):   # one cut at a time
                    t0 = time.time()
                    f, err = app.cut_clip(m, wm=wm)
                if err:
                    log(f"Clip m{mid}: {err}")
                    return self.send(500, err.encode(), "text/plain; charset=utf-8")
                if wm and time.time() - t0 > 1:
                    log(f"Watermarked clip m{mid}: {time.time() - t0:.1f}s")
                return self.send_ranged(f, "video/mp4", app.download_name(m, " wm" if wm else ""))
            if path.startswith("/thumbs/"):
                name = os.path.basename(path)
                f = app.cache.thumbs / name
                if f.suffix == ".jpg" and f.exists():
                    return self.send(200, f.read_bytes(), "image/jpeg", cache=True)
                return self.send(404, b"")
            self.send(404, b"not found", "text/plain")

        def do_POST(self):
            path = urlparse(self.path).path
            if self.blocked(path):
                return
            if path == "/api/backup/restore":
                return self.restore_backup()
            try:
                data = self.body()
            except Exception:
                return self.json(400, {"error": "bad json"})
            if path == "/api/login" or path.startswith("/api/auth/"):
                return self.auth_post(path, data)
            if path.startswith("/api/review/") and DEV_REVIEW.exists():
                import devreview   # developer copy only
                return devreview.post(self, app, path, data)
            if path.startswith("/api/facets/") and DEV_FACETS.exists():
                import devfacets   # developer copy only
                return devfacets.post(self, app, path, data)
            if path.startswith("/api/setup/"):
                import firstrun
                code, obj = firstrun.api(app.args, None, path, data, self.local)
                return self.json(code, obj)
            if path.startswith("/api/gone/"):   # Gone: settings, a reason, forgetting
                import gone
                if path == "/api/gone/opts":
                    return self.json(200, gone.set_opts(app.cache.root, **{k: data.get(k) for k in gone.DEFAULT}))
                if path == "/api/gone/reason":
                    gone.set_reason(app.cache.root, str(data.get("key")), data.get("reason"))
                    return self.json(200, {"ok": True})
                if path == "/api/gone/note":   # {key, text} adds, {key, drop: time} removes
                    return self.json(200, {"notes": gone.note(app.cache.root, str(data.get("key")), data.get("text"), data.get("drop"))})
                if path == "/api/gone/forget":
                    if data.get("all"):
                        gone.forget_all(app.cache.root)
                    else:
                        gone.forget(app.cache.root, str(data.get("key")))
                    return self.json(200, {"ok": True})
                return self.json(404, {"error": "not found"})
            if path == "/api/hook":   # from the Marker Clusters plugin in Stash
                app.auto.hook(data)
                return self.json(200, {"ok": True})
            if path.startswith("/api/pairing/"):
                import pairing as pr
                tgt = "scenes" if data.get("target") == "scenes" else "markers"
                tags = [str(t) for t in data.get("tags") or []][:3]
                if not tags:
                    return self.json(400, {"error": "Choose a tag first."})
                if path == "/api/pairing/recommend":
                    W = pr.weights(data.get("weights"))
                    try:
                        alpha = max(0.25, min(4.0, float(data.get("text_strength") or 1.0)))
                        return self.json(200, app.pairing_recommend(tgt, tags, W, data.get("filter"),
                                                                    data.get("text") or "", alpha,
                                                                    bool(data.get("show_dismissed"))))
                    except RuntimeError as e:
                        return self.json(400, {"error": str(e)})
                if path == "/api/pairing/dismiss":
                    n = pr.Dismissed(app.cache.root).change(tgt, tags, data.get("ids") or [], undo=bool(data.get("undo")))
                    return self.json(200, {"dismissed": n})
                if path == "/api/pairing/save":
                    if not app.allow_write:
                        return self.json(403, {"error": "Tag editing is off (Settings → Tag editing)."})
                    ids = [str(i) for i in data.get("ids") or []]
                    if not ids or len(ids) > 2000:
                        return self.json(400, {"error": "Pick 1 to 2000 items."})
                    out = []
                    try:
                        for t in tags:
                            fn = app.edit_scene_tag if tgt == "scenes" else app.edit_marker_tag
                            res, err = fn(ids, t, log_label="Missing tags")
                            if err:
                                return self.json(409, {"error": err, "done": out})
                            out.append({"tag": t, "changed": len(res["changed"]), "unchanged": len(res["unchanged"]),
                                        "failed": len(res["failed"]), "edit": (res.get("edit") or {}).get("id")})
                    except Exception as e:
                        return self.json(502, {"error": f"Stash refused the change: {e}", "done": out})
                    log(f"Missing tags: {tgt} {', '.join(app.tag_name(t) for t in tags)}: "
                        + ", ".join(f"{o['changed']} changed" for o in out))
                    return self.json(200, {"done": out})
                return self.json(404, {"error": "not found"})
            if path == "/api/backup/dir":   # choose the backup folder on the PC ("" = the program's own backups folder)
                raw = str(data.get("dir") or "").strip().strip('"')
                if raw:
                    d = Path(os.path.expandvars(os.path.expanduser(raw)))
                    if not d.is_absolute():
                        return self.json(400, {"error": "Give the full path of a folder on the PC (for example D:\\Backups\\Marker Clusters)."})
                    try:
                        d.mkdir(parents=True, exist_ok=True)
                        t = d / ".mc-write-test"
                        t.write_text("ok"); t.unlink()
                    except OSError as e:
                        return self.json(400, {"error": f"Can't write to {d}: {e}"})
                    raw = str(d)
                app.backup_dir = raw
                app.save_ui()
                return self.json(200, {"folder": str(app.bk_dir()), "chosen": raw})
            if path == "/api/backup/save":   # make a backup in <program>/backups on the PC (no download), in the background
                job = app.bk_job or {}
                if job.get("running"):
                    return self.json(409, {"error": "A backup is already being made."})
                full = bool(data.get("full"))
                app.bk_job = {"running": True, "full": full, "started": time.strftime("%H:%M:%S")}

                def work():
                    import backup as bk
                    t0 = time.time()
                    try:
                        f = bk.make(app.cache.root, HERE, VERSION, full=full, out_dir=app.bk_dir())
                        app.bk_job = {"running": False, "full": full, "name": f.name, "folder": str(f.parent),
                                      "size": f.stat().st_size, "secs": round(time.time() - t0)}
                        log(f"Backup saved: {f}")
                    except Exception as e:
                        app.bk_job = {"running": False, "full": full, "error": str(e)}
                threading.Thread(target=work, daemon=True, name="backup").start()
                return self.json(200, app.bk_job)
            if path == "/api/backup/restore":
                return self.json(400, {"error": "Send the zip file itself"})
            if path.startswith("/api/visage/"):
                v = app.visage
                try:
                    if path == "/api/visage/settings":
                        v.save(data.get("kind") or "", data.get("url") or "")
                        return self.json(200, v.status())
                    if path == "/api/visage/test":
                        be = v.backend()
                        err = be.check() if be else "Choose a backend first."
                        return self.json(200, {"ok": err is None, "error": err, "desc": be.desc if be else ""})
                    if path == "/api/visage/start":
                        return self.json(200, {"job": v.start(data.get("id"))})
                    if path == "/api/visage/cancel":
                        v.cancel(data.get("id"))
                        return self.json(200, {"ok": True})
                except Exception as e:
                    return self.json(400, {"error": str(e)})
                return self.json(404, {"error": "not found"})
            if path == "/api/auto/opts":
                app.auto.set_opts(data)
                return self.json(200, app.auto.status())
            if path == "/api/ignored":
                # Changes only (add / remove), never the whole list: a page left open in another tab (with an older
                # list) must not overwrite what was ignored since. The whole list is refused (an older page).
                if "ignored" in data and not ("add" in data or "remove" in data):
                    return self.json(409, {"error": "This page is out of date: reload it, then change the tags again.",
                                           "ignored": sorted(app.ignored)})
                before = set(app.ignored)
                app.ignored |= {str(x) for x in data.get("add") or []}
                app.ignored -= {str(x) for x in data.get("remove") or []}
                if app.ignored == before:
                    return self.json(200, {"ok": True, "ignored": sorted(app.ignored)})
                app.save_ui()
                return self.json(200, {"ok": True, "ignored": sorted(app.ignored)})
            if path == "/api/cluster":
                if not app.lock.acquire(blocking=False):
                    return self.json(409, {"error": "Clustering is already running"})
                try:
                    # ("ignored" sent by a page is not taken: the server's list is the one kept; see /api/ignored)
                    app.params = {**DEFAULT_PARAMS, **app.params, **(data.get("params") or {})}
                    app.save_ui()
                    reloaded = app.reload_if_changed()
                    t = time.time()
                    vecs, flips = app.emb_vecs, app.flips
                    # developer copy only (devtools.js present): {"engine": "clip"} clusters in plain CLIP, to compare
                    # {"engine": "pca32"}: plain CLIP reduced to 32 dims by PCA (centred, unit rows), no learning
                    dev_eng = data.get("engine") if DEV_JS.exists() and data.get("engine") in ("clip", "pca32", "pcaw32", "abtt") else None
                    dev = data.get("dev") if DEV_JS.exists() and isinstance(data.get("dev"), dict) and data["dev"].get("method") else None
                    # the default (graph): plain CLIP in PCA 32, k-nearest-neighbour graph, communities at "detail",
                    # hubness fix and leftovers placed (tuned on the developer's library, 2026-12-10)
                    if dev is None and app.params.get("method", "graph") == "graph":
                        dev = {"method": "graph", "res": float(app.params.get("detail") or 8), "hub": True, "assign": True}
                        if dev_eng is None and data.get("engine") != "tuned":
                            dev_eng = "pca32"
                    use_tuned = app.tuned is not None and dev_eng is None
                    if use_tuned:   # pictures in the tuned space (tags are mixed in as before)
                        vecs = app.tuned(vecs)
                        if flips and flips[0] and flips[1] is not None:
                            flips = (flips[0], app.tuned(flips[1]))
                    elif dev_eng in ("pca32", "pcaw32", "abtt") and vecs is not None and len(vecs) > 32:
                        # pca32: PCA to 32 dims; pcaw32: the same, whitened (every component the same spread);
                        # abtt: all-but-the-top (centre, take out the 3 largest components, keep all dims)
                        from sklearn.decomposition import PCA
                        U = vecs / np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-12)
                        pca = PCA(n_components=3 if dev_eng == "abtt" else 32, whiten=dev_eng == "pcaw32", random_state=0).fit(U)
                        def _p(A):
                            A = np.asarray(A, np.float32); sh = A.shape
                            A = A.reshape(-1, sh[-1]); A = A / np.maximum(np.linalg.norm(A, axis=1, keepdims=True), 1e-12)
                            if dev_eng == "abtt":
                                C = A - pca.mean_
                                Z = (C - (C @ pca.components_.T) @ pca.components_).astype(np.float32)
                            else:
                                Z = pca.transform(A).astype(np.float32)
                            Z /= np.maximum(np.linalg.norm(Z, axis=1, keepdims=True), 1e-12)
                            return Z.reshape(*sh[:-1], Z.shape[-1])
                        vecs = _p(vecs)
                        if flips and flips[0] and flips[1] is not None:
                            flips = (flips[0], _p(flips[1]))
                    no_umap = bool(data.get("no_umap")) and DEV_JS.exists()
                    res = cluster(app.markers, app.emb_ids, vecs, app.ignored, app.params, app.exclude(), flips,
                                  no_umap=no_umap, dev=dev)
                    res["stats"]["engine"] = "tuned" if use_tuned else (dev_eng or "clip")
                    res["stats"]["umap"] = res["stats"]["method"] == "umap"
                    res["stats"]["timings"]["total"] = round(time.time() - t, 2)
                    emb = set(app.emb_ids)   # "excluded" counted Hidden ones too: show them apart
                    nh = len(app.hidden() & emb)
                    res["stats"]["excluded_hidden"] = nh
                    res["stats"]["excluded_blank"] = max(0, res["stats"].get("excluded_blank", 0) - nh)
                    res["reloaded"] = reloaded
                    app.result = res
                    write_json(app.cache.model_dir / "result.json", res)
                    return self.json(200, res)
                except Exception as e:
                    return self.json(500, {"error": str(e)})
                finally:
                    app.lock.release()
            if path == "/api/find":
                import sprites as sp
                try:
                    app.reload_if_changed()
                    src = data.get("source") or {}
                    by_id = {m["id"]: m for m in app.markers}
                    pos, neg, name = [], [], None
                    if src.get("type") == "auto":
                        cl = next((c for c in (app.result or {}).get("clusters", []) if c["label"] == int(src.get("label", -99))), None)
                        if not cl:
                            return self.json(400, {"error": "That auto cluster no longer exists. Re-open it from the Auto tab."})
                        names = ", ".join(t["name"] for t in cl["tags"][:3])
                        rank = [c["label"] for c in app.result["clusters"]].index(cl["label"]) + 1
                        name = ("Unclustered" if cl["label"] == -1 else f"Auto #{rank}") + (f" · {names}" if names else "")
                        pos = cl["members"]
                    elif src.get("type") in ("marker", "examples"):
                        pos = [str(src.get("id"))] if src.get("type") == "marker" else [str(x) for x in src.get("pos", [])]
                        neg = [] if src.get("type") == "marker" else [str(x) for x in src.get("neg", [])]
                        name = "Marker #" + pos[0] if src.get("type") == "marker" else str(src.get("name") or "Search examples")[:160]
                    elif src.get("type") == "custom":
                        sid = src.get("id")
                        st = next((x for x in app.sets["sets"] if x["id"] == sid), None) if sid else None
                        pos = (st or app.explore).get("pos", [])
                        neg = (st or app.explore).get("neg", [])
                        name = f"Custom #{st['id']} {st['name']}" if st else "Custom (unsaved)"
                    flip = bool(data.get("flip"))
                    Q = QF = N = NF = None
                    if name:   # Hidden markers are not used as examples
                        hid = app.hidden()
                        pos = [x for x in pos if str(x) not in hid]
                        neg = [x for x in neg if str(x) not in hid]
                        Q, QF = app.member_vectors(pos, flip)
                        if Q is None:
                            return self.json(400, {"error": "The cluster has no members with image vectors."})
                        N, NF = app.member_vectors(neg, flip)
                    idx = app.sprite_idx()
                    if not len(idx.V):
                        return self.json(400, {"error": "No sprite vectors for this image model yet. Vectorize some scenes first: ☰ → Sprite search prep."})
                    # Look: words matched against the pictures (CLIP text tower). "a -b -c": b and c are pushed away.
                    look = " ".join(str(data.get("look") or "").split())[:300]
                    LV = None
                    if look:
                        parts = [x.strip() for x in (" " + look).split(" -")]
                        lp, ln = parts[0], [x for x in parts[1:] if x]
                        if not lp:
                            return self.json(400, {"error": "Look: write what to look for first, then -words to avoid."})
                        if lp:
                            try:
                                T = app.clip_text([lp] + ln)
                            except Exception as e:
                                return self.json(400, {"error": f"Could not load the CLIP text model for Look: {e}"})
                            if T.shape[1] != idx.V.shape[1]:
                                return self.json(400, {"error": "Look needs sprite vectors made with the current image model."})
                            LV = T[0] - (0.5 * T[1:].mean(axis=0) if len(T) > 1 else 0)
                            LV = (LV / max(float(np.linalg.norm(LV)), 1e-12)).astype(np.float32)
                    # Add temporary sprite examples without creating Stash markers or changing saved sets.
                    sprite_examples = data.get("sprite_examples") or []
                    if not isinstance(sprite_examples, list) or len(sprite_examples) > 64:
                        return self.json(400, {"error": "Choose at most 64 sprite examples."})
                    example_scenes = set()
                    if sprite_examples:
                        first = idx.scene_bounds()
                        scene_pos = {sid: i for i, sid in enumerate(idx.scene_ids)}
                        extra, seen_examples = [], set()
                        for e in sprite_examples:
                            sid, frame = str(e.get("scene_id")), int(e.get("frame", -1))
                            si = scene_pos.get(sid)
                            if si is None or not 0 <= frame < first[si+1]-first[si]:
                                return self.json(400, {"error": "A sprite example is no longer indexed. Clear examples and search again."})
                            row = int(first[si]+frame)
                            if abs(float(idx.t[row])-float(e.get("t", -999))) > 0.1:
                                return self.json(400, {"error": "Sprite timing changed. Clear examples and search again."})
                            if (sid, frame) in seen_examples: continue
                            seen_examples.add((sid, frame)); example_scenes.add(sid); extra.append(idx.V[row])
                        E = np.asarray(extra, dtype=np.float32)
                        if QF is not None: QF = np.concatenate([QF, np.repeat(E[:,None,:],3,axis=1)])
                        Q = E if Q is None else np.concatenate([Q,E])
                        if name is None: name = "Selected sprite frames"
                    cidx = idx   # plain CLIP frames: Look (words) is always matched here
                    if data.get("engine") == "you" and Q is not None and DEV_FACETS.exists():   # developer copy: examples in your space
                        import devfacets
                        idx, Q, QF, N, NF = devfacets.sprite_space(app, idx, Q, QF, N, NF)
                    elif app.tuned is not None and Q is not None and data.get("engine") != "clip":   # examples in the tuned space
                        import tuned
                        idx = tuned.sprite_view(idx, app.tuned, sp.model_dir(app.cache.root, app.cache.model, app.cache.pretrained))
                        Q, QF, N, NF = (None if A is None else app.tuned(A) for A in (Q, QF, N, NF))
                    t = time.time()
                    scenes = {x["id"]: x for x in read_json(sp.root(app.cache.root) / "scenes.json", {}).get("scenes", [])}

                    exclude = {by_id[m]["scene_id"] for m in pos if m in by_id} if (name and data.get("hide_member_scenes", True)) else set()
                    if data.get("hide_member_scenes", True): exclude |= example_scenes
                    if scenes:   # scenes deleted in Stash (gone from the scene list): their vectors stay on disk, but not in results
                        exclude |= {sid for sid in idx.scene_ids if sid not in scenes}
                    fl = text_filter(data.get("filter", ""))
                    if fl:   # filter by performer (and their aliases), title, studio, file name, then take the top
                        pal = app.perf_aliases()
                        exclude |= {sid for sid in idx.scene_ids
                                    if not fl(norm_text(" ".join([scenes.get(sid, {}).get("title", ""), scenes.get(sid, {}).get("studio", ""),
                                                                   scenes.get(sid, {}).get("file", "")] + [a for n in scenes.get(sid, {}).get("performers", [])
                                                                                                         for a in [n, *(pal.get(n) or ())]])))}
                    ps = app.perf_set_members(data.get("perf_set"))
                    if ps is not None:   # performer set: only scenes with any member
                        import performers as pf
                        sp_ids = pf.scene_performer_ids(app.cache.root)
                        exclude |= {sid for sid in idx.scene_ids if not (sp_ids.get(sid, set()) & ps)}
                    k = max(1, min(27000, int(data.get("k", 60))))
                    offset = max(0, int(data.get("offset", 0)))
                    per_scene = max(1, min(20, int(data.get("per_scene", 3))))
                    text_q = (data.get("text") or "").strip()
                    tm = app.best_text_model() if text_q else None
                    if tm:
                        import text_embed as te
                        text_rev = file_rev(te.model_dir(app.cache.root, tm) / "vectors.npz")
                    else: text_rev = None
                    # Hash query vectors, not all library vectors. Include effective exclusions and data revisions.
                    qhash = hashlib.sha256()
                    for v in (Q,QF,N,NF):
                        qhash.update(str(None if v is None else v.shape).encode())
                        if v is not None: qhash.update(np.ascontiguousarray(v).tobytes())
                    key = (app._sprite_key, app.loaded_mtimes, file_rev(sp.root(app.cache.root) / "scenes.json"),
                           qhash.hexdigest(), tuple(sorted(exclude)), text_q, tm, text_rev, look,
                           float(data.get("text_weight",1.0)), data.get("match","mean"), per_scene)
                    with find_cache_lock:
                        cached = find_cache.get(key)
                        if cached is not None: find_cache.move_to_end(key)
                    hit = cached is not None
                    if hit:
                        segs, tmodel, no_text = cached
                    else:
                        # text closeness (per scene), using the best text model available
                        text_q = (data.get("text") or "").strip()
                        tscore, tmodel, no_text = None, None, 0
                        if text_q:
                            tmodel = app.best_text_model()
                            if not tmodel:
                                return self.json(400, {"error": "No text vectors yet. Build them on the Text similarity page."})
                            tidx = app.text_idx(tmodel)
                            V, H = tidx.field("both")
                            qv = tidx.encoder().encode([text_q])[0]
                            ts = V @ qv
                            tscore = {sid: float(ts[i]) for sid, i in tidx.pos.items() if H[i]}
                            no_text = sum(1 for sid in idx.scene_ids if sid not in tscore)

                        alpha = float(data.get("text_weight", 1.0))
                        if Q is not None or LV is not None:
                            if Q is not None:
                                score = idx.score(Q, QF, N, NF, match=data.get("match", "mean"), exclude_scenes=exclude)
                            if LV is not None:
                                ls = cidx.score(LV[None, :], exclude_scenes=exclude)
                                if Q is None:
                                    score = ls
                                else:   # examples and words: add the two after putting both on the same scale
                                    ok = np.isfinite(score)
                                    def z(x):
                                        return (x - x[ok].mean()) / max(float(x[ok].std()), 1e-6)
                                    score = np.where(ok, z(score) + z(ls), -np.inf).astype(np.float32)
                            img = score if tscore is not None else None
                            if tscore is not None:
                                # image closeness × text closeness^strength (negatives become 0; scenes without text get 0)
                                text_factors = np.array([max(tscore.get(sid, 0.0), 0.0) ** alpha for sid in idx.scene_ids], np.float32)
                                score = np.maximum(score, 0) * text_factors[idx.scene]
                            segs = idx.segments(score, k=4000, per_scene=per_scene, exclude_scenes=exclude)
                            if tscore is not None:   # also return the breakdown (image, text)
                                first = idx.scene_bounds()[:-1]   # position of each scene's first frame
                                spos = {sid: k_ for k_, sid in enumerate(idx.scene_ids)}
                                for g in segs:
                                    g["img"] = round(float(img[first[spos[g["scene_id"]]] + g["frame"]]), 3)
                                    g["text"] = round(tscore.get(g["scene_id"], 0.0), 3)
                        else:
                            if tscore is not None:
                                order = sorted((sid for sid in idx.scene_ids if sid in tscore), key=lambda x: -tscore[x])
                            else:   # filter only: newest added first
                                order = sorted(idx.scene_ids, key=lambda x: scenes.get(x, {}).get("added", ""), reverse=True)
                            segs = sp.scene_results(idx, order, k=len(idx.scene_ids), exclude_scenes=exclude, scores=tscore)
                            for g in segs:
                                if tscore is not None:
                                    g["text"] = g["score"]
                        with find_cache_lock:
                            find_cache[key] = (segs, tmodel, no_text)
                            find_cache.move_to_end(key)
                            while len(find_cache) > 4: find_cache.popitem(last=False)
                    total = len(segs)
                    # Decorate just this page; do not modify the cached raw rows.
                    segs = [dict(g) for g in segs[offset:offset+k]]
                    sec = round(time.time() - t, 2)
                    for g in segs:
                        sc = scenes.get(g["scene_id"], {})
                        g.update({"title": sc.get("title") or sc.get("file") or g["scene_id"], "studio": sc.get("studio", ""),
                                  "performers": sc.get("performers", []), "dur": sc.get("dur", 0), "added": sc.get("added", ""),
                                  "markers": sc.get("markers", 0), "sprite": sc.get("sprite", "")})
                        try:
                            cues = app.vtt_cues(sc) if sc else []
                            if g["frame"] < len(cues):
                                g["xywh"] = list(cues[g["frame"]][2:6])
                        except Exception:
                            pass
                    public = app.stash_public()
                    if look and name is None: name = "Look: " + look
                    elif look: name += " + look: " + look
                    return self.json(200, {"name": name, "members": int(len(Q)) if Q is not None else 0, "look": bool(LV is not None),
                                           "excluded": int(len(N)) if N is not None else 0,
                                           "frames": int(len(idx.V)), "scenes": len(idx.scene_ids), "sec": sec,
                                           "segments": segs, "total": total, "offset": offset, "cached": hit, "flips": len(app.flips[0]), "stash_url": public,
                                           "text_model": tmodel, "no_text": no_text,
                                           "stream_key": app.args.api_key or "", "player": app.player})
                except Exception as e:
                    return self.json(500, {"error": str(e)})
            if path.startswith("/api/sprites/"):
                import sprites as sp
                try:
                    if path == "/api/sprites/refresh":
                        sp.cmd_scenes(argparse.Namespace(stash_url=app.args.stash_url, api_key=app.args.api_key,
                                                         cache_dir=str(app.cache.root)))
                        return self.json(200, {"ok": True})
                    if path == "/api/sprites/build":
                        if app.sprite_job.running():
                            return self.json(409, {"error": "Already running"})
                        ids = [str(x) for x in data.get("ids", [])]
                        if not ids:
                            return self.json(400, {"error": "No scenes selected"})
                        app.auto.sprite_start(ids, {"count": len(ids), "force": bool(data.get("force")), "full": bool(data.get("full"))},
                                              "queue.json", ["--force"] if data.get("force") else [], full=bool(data.get("full")))
                        return self.json(200, app.sprite_job.status())
                    if path == "/api/sprites/stop":
                        if app.sprite_job.running():
                            app.sprite_job.proc.terminate()
                        return self.json(200, {"ok": True})
                except Exception as e:
                    return self.json(500, {"error": str(e)})
                return self.json(404, {"error": "not found"})
            if path.startswith("/api/perf/"):
                import performers as pf
                t0_req = app._perf_used = time.time()
                try:
                    if path == "/api/perf/build":
                        a = argparse.Namespace(stash_url=app.args.stash_url, api_key=app.args.api_key,
                                               cache_dir=str(app.cache.root))
                        pf.cmd_build(a)
                        return self.json(200, {"ok": True})
                    if path == "/api/perf/sets/save":
                        cur, sets = pf.save_set(app.cache.root, data)
                        return self.json(200, {"set": cur, "sets": sets})
                    if path == "/api/perf/sets/delete":
                        return self.json(200, {"sets": pf.delete_set(app.cache.root, data.get("id"))})
                    if path == "/api/perf/divisions":   # performer details: the best place in each division
                        return self.json(200, {"divs": app.perf_divisions(data.get("id"))})
                    if path == "/api/perf/weights":
                        app.perf_weights = {k: float(v) for k, v in (data.get("weights") or {}).items() if k in pf.WEIGHT_KEYS}
                        app.save_ui()
                        return self.json(200, {"ok": True})
                    idx = app.perf_idx()
                    w = {**pf.DEFAULT_WEIGHTS, **(app.perf_weights or {}), **(data.get("weights") or {})}
                    if path == "/api/perf/similar":
                        return self.json(200, {"results": idx.similar(str(data.get("id")), w, int(data.get("k", 40)),
                                                                      unrated_only=bool(data.get("unrated_only")))})
                    if path == "/api/perf/suggest":
                        return self.json(200, {"results": idx.suggest(
                            [str(x) for x in data.get("members", [])], [str(x) for x in data.get("excluded", [])], w,
                            match=data.get("match", "mean"), k=int(data.get("k", 60)),
                            unrated_only=bool(data.get("unrated_only")))})
                    if path == "/api/perf/discover":
                        return self.json(200, idx.discover(w, int(data.get("min_rating", 80))))
                    if path == "/api/perf/groups":
                        t = time.time()
                        res = idx.groups(w, int(data.get("min_size", 5)), int(data.get("min_scenes", 2)))
                        res["sec"] = round(time.time() - t, 1)
                        tm = res.pop("timing", {})
                        if DEV_JS.exists():   # developer copy only: where the time went (index = rebuilt for this request)
                            res["timing"] = {"index": getattr(app, "_perf_sec", 0), "last_index_build": getattr(app, "_perf_last_build", None), **tm,
                                             "request": round(time.time() - t0_req, 2)}
                        return self.json(200, res)
                except Exception as e:
                    return self.json(500, {"error": str(e)})
                return self.json(404, {"error": "not found"})
            if path.startswith("/api/text/"):
                import text_embed as te
                try:
                    if path == "/api/text/build":
                        import importlib.util
                        mid = data.get("model", te.DEFAULT_MODEL)
                        if mid != "tfidf" and importlib.util.find_spec("sentence_transformers") is None \
                                and not os.environ.get("MARKER_CLUSTER_FAKE_TEXT"):
                            return self.json(400, {"error": "This model needs extra packages. Run setup_text (.bat on Windows, .command on Mac, .sh on Linux) once, then Restart server."})
                        if app.text_job.running():
                            return self.json(409, {"error": "Already building"})
                        app.auto.text_start(mid, {"model": mid, "full": bool(data.get("full"))}, full=bool(data.get("full")))
                        return self.json(200, app.text_job.status())
                    if path == "/api/text/stop":
                        if app.text_job.running():
                            app.text_job.proc.terminate()
                        return self.json(200, {"ok": True})
                    idx = app.text_idx(data.get("model", te.DEFAULT_MODEL))
                    f = data.get("field", "both")
                    if path == "/api/text/search":
                        return self.json(200, {"results": idx.search(data.get("q", ""), f, int(data.get("k", 50)))})
                    if path == "/api/text/similar":
                        return self.json(200, {"results": idx.similar(str(data.get("id")), f, int(data.get("k", 50)))})
                    if path == "/api/text/check":
                        scenes = read_json(te.text_root(app.cache.root) / "scenes.json", [])
                        t = time.time()
                        res = te.neighbor_check(idx, scenes, f)
                        res["sec"] = round(time.time() - t, 2)
                        return self.json(200, res)
                except Exception as e:
                    return self.json(500, {"error": str(e)})
                return self.json(404, {"error": "not found"})
            if path == "/api/model":
                m, pre = data.get("model"), data.get("pretrained")
                if not any(x["model"] == m and x["pretrained"] == pre for x in app.cache.models()):
                    return self.json(400, {"error": "No vectors for this model yet. Build them first."})
                keep = (app.ignored, app.params, app.explore, app.player, app.perf_weights)
                app.cache.set_model(m, pre)
                app.reload()
                app.ignored, app.params, app.explore, app.player, app.perf_weights = keep
                app.result = None   # don't mix results from another model
                app.save_ui()
                log(f"Switched model: {m} / {pre} ({len(app.emb_ids)} embeddings)")
                return self.json(200, {"ok": True})
            if path == "/api/mcprev":   # Marker Clusters' own previews: status / turn auto on or off / make for all rated
                mp = app.mcprev
                if "auto" in data:
                    app.mcprev_auto = bool(data["auto"]); app.save_ui()
                if data.get("all"):
                    rated = [k for k, v in app.meta.items() if v.get("rating") is not None]
                    known = {m["id"] for m in app.markers if not m.get("deleted")}
                    mp.enqueue([k for k in sorted(rated, key=lambda k: -(app.meta[k].get("rating") or 0)) if k in known])
                return self.json(200, mp.status())
            if path == "/api/clientlog":   # the phone page reports that it was reloaded unexpectedly (crash notes)
                line = time.strftime("%Y-%m-%d %H:%M:%S ") + json.dumps({k: data.get(k) for k in list(data)[:20]}, ensure_ascii=False)[:1500]
                with open(app.cache.root / "client.log", "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                log("Page crash note: " + line[20:300])
                return self.json(200, {"ok": True})
            if path == "/api/battle":   # rating battles: one marker against rated ones
                bm = str(data.get("bm") or "") or None
                if bm:
                    if not app.bm_get(bm):
                        return self.json(404, {"error": "That bookmark is gone."})
                    if isinstance(data.get("members"), list):
                        app.bm_members(bm, data["members"])
                return self.json(*app.battle_data(str(data.get("id") or ""), str(data.get("pf") or "") or None,
                                                  str(data.get("mode") or "") or None, bm))
            if path == "/api/division/board":   # a division's ladder battle page: {bm, members}
                bm = str(data.get("bm") or "")
                if not app.bm_get(bm):
                    return self.json(404, {"error": "That division is gone."})
                return self.json(200, app.bm_board(bm, data["members"] if isinstance(data.get("members"), list) else None))
            if path in ("/api/battle/result", "/api/battle/undo") and data.get("bm"):   # inside a division: its ladder (title matches: overall too)
                bm = str(data["bm"])
                if path == "/api/battle/result":
                    if not data.get("a") or not data.get("b") or data.get("w") not in (0, 0.5, 1):
                        return self.json(400, {"error": "bad result"})
                    res, undone = app.bm_result(bm, data["a"], data["b"], data["w"], data.get("q"),
                                                data.get("place") if "place" in data else None), None
                else:
                    undone, res = app.bm_undo(bm)
                last = undone if path == "/api/battle/undo" else (app.bm_store()["log"].get(bm) or [{}])[-1]
                xo = (last or {}).get("xo")
                return self.json(200, {"ok": True, "undone": undone, "L": app.loss_map() if xo else {}, "tq": app.tagq_state(),
                                       "r": {k: [v[0], round(v[2], 3), v[3]] for k, v in res.items()},
                                       **({"xo": 1} if xo else {}), **app.bm_board(bm)})
            if path == "/api/bookmarks":   # Wall bookmarks: list / save / delete; rating = the bookmark's rating of ids
                return self.json(200, {"bms": app.bm_list()})
            if path == "/api/divisions":   # the Divisions tab: {members: {id: [ids]}}
                return self.json(200, {"divs": app.bm_summary(data.get("members") or {})})
            if path == "/api/divisions/ranks":   # marker details: the ladders as they are (changes nothing)
                return self.json(200, {"divs": app.bm_ranks()})
            if path == "/api/bookmarks/order":   # the Divisions tab's order: {ids}
                app.bm_order(data.get("ids") if isinstance(data.get("ids"), list) else [])
                return self.json(200, {"bms": app.bm_list()})
            if path == "/api/bookmarks/hue":   # a division's color or symbol: {id, hue 0-7} or {id, orb}
                b = app.bm_hue(data.get("id"), data.get("hue"), data.get("orb"))
                return self.json(200 if b else 400, {"bm": b} if b else {"error": "Color not set"})
            if path == "/api/bookmarks/reset":   # a division's ranking starts again (its battles are archived)
                return self.json(200 if app.bm_reset(data.get("id")) else 404, {"ok": True})
            if path in ("/api/bookmarks/save", "/api/bookmarks/delete", "/api/bookmarks/rating", "/api/bookmarks/rename"):
                if path in ("/api/bookmarks/rename", "/api/bookmarks/save") and data.get("name"):
                    sug = app.bm_name_taken(str(data["name"]).strip()[:60], data.get("id"))
                    if sug:
                        return self.json(409, {"error": "Another division has that name", "suggest": sug})
                if path == "/api/bookmarks/rename":
                    b = app.bm_rename(data.get("id"), data.get("name"))
                    return self.json(200 if b else 400, {"bm": b} if b else {"error": "Not renamed"})
                if path == "/api/bookmarks/save" and data.get("id") and not data.get("name"):   # a new filter for a division
                    b0 = app.bm_get(data["id"])
                    if not b0:
                        return self.json(404, {"error": "That division is gone."})
                    data["name"] = b0["name"]
                if path == "/api/bookmarks/save":
                    b = app.bm_save(data.get("name"), data.get("filter") or {}, data.get("auto"), data.get("id"))
                    return self.json(200, {"bm": b, "bms": app.bm_list()})
                if path == "/api/bookmarks/delete":
                    app.bm_delete(data.get("id"))
                    return self.json(200, {"bms": app.bm_list()})
                if not app.bm_get(data.get("id")):
                    return self.json(404, {"error": "That bookmark is gone."})
                res = app.bm_fit(data.get("id"), data.get("ids") if isinstance(data.get("ids"), list) else None)
                return self.json(200, {"r": {k: [v[0], round(v[2], 3), v[3]] for k, v in res.items()}})
            if path in ("/api/battle/result", "/api/battle/undo"):   # one pick (or taking the last one back): all ratings again
                if path == "/api/battle/result":
                    if not data.get("a") or not data.get("b") or data.get("w") not in (0, 0.5, 1):
                        return self.json(400, {"error": "bad result"})
                    res, undone = app.battle_result(data["a"], data["b"], data["w"], data.get("promote")), None
                else:
                    undone, res = app.battle_undo()
                return self.json(200, {"ok": True, "undone": undone, "L": app.loss_map(), "tq": app.tagq_state(),
                                       "r": {k: [v[0], round(v[2], 3), v[3]] for k, v in res.items()}})
            if path in ("/api/tags/held", "/api/tags/held/undo", "/api/tags/held/state"):
                # one marker's tag edits, held a few seconds (Undo drops them), then written in the background
                if path == "/api/tags/held/state":
                    return self.json(200, app.tagq_state(int(data.get("job") or 0) or None))
                if not app.allow_write:
                    return self.json(403, {"error": "Tag editing is off (Settings → Tag editing)."})
                mid = str(data.get("id") or "")
                m = next((x for x in app.markers if x["id"] == mid), None)
                if path == "/api/tags/held":
                    add = [str(t) for t in data.get("add") or []][:30]
                    rm = [str(t) for t in data.get("remove") or []][:30]
                    if m is None or not (add or rm):
                        return self.json(400, {"error": "bad request"})
                    jid = app.tagq_add(mid, add, rm, str(data.get("label") or "")[:40])
                    return self.json(200, {"job": jid, "hold": app.TAG_HOLD, "g": app.tags_now(m), "tq": app.tagq_state()})
                res = app.tagq_undo(int(data.get("job") or 0))
                return self.json(200, {"ok": True, "undo": res, **({"g": app.tags_now(m)} if m else {}), "tq": app.tagq_state()})
            if path == "/api/gem/loss":   # Gem hunt: the starting marker won, the unrated challenger lost
                app.gem_loss(str(data.get("id") or ""))
                return self.json(200, {"ok": True, "L": app.loss_map()})
            if path == "/api/gem/undo":
                app.gem_undo()
                return self.json(200, {"ok": True, "L": app.loss_map()})
            if path == "/api/marker/meta":
                out, err = app.set_marker_meta(data.get("id"), {k: data[k] for k in ("rating", "performers") if k in data})
                if err:
                    return self.json(404, {"error": err})
                return self.json(200, {"ok": True, "m": out})
            if path == "/api/performers/all":
                return self.json(200, {"performers": app.all_performers()})
            if path == "/api/settings/preview":
                app.preview_kind = "video" if data.get("kind") == "video" else "webp"
                app.save_ui()
                return self.json(200, {"ok": True, "preview_kind": app.preview_kind})
            if path == "/api/settings/write":
                app.allow_write = bool(data.get("on"))
                app.save_ui()
                return self.json(200, {"ok": True, "allow_write": app.allow_write})
            if path == "/api/stash/tags":
                if not app.allow_write:
                    return self.json(403, {"error": "Tag editing is off (Settings → Tag editing)."})
                try:
                    return self.json(200, {"tags": app.stash_tags()})
                except Exception as e:
                    return self.json(502, {"error": f"Could not get tags from Stash: {e}"})
            if path in ("/api/marker/add_tag", "/api/marker/tag_bulk", "/api/tag_edits/undo"):
                if not app.allow_write:
                    return self.json(403, {"error": "Tag editing is off (Settings → Tag editing)."})
                try:
                    if path == "/api/tag_edits/undo":
                        res, err = app.undo_tag_edit(data.get("id"))
                    else:
                        ids = [data.get("id")] if path == "/api/marker/add_tag" else (data.get("ids") or [])
                        if not ids or len(ids) > 2000:
                            return self.json(400, {"error": "Pick 1 to 2000 markers."})
                        res, err = app.edit_marker_tag(ids, data.get("tag"), remove=bool(data.get("remove")),
                                                       log_label=data.get("label"))
                except Exception as e:
                    return self.json(502, {"error": f"Stash refused the change: {e}"})
                if err:
                    return self.json(409, {"error": err})
                log(f"Tag edit {path.rsplit('/', 1)[-1]}: {len(res['changed'])} changed, {len(res['unchanged'])} unchanged,"
                    f" {len(res['skipped'])} skipped, {len(res['failed'])} failed")
                touched = set(res["changed"]) | set(res["unchanged"])
                return self.json(200, {"ok": True, **res,
                                       "g": {m["id"]: [t["id"] for t in m["tags"]] for m in app.markers if m["id"] in touched},
                                       "tags": sorted(tag_index(app.markers).values(), key=lambda t: (-t["count"], -t["scount"]))})
            if path == "/api/tag_edits":
                return self.json(200, {"edits": list(reversed(app.tag_edits()["edits"][-30:]))})
            if path == "/api/player":
                app.player = {"mode": data.get("mode", "one"), "id": data.get("id", "infuse")}
                app.save_ui()
                return self.json(200, {"ok": True})
            if path == "/api/explore":
                ex = data or {}
                app.explore = {"pos": [str(x) for x in ex.get("pos", [])],
                               "neg": [str(x) for x in ex.get("neg", [])],
                               "seen": [str(x) for x in ex.get("seen", [])],
                               "mode": ex.get("mode", "image"),
                               "match": ex.get("match", "mean"),
                               "hide_same_scene": bool(ex.get("hide_same_scene", True)),
                               "set_id": ex.get("set_id"),
                               "flip": bool(ex.get("flip"))}
                d = ex.get("draft") if ex.get("set_id") is not None else None   # the Unsaved cluster, kept while a saved one is open
                if isinstance(d, dict):
                    app.explore["draft"] = {k: [str(x) for x in d.get(k) or []] for k in ("pos", "neg", "seen")}
                app.save_ui()
                return self.json(200, {"ok": True})
            if path == "/api/sets/save":
                st = app.sets
                sid = data.get("id")
                now = time.strftime("%Y-%m-%d %H:%M:%S")
                fields = {"name": (data.get("name") or "").strip(),
                          "pos": [str(x) for x in data.get("pos", [])],
                          "neg": [str(x) for x in data.get("neg", [])],
                          "seen": [str(x) for x in data.get("seen", [])],
                          "mode": data.get("mode", "image"), "match": data.get("match", "mean"),
                          "flip": bool(data.get("flip")), "updated": now}
                cur = next((x for x in st["sets"] if x["id"] == sid), None) if sid else None
                if cur:
                    cur.update(fields)
                else:
                    cur = {"id": st["next_id"], "created": now, **fields}
                    if not cur["name"]:
                        cur["name"] = f"Set {cur['id']}"
                    st["next_id"] += 1
                    st["sets"].append(cur)
                write_json(app.sets_path, st)
                return self.json(200, {"set": cur, "sets": st["sets"]})
            if path == "/api/recommend":   # Custom → Recommended: unrated markers predicted from the rated ones (recommend.py)
                import recommend as rec
                app.reload_if_changed()
                F = app.features()
                by_id = {m["id"]: m for m in app.markers}
                fl = text_filter(data.get("filter", ""))
                ps = app.perf_set_members(data.get("perf_set"))
                scope = str(data.get("scope") or "all")
                sinfo = app.scene_info() if fl else {}
                pal = app.perf_aliases() if fl else {}
                wtx = app.watch_text("m") if fl else {}
                hid = app.hidden()
                ratings = {k: v["rating"] for k, v in app.meta.items()
                           if v.get("rating") is not None and k in by_id and not by_id[k].get("deleted") and k not in hid}
                perfs_of = lambda mid: [str(x.get("id")) for x in app.eff_perfs(by_id[mid])] if mid in by_id else []
                cands = [m["id"] for m in app.markers if not m.get("deleted") and m["id"] not in hid and m["id"] not in ratings
                         and (not fl or fl(marker_hay(m, app.eff_perfs(m), scope, sinfo.get(str(m["scene_id"])), pal, wtx.get(m["id"]))))
                         and (ps is None or any(x["id"] in ps for x in app.eff_perfs(m)))]
                names = {m["id"]: (m.get("title") or m.get("primary_tag") or "") for m in app.markers}
                try:
                    rkey = (app.loaded_mtimes, app._feat_key, app.meta_ver, tuple(ratings.items()), tuple(cands))
                    with recommend_cache_lock:
                        item = recommend_cache.get(rkey)
                        if item is not None: recommend_cache.move_to_end(rkey)
                    if item is None:
                        item = rec.recommend(F, by_id, ratings, perfs_of, cands, names)
                        with recommend_cache_lock:
                            recommend_cache[rkey] = item
                            recommend_cache.move_to_end(rkey)
                            while len(recommend_cache) > 2: recommend_cache.popitem(last=False)
                    res, check = item
                except Exception as e:
                    return self.json(500, {"error": f"Recommendation failed: {e}"})
                k = int(data.get("k", 60))
                return self.json(200, {"results": res[:k], "total": len(res), "check": check})
            if path == "/api/watch":   # {k: "m" | "s", id, v: "up" | "down" | null (off)}
                return self.json(200, app.watch_set(str(data.get("k")), str(data.get("id")), data.get("v")))
            if path == "/api/watch/order":   # {order: ["m:<id>", "s:<id>", ...]} / {reset: true}
                return self.json(200, app.watch_order(data.get("order"), bool(data.get("reset"))))
            if path == "/api/watch/comment":   # {k, id, text} adds a comment; {k, id, drop: its time} removes one
                return self.json(200, app.watch_comment(str(data.get("k")), str(data.get("id")), data.get("text"), data.get("drop")))
            if path == "/api/scenes/hunt":   # {seen: [scene ids]} / {nopreview: scene id}
                return self.json(200, app.shunt(seen=[str(x) for x in data.get("seen") or []], nopreview=data.get("nopreview")))
            if path == "/api/hidden":   # the special Custom cluster "Hidden": {ids, hide: true/false}
                cur = [str(x) for x in app.sets.get("hidden", [])]
                ids = [str(x) for x in (data.get("ids") or [])]
                if data.get("hide"):
                    cur += [x for x in ids if x not in cur]
                else:
                    cur = [x for x in cur if x not in set(ids)]
                app.sets["hidden"] = cur
                write_json(app.sets_path, app.sets)
                return self.json(200, {"hidden": cur})
            if path == "/api/sets/delete":
                st = app.sets
                st["sets"] = [x for x in st["sets"] if x["id"] != data.get("id")]
                write_json(app.sets_path, st)
                return self.json(200, {"sets": st["sets"]})
            if path == "/api/similar":
                try:
                    app.reload_if_changed()
                    # ("ignored" sent by a page is not taken: the server's list is the one kept; see /api/ignored)
                    if "params" in data:
                        app.params = {**DEFAULT_PARAMS, **app.params, **(data.get("params") or {})}
                    F = app.features()
                    by_id = {m["id"]: m for m in app.markers}
                    fl = text_filter(data.get("filter", ""))
                    ps = app.perf_set_members(data.get("perf_set"))
                    allowed = None
                    scope = str(data.get("scope") or "all")
                    sinfo = app.scene_info() if fl else {}
                    pal = app.perf_aliases() if fl else {}
                    wtx = app.watch_text("m") if fl else {}
                    rated_only = bool(data.get("rated_only"))
                    unrated_only = bool(data.get("unrated_only"))
                    if fl or ps is not None or rated_only or unrated_only:   # text filter AND performer set AND rated / unrated only
                        allowed = {m["id"] for m in app.markers
                                   if (not fl or fl(marker_hay(m, app.eff_perfs(m), scope, sinfo.get(str(m["scene_id"])), pal, wtx.get(m["id"]))))
                                   and (ps is None or any(x["id"] in ps for x in app.eff_perfs(m)))
                                   and (not rated_only or app.meta.get(m["id"], {}).get("rating") is not None)
                                   and (not unrated_only or app.meta.get(m["id"], {}).get("rating") is None)}
                    if not data.get("pos"):   # no members yet: every marker is a candidate (rated first, then newest)
                        neg = {str(x) for x in data.get("neg", [])}
                        hid = app.hidden()
                        ms = [m for m in app.markers if not m.get("deleted") and m["id"] not in neg and m["id"] not in hid
                              and (allowed is None or m["id"] in allowed)]
                        rt = lambda m: app.meta.get(m["id"], {}).get("rating")
                        ms.sort(key=lambda m: (rt(m) is None, -(rt(m) or 0), -int(m["id"]) if str(m["id"]).isdigit() else 0))
                        return self.json(200, {"results": [{"id": m["id"], "score": None} for m in ms[:int(data.get("k", 60))]],
                                               "all": True, "total": len(ms)})
                    res = similar(F, by_id, [str(x) for x in data.get("pos", [])],
                                  [str(x) for x in data.get("neg", [])],
                                  k=int(data.get("k", 60)), mode=data.get("mode", "image"),
                                  hide_same_scene=bool(data.get("hide_same_scene", True)),
                                  match=data.get("match", "mean"), flip=bool(data.get("flip")),
                                  allowed=allowed, total=(tot := []))
                    return self.json(200, {"results": res, "total": tot[0] if tot else None})
                except Exception as e:
                    return self.json(500, {"error": str(e)})
            if path == "/api/neighbor_check":
                try:
                    app.reload_if_changed()
                    F = app.features()
                    by_id = {m["id"]: m for m in app.markers}
                    t = time.time()
                    res = neighbor_check(F, by_id, k=int(data.get("k", 10)))
                    res["sec"] = round(time.time() - t, 2)
                    return self.json(200, res)
                except Exception as e:
                    return self.json(500, {"error": str(e)})
            if path == "/api/fetch":
                if app.fetch.running():
                    return self.json(409, {"error": "Fetch is already running"})
                try:
                    app.fetch.start(app, data)
                    return self.json(200, app.fetch.status())
                except Exception as e:
                    return self.json(500, {"error": str(e)})
            if path == "/api/fetch/stop":
                if app.fetch.running():
                    app.fetch.proc.terminate()
                return self.json(200, {"ok": True})
            if path == "/api/plinks":
                out = []
                for x in (data.get("links") or [])[:20]:
                    name, url = str(x.get("name") or "").strip()[:40], str(x.get("url") or "").strip()[:2000]
                    url = re.sub(r"%7Bname%7D", "{name}", url, flags=re.I)   # a browser may have encoded the braces
                    enc = str(x.get("enc") or "utf-8")
                    if not name and not url:
                        continue
                    if not url.startswith(("http://", "https://")) or "{name}" not in url:
                        return self.json(400, {"error": f"“{name or url[:30]}”: the address must start with http:// or https:// and contain {{name}} where the name goes"})
                    if enc not in PLINK_ENC:
                        enc = "utf-8"
                    out.append({"name": name or url.split("/")[2], "url": url, "enc": enc})
                write_json(app.cache.root / "plinks.json", out)
                return self.json(200, {"links": out, "encodings": PLINK_ENC})
            if path == "/api/update/opts":
                import updater
                try:
                    return self.json(200, updater.set_opts(app.cache.root, auto=data.get("auto"), channel=data.get("channel"),
                                                           dev_repo=data.get("dev_repo"), token=data.get("token")))
                except ValueError as e:
                    return self.json(400, {"error": str(e)})
            if path == "/api/update/apply":
                import updater
                if str(updater.state.get("phase", "")).startswith(("Checking", "Downloading", "Installing")):
                    return self.json(409, {"error": "An update is already running"})
                def busy():
                    if app.fetch.running():
                        return "Wait for Update from Stash to finish first"
                    if app.sprite_job.running():
                        return "Wait for the sprite search preparation to finish first"
                    return None
                def run():
                    try:
                        updater.apply(HERE, disk_version(), log=log, busy=busy, cache_root=app.cache.root)
                    except Exception as e:
                        log(f"[update] failed: {e}")
                updater.state.update(phase="Checking", error="", done=None)
                threading.Thread(target=run, daemon=True).start()
                return self.json(200, {"ok": True})
            if path == "/api/restart":
                if os.environ.get("MC_LOOP") != "1":
                    return self.json(400, {"error": "Start the server with serve (.bat on Windows, .command on Mac, .sh on Linux) to use restart"})
                if app.fetch.running():
                    return self.json(409, {"error": "Wait for fetch to finish first"})
                log("Restarting from the UI…")
                threading.Timer(0.5, lambda: os._exit(3)).start()   # the serve script sees exit code 3 and starts again
                return self.json(200, {"ok": True})
            if path == "/api/reload":
                app.reload()
                return self.json(200, {"ok": True})
            self.json(404, {"error": "not found"})

    return H


def lan_ip():
    """This PC's LAN IP (no traffic is actually sent)"""
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def cmd_backup(args):
    import backup as bk
    p = bk.make(Path(args.cache_dir), HERE, VERSION, full=args.full)
    log(f"Backup saved: {p} ({p.stat().st_size / 1e6:.1f} MB)")


def cmd_restore(args):
    import backup as bk
    res = bk.restore(Path(args.zip), Path(args.cache_dir), HERE)
    log(f"Restored {res['restored']} files (backup made {res['created']}, version {res['from_version']}).")
    if res["kept"]:
        log(f"The files it replaced are in {res['kept']}")


def cmd_serve(args):
    import firstrun
    firstrun.write_location(args.port)   # for the Stash plugin's "Start Marker Clusters"
    if firstrun.needs_setup(args.cache_dir):   # nothing imported yet: the setup page instead of the program
        return firstrun.serve_setup(args, FetchJob, VERSION, log)
    ip = lan_ip() if args.host in ("0.0.0.0", "") else None
    if args.host in ("0.0.0.0", "") and not args.stash_public_url:
        # if Stash is on the same PC, the phone must open it by the PC's IP, not localhost
        p = urlparse(args.stash_url)
        if p.hostname in ("localhost", "127.0.0.1", ip):
            if ip:
                args.stash_public_url = f"{p.scheme}://{ip}:{p.port or 9999}"
            args.stash_public_auto = True   # only a fallback: see App.stash_public
    app = App(args)
    import updater
    updater.start_auto(app.cache.root, disk_version, log=log)   # a minute after start, then daily (Settings -> Updates)
    from automate import Auto
    app.auto = Auto(app)
    from visage import Visage
    app.visage = Visage(app)
    from mcprev import MCPreviews
    app.mcprev = MCPreviews(app)
    app.tagq()   # tag edits held when the server stopped are written now
    app.perf_refresh()
    app.dud_sync([k for k in app.losses()["n"] if app.is_dud(k)])   # duds' videos (if any are left) go
    try:
        import backup as bk
        try:
            app.bk_dir().mkdir(parents=True, exist_ok=True)
            bdir = app.bk_dir()
        except OSError as e:   # the chosen folder isn't there (e.g. a drive not connected): use the program's own
            log(f"Backup folder {app.bk_dir()} is not available ({e}); using {HERE / 'backups'}")
            bdir = HERE / "backups"
        p = bk.auto_backup(app.cache.root, HERE, VERSION, out_dir=bdir)
        if p:
            log(f"Backup of your data: {p}")
    except Exception as e:
        log(f"Automatic backup failed: {e}")
    if not app.markers:
        log("markers.json not found. Run `python marker_cluster.py fetch` first")
        sys.exit(1)
    n_del = sum(1 for m in app.markers if m.get("deleted"))
    log(f"Marker Clusters {VERSION}")
    log(f"Model: {app.cache.model} / {app.cache.pretrained}")
    log(f"{len(app.markers)} markers ({n_del} deleted in Stash) / {len(app.emb_ids)} embeddings"
        f" (clustering uses the embedded ones) / {len(app.flips[0])} flipped / {len(app.ignored)} ignored tags")
    if len(app.emb_ids) < len(app.markers) * 0.9:
        log("  Note: only some markers have embeddings. Run the fetch script (or Fetch from Stash in Settings) to use them all (the server reloads them on Re-cluster)")
    import socket as _sock

    class Server(ThreadingHTTPServer):
        # On Windows, SO_REUSEADDR lets a second program take the same port, and requests then go to
        # whichever is more specific (an old copy on 127.0.0.1 gets the Stash plugin's notices).
        # Use the port exclusively there, so a second copy fails to start instead.
        allow_reuse_address = os.name != "nt"

        def server_bind(self):
            if os.name == "nt" and hasattr(_sock, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(_sock.SOL_SOCKET, _sock.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    def who_answers():
        """What already answers on this port: a description, or None when nothing does"""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(f"http://127.0.0.1:{args.port}/", timeout=2) as r:
                hdr, body = r.headers, r.read(4000)
        except urllib.error.HTTPError as e:
            hdr, body = e.headers, b""
        except Exception:
            return None
        if hdr.get("X-Marker-Clusters"):
            return f"Marker Clusters {hdr.get('X-Marker-Clusters')}"
        if b"Marker Clusters" in body:
            return "an older Marker Clusters (before 1.14.1)"
        return "another program" + (f" (Server: {hdr.get('Server')})" if hdr.get("Server") else "")

    handler = make_handler(app)
    srv, t0 = None, time.time()
    while srv is None:
        try:
            srv = Server((args.host, args.port), handler)
        except OSError as e:
            other = who_answers()
            if other or time.time() - t0 > 60:   # right after a restart Windows may hold the port for a moment
                log(f"Cannot use port {args.port}: {other or 'another program'} is using it ({e}).")
                if os.name == "nt":
                    log(f"  To find it: run  netstat -ano | findstr :{args.port}  and look up the number at the end "
                        f"(PID) in Task Manager → Details. End it, or set MC_PORT in settings.bat to use another port.")
                else:
                    log(f"  To find it: lsof -i :{args.port}. Or set MC_PORT in settings.sh to use another port.")
                sys.exit(1)
            time.sleep(2)
    log(f"Open on this PC:  http://127.0.0.1:{args.port}")
    if ip:
        log(f"Open on phone:    http://{ip}:{args.port}   (same network or Tailscale, in the phone browser)")
    log("Press Ctrl+C in this window to stop")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main():
    ap = argparse.ArgumentParser(description="Cluster Stash markers by image + tags")
    ap.add_argument("--stash-url", default=os.environ.get("STASH_URL", "http://localhost:9999"))
    ap.add_argument("--api-key", default=os.environ.get("STASH_API_KEY"))
    ap.add_argument("--cache-dir", default=str(HERE / "cache"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="get markers and build embeddings (changes only)")
    f.add_argument("--model", default="ViT-B-32")
    f.add_argument("--pretrained", default="laion2b_s34b_b79k")
    f.add_argument("--positions", default="0,0.15",
                   help="which webp frames to use (fractions from the start, comma-separated). The frame embeddings are averaged")
    f.add_argument("--batch", type=int, default=32)
    f.add_argument("--workers", type=int, default=8, help="parallel downloads")
    f.add_argument("--device", default="auto", help="auto / cpu / cuda / mps")
    f.add_argument("--limit", type=int, default=0, help="process only the first N (for a test)")
    f.add_argument("--skip-failed", action="store_true", help="don't retry markers that failed last time")
    f.add_argument("--flips", action="store_true",
                   help="also build mirror / vertical flip / 180° vectors (for Flip-invariant; automatic after the first run)")
    f.add_argument("--redo-blank", action="store_true",
                   help="re-fetch markers judged blank (after generating previews in Stash)")
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("serve", help="start the UI")
    s.add_argument("--host", default="127.0.0.1", help="0.0.0.0 to view from a phone")
    s.add_argument("--port", type=int, default=int(os.environ.get("MC_PORT") or 8766))
    s.add_argument("--any-source", action="store_true",
                   help="accept connections from any address (by default only this PC, the local network and Tailscale)")
    s.add_argument("--stash-public-url", default=os.environ.get("STASH_PUBLIC_URL"),
                   help="Stash URL used when opening Stash from the UI (the PC's LAN IP when viewing from a phone)")
    s.set_defaults(func=cmd_serve)

    bkp = sub.add_parser("backup", help="save your data (and settings) to a zip in the backups folder")
    bkp.add_argument("--full", action="store_true", help="also vectors, thumbnails and markers (large)")
    bkp.set_defaults(func=cmd_backup)
    rst = sub.add_parser("restore", help="put a backup zip back (stop the server first)")
    rst.add_argument("zip")
    rst.set_defaults(func=cmd_restore)

    args = ap.parse_args()
    import firstrun
    if "--stash-url" not in sys.argv and "--api-key" not in sys.argv:
        firstrun.apply(args)   # the setup page's Stash address and key, when saved
    else:
        args.conn_from = "command line"
    args.func(args)


if __name__ == "__main__":
    main()
