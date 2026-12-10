"""
Gone: what was deleted in Stash (scenes, markers, performers), kept as a small record

Off by default (Settings → Gone). When on, every scene list / performer list update notes what disappeared:
- always: its details from the last list (title, performers, tags, studio, rating ...) and Marker Clusters' own
  records of it (👍 / 👎, comment)
- "keep_summary" (on): a few numbers from its sprite vectors (their average and up to 4 frames that differ most),
  so a later "what you delete" engine can compare looks; not a picture
- "keep_thumb" (off): one small still (the scene screenshot Marker Clusters already had), so the Gone list can show
  what it was. A picture of deleted content stays on this PC.
Sprite vectors and preview videos are not kept. Markers deleted in Stash are already kept by Marker Clusters
("deleted"); the Gone list shows them too. Something that comes back in Stash leaves the list by itself.
Files: cache/gone/gone.json, cache/gone/v/<k>_<id>.npy, cache/gone/img/<k>_<id>.jpg
"""
from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

import numpy as np

DEFAULT = {"on": False, "keep_summary": True, "keep_thumb": False}
REASONS = ("dislike", "quality", "duplicate", "space", "broken")   # quality = Quality (the video itself): low quality, burned-in text, ...
OLD_REASONS = {"subs": "quality"}   # 1.48.102-test had Burned-in subtitles on its own


def root(cache_dir) -> Path:
    return Path(cache_dir) / "gone"


def _read(cache_dir):
    try:
        j = json.loads((root(cache_dir) / "gone.json").read_text(encoding="utf-8"))
    except Exception:
        j = {}
    j.setdefault("opts", {})
    j["opts"] = {**DEFAULT, **j["opts"]}
    j.setdefault("items", {})
    j.setdefault("reasons", {})
    j.setdefault("notes", {})   # key -> [{t, text}]: notes written on the Gone page (not on Feedback)
    return j


def _write(cache_dir, j):
    d = root(cache_dir)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "gone.json.tmp"
    tmp.write_text(json.dumps(j, ensure_ascii=False, indent=0), encoding="utf-8")
    os.replace(tmp, d / "gone.json")


def opts(cache_dir):
    return _read(cache_dir)["opts"]


def set_opts(cache_dir, **kw):
    j = _read(cache_dir)
    for k in DEFAULT:
        if k in kw and kw[k] is not None:
            j["opts"][k] = bool(kw[k])
    _write(cache_dir, j)
    return j["opts"]


def _too_many(n_gone, n_before):
    """A Stash library that can't be reached for a while looks like everything deleted: not recorded then."""
    return n_gone > max(20, n_before // 3)


def record_scenes(cache_dir, old_scenes, new_scenes, log=print):
    """Called with the scene list before and after an update."""
    j = _read(cache_dir)
    if not j["opts"]["on"] or not new_scenes:
        return
    alive = {str(s["id"]) for s in new_scenes}
    back = [k for k in j["items"] if k.startswith("s:") and k[2:] in alive]
    gone = [s for s in old_scenes if str(s["id"]) not in alive and f's:{s["id"]}' not in j["items"]]
    if _too_many(len(gone), len(old_scenes)):
        log(f"Gone: {len(gone)} scenes are not in Stash's list; not recorded (too many at once)")
        gone = []
    if not gone and not back:
        return
    for k in back:
        forget(cache_dir, k, j=j)
    likes = _likes(cache_dir)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for s in gone:
        sid = str(s["id"])
        e = {"k": "s", "id": sid, "gone": now, "title": s.get("title") or "", "file": s.get("file") or "",
             "date": s.get("date") or "", "code": s.get("code") or "", "studio": s.get("studio") or "",
             "performers": s.get("performers") or [], "tags": s.get("tags") or [], "dur": s.get("dur"),
             "rating": s.get("rating"), "plays": s.get("plays"), "o": s.get("o"), "added": s.get("added") or "",
             "markers": s.get("markers")}
        w = likes.get(f"s:{sid}")
        if w:
            e["mc"] = {x: w.get(x) for x in ("v", "c") if w.get(x)}
        if j["opts"]["keep_thumb"]:
            shot = sorted((Path(cache_dir) / "shots").glob(f"{sid}-*.jpg"))
            if shot:
                d = root(cache_dir) / "img"
                d.mkdir(parents=True, exist_ok=True)
                shutil.copy2(shot[-1], d / f"s_{sid}.jpg")
                e["img"] = True
        j["items"][f"s:{sid}"] = e
    _write(cache_dir, j)
    if gone:
        log(f"Gone: noted {len(gone)} scene(s) deleted in Stash")


def record_performers(cache_dir, old_perfs, new_perfs, log=print):
    j = _read(cache_dir)
    if not j["opts"]["on"] or not new_perfs:
        return
    alive = {str(p["id"]) for p in new_perfs}
    back = [k for k in j["items"] if k.startswith("p:") and k[2:] in alive]
    gone = [p for p in old_perfs if str(p["id"]) not in alive and f'p:{p["id"]}' not in j["items"]]
    if _too_many(len(gone), len(old_perfs)):
        log(f"Gone: {len(gone)} performers are not in Stash's list; not recorded (too many at once)")
        gone = []
    if not gone and not back:
        return
    for k in back:
        forget(cache_dir, k, j=j)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for p in gone:
        pid = str(p["id"])
        j["items"][f"p:{pid}"] = {"k": "p", "id": pid, "gone": now, "title": p.get("name") or "", "dis": p.get("dis") or "",
                                  "gender": p.get("gender") or "", "rating": p.get("rating"), "fav": p.get("fav"),
                                  "o": p.get("o"), "scenes": p.get("scenes")}
    _write(cache_dir, j)
    if gone:
        log(f"Gone: noted {len(gone)} performer(s) deleted in Stash")


def keep_summary(cache_dir, sid, V):
    """Before a deleted scene's sprite vectors go: their average and up to 4 frames that differ most (float16)."""
    o = opts(cache_dir)
    if not o["on"] or not o["keep_summary"] or V is None or not len(V):
        return
    V = np.asarray(V, np.float32)
    V = V / np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-12)
    m = V.mean(axis=0); m /= max(float(np.linalg.norm(m)), 1e-12)
    pick = [int(np.argmax(V @ m))]   # the most typical frame, then the ones farthest from those picked
    while len(pick) < min(4, len(V)):
        pick.append(int(np.argmin((V @ V[pick].T).max(axis=1))))
    d = root(cache_dir) / "v"
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / f"s_{sid}.npy", np.vstack([m[None, :], V[pick]]).astype(np.float16))


