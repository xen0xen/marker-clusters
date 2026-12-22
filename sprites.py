#!/usr/bin/env python3
"""
Vectorize scene sprites (the thumbnail grid Stash generates), to search for timestamps

    python sprites.py scenes                       # get the scene list from Stash (seconds)
    python sprites.py build --ids-file queue.json  # vectorize only the chosen scenes (skips done ones)

- Each frame's time is read from the VTT generated with the sprite, so scenes with different settings work
- Vectors per model in cache/sprites/<model>/v/<scene ID>.npz (seconds and float16 vectors)
- For searching, all scenes are also kept in one file (pack_v.bin / pack_t.bin / pack.json), so loading reads one
  file instead of thousands. It is a copy made from v/: new scenes are added at its end, a scene vectorized again
  makes it written anew, and it is rebuilt from v/ whenever it does not match.
- Uses the same image model as the markers (needed to compare with clusters)
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import marker_cluster as mc  # noqa: E402
from marker_cluster import Stash, FileLock, read_json, write_json, replace_file, log, model_key  # noqa: E402

FIELDS_FULL = "id title code date created_at updated_at play_count last_played_at o_counter rating100 organized"
FIELDS_BASIC = "id title code date created_at updated_at o_counter rating100 organized"
SCENE_QUERY = """
query($filter: FindFilterType) { findScenes(filter: $filter) { count scenes {
  %FIELDS%
  files { duration path }
  paths { screenshot sprite vtt }
  scene_markers { id }
  studio { name }
  performers { id name }
  tags { id name }
} } }
"""
DEFAULT_SPEED = 35.0   # frames per second (a guess until measured)


def root(cache_dir) -> Path:
    d = Path(cache_dir) / "sprites"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_dir(cache_dir, model, pretrained) -> Path:
    d = root(cache_dir) / model_key(model, pretrained)
    (d / "v").mkdir(parents=True, exist_ok=True)
    return d


def path_only(url):
    from urllib.parse import urlparse
    p = urlparse(url or "")
    return p.path + (("?" + p.query) if p.query else "")


def fetch_scenes(stash: Stash):
    """Play count / last played exist only in newer Stash, so retry with the basic fields if missing"""
    try:
        scenes = stash.find_all(SCENE_QUERY.replace("%FIELDS%", FIELDS_FULL), "findScenes", "scenes")
        has_play = True
    except RuntimeError as e:
        if "play_count" not in str(e) and "last_played_at" not in str(e):
            raise
        scenes = stash.find_all(SCENE_QUERY.replace("%FIELDS%", FIELDS_BASIC), "findScenes", "scenes")
        has_play = False
    out = []
    for s in scenes:
        files = s.get("files") or []
        paths = s.get("paths") or {}
        out.append({
            "id": str(s["id"]), "title": s.get("title") or "", "date": s.get("date") or "",
            "code": s.get("code") or "", "updated": (s.get("updated_at") or "")[:19],
            "added": (s.get("created_at") or "")[:19], "plays": s.get("play_count"),
            "last": (s.get("last_played_at") or "")[:19] or None,
            "o": s.get("o_counter") or 0, "rating": s.get("rating100"), "organized": bool(s.get("organized")),
            "dur": float(files[0].get("duration") or 0) if files else 0.0,
            "markers": len(s.get("scene_markers") or []),
            "studio": (s.get("studio") or {}).get("name", ""),
            "performers": [p["name"] for p in s.get("performers") or []],
            "pids": [str(p["id"]) for p in s.get("performers") or []],
            "tags": [t["name"] for t in s.get("tags") or []],
            "tids": [str(t["id"]) for t in s.get("tags") or []],
            "shot": path_only(paths.get("screenshot")),
            "sprite": path_only(paths.get("sprite")), "vtt": path_only(paths.get("vtt")),
            "file": os.path.basename(files[0].get("path", "")) if files and files[0].get("path") else "",
        })
    return out, has_play


def cmd_scenes(args):
    t = time.time()
    scenes, has_play = fetch_scenes(Stash(args.stash_url, args.api_key))
    old = read_json(root(args.cache_dir) / "scenes.json", {}).get("scenes", [])
    try:   # Gone (when on): note the scenes that disappeared, from the list before this update
        import gone
        gone.record_scenes(args.cache_dir, old, scenes, log=log)
    except Exception as e:
        log(f"Gone: could not note deleted scenes ({e})")
    write_json(root(args.cache_dir) / "scenes.json", {"scenes": scenes, "has_play": has_play,
                                                      "fetched": time.strftime("%Y-%m-%d %H:%M:%S")})
    log(f"Got {len(scenes)} scenes ({time.time() - t:.1f}s)" + ("" if has_play else " Note: this Stash has no play count / last played"))
    prune_deleted(args.cache_dir, {str(x["id"]) for x in scenes})


def prune_deleted(cache_dir, alive):
    """Scenes deleted in Stash: their sprite vectors go (every image model). A video that is gone can't be played, and
    its frames have no picture here, so they are of no use. Safety: nothing is removed while vectorizing runs, when
    the scene list is empty, or when more than a third of the vectorized scenes would go at once (a Stash library
    that is not reachable for a while, say); those are only left out of search results."""
    if not alive:
        return
    r = root(cache_dir)
    lock = FileLock(r / "build.lock")
    if not lock.acquire():
        return
    try:
        for d in sorted(p for p in r.iterdir() if p.is_dir() and (p / "index.json").exists()):
            index = read_json(d / "index.json", {})
            gone = [sid for sid in index if sid not in alive]
            if not gone:
                continue
            done = sum(1 for v in index.values() if not v.get("missing"))
            if len(gone) > max(20, done // 3):
                log(f"Sprites ({d.name}): {len(gone)} vectorized scenes are not in Stash's scene list; kept (too many to remove"
                    " at once), only left out of search")
                continue
            for sid in gone:
                index.pop(sid, None)
                try:   # Gone (when on): a few numbers of what it looked like, before the vectors go
                    import gone as gone_mod
                    f = d / "v" / f"{sid}.npz"
                    if f.exists() and d.name == model_dir(cache_dir, "ViT-B-32", "laion2b_s34b_b79k").name:
                        with np.load(f) as z:
                            gone_mod.keep_summary(cache_dir, sid, z["v"])
                except Exception:
                    pass
                try:
                    (d / "v" / f"{sid}.npz").unlink()
                except OSError:
                    pass
            write_json(d / "index.json", index)
            log(f"Sprites ({d.name}): removed the vectors of {len(gone)} scenes deleted in Stash")
    finally:
        lock.release()


# ───────────────────────────── VTT ─────────────────────────────

_TIME = re.compile(r"(?:(\d+):)?(\d+):(\d+)(?:[.,](\d+))?")


def _sec(t):
    m = _TIME.fullmatch(t.strip())
    if not m:
        raise ValueError(t)
    h, mi, s, frac = m.groups()
    return int(h or 0) * 3600 + int(mi) * 60 + int(s) + (float("0." + frac) if frac else 0.0)


def parse_vtt(text):
    """[(start sec, end sec, x, y, w, h)]"""
    cues, lines = [], [l.strip() for l in text.splitlines()]
    for i, l in enumerate(lines):
        if "-->" in l and i + 1 < len(lines):
            a, b = [x.strip().split(" ")[0] for x in l.split("-->")]
            m = re.search(r"#xywh=(\d+),(\d+),(\d+),(\d+)", lines[i + 1])
            if m:
                cues.append((_sec(a), _sec(b), *[int(x) for x in m.groups()]))
    return cues


def sprite_file_name(vtt_text):
    """The sprite image's file name as the VTT names it (Stash writes "<hash>_sprite.jpg#xywh=..."), or None."""
    for l in vtt_text.splitlines():
        if "#xywh=" in l:
            name = l.strip().split("#", 1)[0].replace("\\", "/").rsplit("/", 1)[-1]
            return name if re.fullmatch(r"[A-Za-z0-9_.-]+\.(jpg|jpeg|png|webp)", name, re.I) else None
    return None


def url_file_name(url):
    """Older Stash serves the sprite at /scene/<hash>_sprite.jpg: the same name as the file"""
    name = (url or "").split("?", 1)[0].rsplit("/", 1)[-1]
    return name if re.fullmatch(r"[A-Za-z0-9_.-]+_sprite\.jpg", name) else None


def generated_dir(stash, setting=None):
    """Stash's generated folder when this PC can read it (Stash on the same machine), else None.
    setting: a folder (Stash in Docker: the host side of the mapping), "off", or empty = ask Stash."""
    setting = (setting or "").strip()
    if setting.lower() == "off":
        return None
    path, base = setting, ""
    if not path:
        try:
            g = stash.gql("query { configuration { general { generatedPath configFilePath } } }") \
                .get("configuration", {}).get("general", {})
            path, base = g.get("generatedPath") or "", g.get("configFilePath") or ""
        except Exception:
            return None
    if not path:
        return None
    p = Path(path).expanduser()
    if not p.is_absolute() and base:   # a relative setting is relative to Stash's config folder
        p = Path(base).expanduser().parent / p
    p = p / "vtt"
    return p if p.is_absolute() and p.is_dir() else None


# ───────────────────────────── Vectorizing ─────────────────────────────

def cmd_build(args):
    from PIL import Image
    r = root(args.cache_dir)
    lock = FileLock(r / "build.lock")
    if not lock.acquire():
        log("Another sprite vectorizing run is in progress. Run again after it finishes.")
        sys.exit(2)
    d = model_dir(args.cache_dir, args.model, args.pretrained)
    idx_path = d / "index.json"
    index = read_json(idx_path, {})
    scenes = {s["id"]: s for s in read_json(r / "scenes.json", {}).get("scenes", [])}
    ids = [str(x) for x in json.loads(Path(args.ids_file).read_text(encoding="utf-8"))]
    stash = Stash(args.stash_url, args.api_key)
    log(f"Model: {args.model} / {args.pretrained} · {len(ids)} scenes")

    embedder = None  # load CLIP only if a scene actually needs new vectors
    t_all, frames_total, t_embed = time.time(), 0, 0.0
    skipped = missing = kept = 0
    st = {"download": 0.0, "read": 0.0, "decode": 0.0, "preprocess": 0.0, "model": 0.0, "save": 0.0, "load_model": 0.0}   # seconds by stage
    mb = 0.0
    gen = generated_dir(stash, getattr(args, "generated", None))
    n_local = n_http = 0
    if gen:
        log(f"Sprite images are read from Stash's folder {gen} (Stash on this PC); over the network only when a file is not there")

    def sprite_bytes(s, vtt_text):
        """The sprite image: from Stash's generated folder when it is there, else over HTTP"""
        nonlocal mb, n_local, n_http
        name = (sprite_file_name(vtt_text) or url_file_name(s.get("sprite"))) if gen else None
        if name:
            f = gen / name
            t0 = time.time()
            try:
                data = f.read_bytes() if f.is_file() else None
            except OSError:
                data = None
            st["read"] += time.time() - t0
            if data:
                n_local += 1; mb += len(data) / 1e6
                return data, None
        n_http += 1
        return fetch(s["sprite"])
    batch = args.batch
    dirty = False

    def fetch(url):
        """(bytes, None) / (None, "absent": Stash has none) / (None, "error": no answer, try again later)"""
        nonlocal mb
        t0 = time.time()
        data, why = stash.get_bytes_why(url)
        st["download"] += time.time() - t0
        mb += len(data or b"") / 1e6
        return data, why

    def has_vectors(sid):
        cur = index.get(sid)
        return bool(cur and not cur.get("missing") and (d / "v" / f"{sid}.npz").exists())

    def no_sprite(sid, why, err=None):
        """Nothing usable this time. A scene that already has vectors keeps them (a network error, or sprites being
        made again in Stash, must not take a good scene out of search); one without is marked missing."""
        nonlocal missing, kept, dirty
        if has_vectors(sid):
            kept += 1
            log(f"  ~ {sid} kept its vectors ({err or why})")
            return
        dirty = True
        index[sid] = {"missing": True, "t": time.strftime("%Y-%m-%d %H:%M:%S"), **({"error": str(err)[:200]} if err else {})}
        missing += 1
        if err:
            log(f"  ! {sid} {err}")

    def embed_all(crops):
        """CLIP vectors of every crop; out of GPU memory: the batch is halved and the scene tried again"""
        nonlocal batch
        while True:
            try:
                out = []
                for b in range(0, len(crops), batch):
                    out.append(embedder.embed(crops[b:b + batch], timing=st))
                return np.concatenate(out)
            except RuntimeError as e:
                if "out of memory" not in str(e).lower() or batch <= 4:
                    raise
                batch //= 2
                try:
                    embedder.torch.cuda.empty_cache()
                except Exception:
                    pass
                log(f"  GPU memory full: batch {batch} from now on")

    class Fatal(Exception):
        """A failure no scene can get past (the model, the GPU, the disk): the whole run stops"""

    def fatal_of(e):
        """None for a failure of this scene only; else why the whole run has to stop"""
        msg = str(e)
        if isinstance(e, MemoryError):
            return "out of memory (RAM)"
        if isinstance(e, OSError) and (getattr(e, "errno", None) == 28 or "No space left" in msg):
            return "the disk is full"
        if isinstance(e, RuntimeError) and "out of memory" not in msg.lower() and \
                any(k in msg for k in ("CUDA error", "CUDA driver", "cuDNN", "CUBLAS", "device-side assert", "no kernel image")):
            return "the GPU failed: " + msg[:160]
        return None

    same_err, last_err = 0, None   # the same error scene after scene also stops the run
    stop = Path(args.stop_file) if getattr(args, "stop_file", None) else None
    if stop and stop.exists():
        stop.unlink()
    for n, sid in enumerate(ids, 1):
        if stop and stop.exists():   # the background schedule asks to stop (its time is over): between scenes
            stop.unlink()
            log(f"Paused after {n - 1} of {len(ids)} scenes (the background schedule's time is over)")
            ids = ids[:n - 1]   # the summary below counts what was done
            break
        s = scenes.get(sid)
        if not s:
            continue
        vtt, why = fetch(s["vtt"]) if s.get("vtt") else (None, "absent")
        if vtt is None:
            no_sprite(sid, why, "no answer from Stash (try again later)" if why == "error" else None)
        else:
            h = hashlib.sha1(vtt).hexdigest()
            cur = index.get(sid)
            if not args.force and cur and cur.get("vtt") == h and (d / "v" / f"{sid}.npz").exists():
                skipped += 1   # done (sprite unchanged)
            else:
                try:
                    cues = parse_vtt(vtt.decode("utf-8", "replace"))
                    if not cues:
                        no_sprite(sid, "absent", "VTT has no frames")
                        continue
                    data, why = sprite_bytes(s, vtt.decode("utf-8", "replace"))
                    if data is None:
                        no_sprite(sid, why, "no answer from Stash (try again later)" if why == "error" else "sprite image missing")
                        continue
                    t = time.time()
                    sheet = Image.open(io.BytesIO(data)).convert("RGB")
                    crops = [sheet.crop((x, y, x + w, y + hh)) for _, _, x, y, w, hh in cues]
                    st["decode"] += time.time() - t
                    t = time.time()
                    if embedder is None:
                        try:
                            if getattr(args, "threads", 0):   # Settings → Sprite vectorizing → CPU cores
                                import torch
                                torch.set_num_threads(int(args.threads))
                            embedder = mc.Embedder(args.model, args.pretrained, args.device)
                        except Exception as e:   # no scene can be done without it
                            raise Fatal(f"the image model could not be loaded: {e}")
                        st["load_model"] += time.time() - t
                        t = time.time()
                    E = embed_all(crops)
                    t_embed += time.time() - t
                    frames_total += len(crops)
                    t = time.time()
                    tmp = d / "v" / f"{sid}.tmp.npz"
                    np.savez(tmp, t=np.array([c[0] for c in cues], np.float32), v=E.astype(np.float16))
                    replace_file(tmp, d / "v" / f"{sid}.npz")
                    st["save"] += time.time() - t
                    dirty = True
                    index[sid] = {"vtt": h, "n": len(cues), "t": time.strftime("%Y-%m-%d %H:%M:%S")}
                    same_err, last_err = 0, None
                except Fatal as e:
                    write_json(idx_path, index)
                    log(f"[ERROR] Stopped: {e}. Scenes done so far are kept.")
                    raise SystemExit(2)
                except Exception as e:
                    why = fatal_of(e)
                    if why:
                        write_json(idx_path, index)
                        log(f"[ERROR] Stopped: {why}. Scenes done so far are kept.")
                        raise SystemExit(2)
                    no_sprite(sid, "error", e)
                    key = f"{type(e).__name__}: {str(e)[:120]}"
                    same_err = same_err + 1 if key == last_err else 1
                    last_err = key
                    if same_err >= 8:
                        write_json(idx_path, index)
                        log(f"[ERROR] Stopped: the same error in 8 scenes in a row ({key}). Scenes done so far are kept.")
                        raise SystemExit(2)
        if n % 5 == 0 or n == len(ids):
            if dirty:
                write_json(idx_path, index)
                dirty = False
            el = time.time() - t_all
            log(f"  {n}/{len(ids)}  elapsed {el:.0f}s  eta {el / n * (len(ids) - n):.0f}s  ({frames_total} frames)")
    if dirty or not idx_path.exists():
        write_json(idx_path, index)
    wall = time.time() - t_all
    if frames_total and t_embed > 0:
        speed = frames_total / max(wall, 1e-6)   # wall time including downloads
        sp = read_json(d / "speed.json", {})
        old = sp.get("img_per_s")
        sp["img_per_s"] = round(speed if not old else old * 0.5 + speed * 0.5, 2)
        sp["stages"] = {"frames": frames_total, "wall": round(wall, 1), "mb": round(mb, 1), "batch": batch,
                        "device": getattr(embedder, "device", None), **{k: round(v, 1) for k, v in st.items()}}
        write_json(d / "speed.json", sp)
        log(f"Speed: {speed:.1f} frames per second (including downloads)")
        other = max(0.0, wall - sum(st.values()))
        parts = [("download", st["download"]), ("read from Stash's folder", st["read"]), ("decode + crop", st["decode"]), ("preprocess", st["preprocess"]),
                 ("model", st["model"]), ("save", st["save"]), ("loading the model", st["load_model"]), ("other", other)]
        log("Time by stage: " + " · ".join(f"{k} {v:.0f}s ({100 * v / wall:.0f}%)" for k, v in parts if v >= 0.05)
            + f" · {mb:.0f} MB downloaded · batch {batch} on {getattr(embedder, 'device', '?')}")
    log(f"Done: {len(ids)} scenes (skipped as done {skipped}, no sprite / failed {missing}"
        + (f", kept old vectors {kept}" if kept else "") + f", {frames_total} new frames) {wall:.0f}s"
        + (f" · sprite images from Stash's folder {n_local}, over the network {n_http}" if gen else ""))