def _names(xs):
    """Names from a list of names or {id, name} items, in order, once each"""
    out = []
    for x in xs or []:
        n = (x.get("name") if isinstance(x, dict) else x) or ""
        n = str(n).strip()
        if n and n not in out:
            out.append(n)
    return out


def _likes(cache_dir):
    try:
        wl = json.loads((Path(cache_dir) / "likes.json").read_text(encoding="utf-8"))
        return {f'{x["k"]}:{x["id"]}': x for x in wl.get("items", [])}
    except Exception:
        return {}


def forget(cache_dir, key, j=None):
    own = j is None
    j = j or _read(cache_dir)
    j["items"].pop(key, None)
    j["reasons"].pop(key, None)
    j["notes"].pop(key, None)
    k, _, i = key.partition(":")
    for f in (root(cache_dir) / "v" / f"{k}_{i}.npy", root(cache_dir) / "img" / f"{k}_{i}.jpg"):
        try:
            f.unlink()
        except OSError:
            pass
    if own:
        _write(cache_dir, j)


def forget_all(cache_dir):
    j = _read(cache_dir)
    for sub in ("v", "img"):
        shutil.rmtree(root(cache_dir) / sub, ignore_errors=True)
    j["items"], j["reasons"], j["notes"] = {}, {}, {}
    _write(cache_dir, j)


def note(cache_dir, key, text=None, drop=None):
    """Add a note to a Gone item, or remove one (drop = its time). Kept apart from Feedback's comments."""
    j = _read(cache_dir)
    ns = j["notes"].setdefault(key, [])
    if drop is not None:
        ns[:] = [x for x in ns if x.get("t") != drop]
    elif text and str(text).strip():
        ns.append({"t": int(time.time()), "text": str(text).strip()[:4000]})
    if not ns:
        j["notes"].pop(key, None)
    _write(cache_dir, j)
    return j["notes"].get(key, [])


def set_reason(cache_dir, key, reason):
    j = _read(cache_dir)
    if reason in REASONS:
        j["reasons"][key] = reason
    else:
        j["reasons"].pop(key, None)
    _write(cache_dir, j)


def state(app):
    """Everything the Gone page lists: recorded scenes and performers, and markers kept as deleted."""
    j = _read(app.cache.root)
    likes = _likes(app.cache.root)
    import sprites as sp
    stitle = {str(x["id"]): x.get("title") or os.path.basename(x.get("file") or "") for x in
              json.loads((sp.root(app.cache.root) / "scenes.json").read_text(encoding="utf-8")).get("scenes", [])} \
        if (sp.root(app.cache.root) / "scenes.json").exists() else {}
    items = []
    for key, e in j["items"].items():
        x = dict(e)
        x["key"] = key
        items.append(x)
    gone_scene = {e["id"]: e for e in j["items"].values() if e["k"] == "s"}
    for m in app.markers:
        if not m.get("deleted"):
            continue
        key = f'm:{m["id"]}'
        sc = str(m.get("scene_id"))
        x = {"k": "m", "id": m["id"], "key": key, "gone": m.get("deleted_at") or "", "title": m.get("title") or m.get("primary_tag") or "",
             "scene": stitle.get(sc) or m.get("scene_title") or (gone_scene.get(sc) or {}).get("title") or f"Scene {sc}", "sc": sc,
             "performers": _names(m.get("performers") or []),
             "s": m.get("seconds", 0), "tags": _names([m.get("primary_tag")] + list(m.get("tags") or [])),
             "rating": app.meta.get(m["id"], {}).get("rating"), "img": True}
        w = likes.get(key)
        if w:
            x["mc"] = {k: w.get(k) for k in ("v", "c") if w.get(k)}
        items.append(x)
    for x in items:
        r = j["reasons"].get(x["key"])
        x["reason"] = OLD_REASONS.get(r, r)
        x["notes"] = j["notes"].get(x["key"], [])
        for f in ("performers", "tags"):
            x[f] = _names(x.get(f))
    items.sort(key=lambda x: x.get("gone") or "", reverse=True)
    return {"opts": j["opts"], "items": items, "reasons": list(REASONS)}