# ───────────────────────────── Search ─────────────────────────────

PACK_VER = 1


def _pack_sig(info):
    """What a scene's vectors were made from: when it changes, its rows in the pack are replaced"""
    return f'{info.get("vtt", "")}:{info.get("n", "")}:{info.get("t", "")}'


def load_pack(d: Path, entries):
    """All scenes' frames from the one-file pack, brought up to date with v/ first.
    entries: [(sid, index info, npz path)] of the scenes that have vectors. Returns (scene ids, V, t, counts)."""
    pv, pt, pj = d / "pack_v.bin", d / "pack_t.bin", d / "pack.json"
    want = {sid: _pack_sig(info) for sid, info, _ in entries}
    path_of = {sid: f for sid, _, f in entries}
    meta = read_json(pj, None)
    rows = []
    if meta and meta.get("ver") == PACK_VER and meta.get("dim"):
        dim = int(meta["dim"])
        rows = [tuple(x) for x in meta.get("scenes") or []]   # (sid, sig, n), in row order
        total = sum(int(n) for _, _, n in rows)
        try:   # the files must hold at least what pack.json lists (more = an append that was cut short)
            if pv.stat().st_size < total * dim * 2 or pt.stat().st_size < total * 4:
                rows = []
        except OSError:
            rows = []
    else:
        dim = None
    def read_scene(sid):
        with np.load(path_of[sid]) as z:
            v, t = z["v"], z["t"]
        return np.ascontiguousarray(v, dtype=np.float16), np.ascontiguousarray(t, dtype=np.float32)
    keep = [r for r in rows if want.get(r[0]) == r[1]]
    have = {r[0] for r in keep}
    new = [sid for sid, _, _ in entries if sid not in have]
    if len(keep) != len(rows) or not rows:   # scenes dropped or made again (or no pack yet): write it anew
        old_total = sum(int(n) for _, _, n in rows)
        if rows and keep:
            V0 = np.fromfile(pv, dtype=np.float16, count=old_total * dim).reshape(old_total, dim)
            T0 = np.fromfile(pt, dtype=np.float32, count=old_total)
            starts, o = {}, 0
            for sid, _, n in rows:
                starts[sid] = (o, int(n)); o += int(n)
        tmpv, tmpt = d / "pack_v.bin.tmp", d / "pack_t.bin.tmp"
        out_rows = []
        with open(tmpv, "wb") as fv, open(tmpt, "wb") as ft:
            for sid, sig, n in keep:
                a, m = starts[sid]
                fv.write(V0[a:a + m].tobytes()); ft.write(T0[a:a + m].tobytes()); out_rows.append([sid, sig, m])
            for sid in new:
                v, t = read_scene(sid)
                if dim is None and v.ndim == 2:
                    dim = v.shape[1]
                if not len(t) or v.shape != (len(t), dim):
                    continue
                fv.write(v.tobytes()); ft.write(t.tobytes()); out_rows.append([sid, want[sid], len(t)])
        replace_file(tmpv, pv); replace_file(tmpt, pt)
        write_json(pj, {"ver": PACK_VER, "dim": dim, "scenes": out_rows})
        rows = [tuple(x) for x in out_rows]
        if rows and keep:
            del V0, T0
    elif new:   # only new scenes: added at the end
        total = sum(int(n) for _, _, n in rows)
        with open(pv, "r+b") as fv, open(pt, "r+b") as ft:
            fv.truncate(total * dim * 2); ft.truncate(total * 4)   # drop what an earlier cut-short append left
            fv.seek(0, 2); ft.seek(0, 2)
            for sid in new:
                v, t = read_scene(sid)
                if not len(t) or v.shape != (len(t), dim):
                    continue
                fv.write(v.tobytes()); ft.write(t.tobytes()); rows.append((sid, want[sid], len(t)))
        write_json(pj, {"ver": PACK_VER, "dim": dim, "scenes": [list(r) for r in rows]})
    total = sum(int(n) for _, _, n in rows)
    if not total:
        return [], np.zeros((0, dim or 1), np.float16), np.zeros(0, np.float32), []
    V = np.fromfile(pv, dtype=np.float16, count=total * dim).reshape(total, dim)
    T = np.fromfile(pt, dtype=np.float32, count=total)
    return [r[0] for r in rows], V, T, [int(r[2]) for r in rows]


class SpriteIndex:
    """Holds all vectorized frames (as float16; converted to float32 only for computing)"""
    def __init__(self, cache_dir, model, pretrained):
        d = model_dir(cache_dir, model, pretrained)
        self.index_path = d / "index.json"
        index = read_json(self.index_path, {})
        self.mtime = self.index_path.stat().st_mtime if self.index_path.exists() else 0
        self.scene_ids = []
        entries = [(sid, info, d / "v" / f"{sid}.npz") for sid, info in index.items()
                   if not info.get("missing") and (d / "v" / f"{sid}.npz").exists()]
        self.sig = {sid: _pack_sig(info) for sid, info, _ in entries}   # what each scene's vectors were made from (derived caches check it)
        try:   # the one-file pack (falls back to reading v/ scene by scene below)
            sids, V, T, counts = load_pack(d, entries)
            self.scene_ids, self.V, self.t = sids, V, T
            self.scene = np.repeat(np.arange(len(sids), dtype=np.int32), counts) if sids else np.zeros(0, np.int32)
            self._bounds = np.r_[0, np.cumsum(counts)].astype(np.int64) if sids else np.array([0], np.int64)
            self.frame = (np.arange(len(T), dtype=np.int32) - np.repeat(self._bounds[:-1], counts).astype(np.int32)) \
                if sids else np.zeros(0, np.int32)
            self.packed = True
            return
        except Exception as e:
            log(f"Sprite pack not used ({e}); reading scene by scene")
            for key in ("V", "t", "scene", "frame", "_bounds"):
                self.__dict__.pop(key, None)
            self.scene_ids = []
        self.packed = False
        # Current index.json already has frame counts. Allocate once and copy one scene at a time.
        # Legacy/inconsistent counts fall back to the original loader, not a network rebuild.
        if entries and all(isinstance(info.get("n"), int) and info["n"] > 0 for _, info, _ in entries):
            total = sum(info["n"] for _, info, _ in entries)
            try:
                with np.load(entries[0][2]) as z:
                    dim = z["v"].shape[1]
                self.V = np.empty((total, dim), np.float16)
                self.t = np.empty(total, np.float32)
                self.scene = np.empty(total, np.int32)
                self.frame = np.empty(total, np.int32)
                offset = 0
                bounds = [0]
                for k, (sid, info, f) in enumerate(entries):
                    with np.load(f) as z:
                        v, t = z["v"], z["t"]
                    n = info["n"]
                    if len(t) != n or v.shape != (n, dim) or v.dtype != np.float16 or t.dtype != np.float32:
                        raise ValueError("Sprite count mismatch")
                    end = offset + n
                    self.V[offset:end] = v; self.t[offset:end] = t
                    self.scene[offset:end] = k; self.frame[offset:end] = np.arange(n, dtype=np.int32)
                    self.scene_ids.append(sid); bounds.append(end); offset = end
                self._bounds = np.asarray(bounds, dtype=np.int64)
                return
            except ValueError:
                for key in ("V", "t", "scene", "frame"):
                    self.__dict__.pop(key, None)
                self.scene_ids = []
        vs, ts, sc, fn, bounds = [], [], [], [], [0]
        for sid, info, f in entries:
            with np.load(f) as z:
                v, t = z["v"], z["t"]
            if not len(t): continue
            k = len(self.scene_ids); self.scene_ids.append(sid)
            vs.append(v); ts.append(t); sc.append(np.full(len(t), k, np.int32))
            fn.append(np.arange(len(t), dtype=np.int32)); bounds.append(bounds[-1]+len(t))
        if vs:
            self.V = np.concatenate(vs); self.t = np.concatenate(ts)
            self.scene = np.concatenate(sc); self.frame = np.concatenate(fn)
        else:
            self.V = np.zeros((0, 1), np.float16)
            self.t = self.scene = self.frame = np.zeros(0)
        self._bounds = np.asarray(bounds, dtype=np.int64)

    def scene_bounds(self):
        if not hasattr(self, "_bounds"):
            self._bounds = (np.r_[0, np.flatnonzero(np.diff(self.scene)) + 1, len(self.V)]
                            if len(self.V) else np.array([0], dtype=np.int64))
        return self._bounds

    def score(self, Q, QF=None, N=None, NF=None, match="mean", neg_weight=0.5, chunk=20000, exclude_scenes=()):
        """Score eligible frames only, preserving old Average/Any and flip semantics.
        Convert a frame block to float32 once for both positive and negative comparisons.
        """
        def prepare(M, MF):
            if M is None or not len(M): return None
            if match != "max" and MF is None: return (M.mean(axis=0), 0, len(M))
            A = M if MF is None else np.concatenate([M[:, None, :], MF], axis=1).reshape(-1, M.shape[1])
            return A, 1 if MF is None else 4, len(M)
        def aggregate(V, prep):
            A, groups, count = prep
            if groups == 0: return V @ A
            val = np.full(len(V), -np.inf if match == "max" else 0, np.float32)
            for j in range(0, count, 64):
                S = V @ A[j*groups:min(j+64,count)*groups].T
                if groups != 1: S = S.reshape(len(V), -1, groups).max(axis=2)
                if match == "max": np.maximum(val, S.max(axis=1), out=val)
                else: val += S.sum(axis=1)
            return val if match == "max" else val / count
        pos, neg = prepare(Q, QF), prepare(N, NF)
        # No-flip Average: combine positive and negative centroids before the single matrix-vector product.
        if neg is not None and pos[1] == neg[1] == 0:
            pos = (pos[0]-neg_weight*neg[0], 0, pos[2]); neg = None
        out = np.full(len(self.V), -np.inf, np.float32)
        ex = set(exclude_scenes)
        bounds = self.scene_bounds()
        # Coalesce neighbouring eligible scenes: avoid thousands of tiny BLAS calls.
        spans = []
        for i, sid in enumerate(self.scene_ids):
            if sid in ex: continue
            lo, hi = int(bounds[i]), int(bounds[i+1])
            if spans and spans[-1][1] == lo: spans[-1] = (spans[-1][0], hi)
            else: spans.append((lo, hi))
        for lo, hi in spans:
            for i in range(lo, hi, chunk):
                end = min(i+chunk, hi); V = self.V[i:end].astype(np.float32)
                val = aggregate(V, pos)
                if neg is not None: val -= neg_weight * aggregate(V, neg)
                out[i:end] = val
        return out

    def segments(self, score, k=60, per_scene=3, exclude_scenes=(), pool=4000):
        """Collect high-scoring frames, merging adjacent frames of the same scene into one segment"""
        if not len(score):
            return []
        exs = set(exclude_scenes)
        ex = {i for i, sid in enumerate(self.scene_ids) if sid in exs}
        # Select only the top pool eligible rows in linear time, then sort those rows.
        # Deterministic tie policy: lower frame row first (the old quicksort order was unspecified).
        eligible = np.arange(len(score)) if not ex else np.flatnonzero(~np.isin(self.scene, list(ex)))
        if not len(eligible): return []
        vals = score[eligible]
        if len(vals) > pool:
            boundary = np.partition(vals, len(vals)-pool)[len(vals)-pool]
            above = np.flatnonzero(vals > boundary)
            ties = np.flatnonzero(vals == boundary)[:pool-len(above)]
            eligible = eligible[np.concatenate((above, ties))]
        order = eligible[np.lexsort((eligible, -score[eligible]))]
        picked = {}
        for i in order:
            s_i = int(self.scene[i])
            picked.setdefault(s_i, []).append(int(i))
        segs = []
        for s_i, rows in picked.items():
            rows.sort(key=lambda r: self.frame[r])
            cur = [rows[0]]
            for r in rows[1:]:
                if self.frame[r] == self.frame[cur[-1]] + 1:
                    cur.append(r)
                else:
                    segs.append((s_i, cur))
                    cur = [r]
            segs.append((s_i, cur))
        out = []
        for s_i, rows in segs:
            best = max(rows, key=lambda r: score[r])
            out.append({"scene_id": self.scene_ids[s_i], "score": round(float(score[best]), 3),
                        "t": float(self.t[best]), "start": float(self.t[rows[0]]), "end": float(self.t[rows[-1]]),
                        "frame": int(self.frame[best]), "frames": len(rows)})
        out.sort(key=lambda x: -x["score"])
        cnt, res = {}, []
        for x in out:
            if cnt.get(x["scene_id"], 0) >= per_scene:
                continue
            cnt[x["scene_id"]] = cnt.get(x["scene_id"], 0) + 1
            res.append(x)
            if len(res) >= k:
                break
        return res




def scene_results(index: "SpriteIndex", order, k=60, exclude_scenes=(), scores=None):
    """Without a cluster: one entry per scene (a middle frame), in the given order"""
    exs = set(exclude_scenes)
    bounds = index.scene_bounds()
    pos = {sid: k_ for k_, sid in enumerate(index.scene_ids)}
    out = []
    for sid in order:
        s_i = pos.get(sid)
        if s_i is None or sid in exs:
            continue
        mid = (int(bounds[s_i]) + int(bounds[s_i+1])) // 2
        out.append({"scene_id": sid, "score": round(float(scores.get(sid, 0)), 3) if scores else None,
                    "t": float(index.t[mid]), "start": float(index.t[mid]), "end": float(index.t[mid]),
                    "frame": int(index.frame[mid]), "frames": 1})
        if len(out) >= k:
            break
    return out


def status(cache_dir, model, pretrained):
    d = model_dir(cache_dir, model, pretrained)
    return read_json(d / "index.json", {}), read_json(d / "speed.json", {}).get("img_per_s") or DEFAULT_SPEED


def main():
    ap = argparse.ArgumentParser(description="Sprite vectorizing")
    ap.add_argument("--stash-url", default=os.environ.get("STASH_URL", "http://localhost:9999"))
    ap.add_argument("--api-key", default=os.environ.get("STASH_API_KEY"))
    ap.add_argument("--cache-dir", default=str(HERE / "cache"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("scenes").set_defaults(func=cmd_scenes)
    b = sub.add_parser("build")
    b.add_argument("--ids-file", required=True)
    b.add_argument("--model", default=mc.DEFAULT_MODEL[0])
    b.add_argument("--pretrained", default=mc.DEFAULT_MODEL[1])
    b.add_argument("--device", default="auto")
    b.add_argument("--batch", type=int, default=64)
    b.add_argument("--threads", type=int, default=0, help="CPU threads for the image model (0: as many as it likes)")
    b.add_argument("--stop-file", default="", help="stop between scenes when this file appears")
    b.add_argument("--force", action="store_true", help="re-process even if done and unchanged")
    b.add_argument("--generated", default=os.environ.get("STASH_GENERATED", ""),
                   help="Stash's generated folder if Stash does not report one this PC can read (Docker), or off")
    b.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
