#!/usr/bin/env python3
"""
Performer similarity (separate module)

No height/weight profile data; features come from the scenes everyone has, in 4 views:
    Tags    : tag profile of their scenes (TF-IDF)
    Studios : which studios they appear for most (TF-IDF)
    Look    : appearance. Mixes the two below at the set ratio (only one if only one exists)
                            markers … mean of the marker images in their scenes (the moments you picked)
                            sprites … mean of all sprite frames in their scenes (whole scenes; vectorized scenes only)
    Text    : mean of the title/details vectors of their scenes (if text vectors were built)
Two performers are compared by a weighted average over the views both have (missing views are skipped).

    python performers.py build    # get performers and their scenes from Stash (seconds)
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from marker_cluster import Stash, read_json, write_json, log  # noqa: E402

VIEWS = ("tags", "mtags", "studios", "look", "text")   # tags = scene tags, mtags = marker tags
# Look (marker images and sprite frames) is turned off for now: heavy to work out, and its results were doubtful.
# True brings it back (the page shows it again when it has data).
LOOK_ON = False
GROUP_COVERAGE = 0.3   # Groups only: how much pairs with few shared views are discounted (0 = not at all)
GROUPS_FORMAT = 2      # saved Groups results of another format are not used
GROUPS_KEEP = 8        # saved maps / results kept in cache/performers/groups
# look_sprites: share of Look given to sprites (the rest goes to markers)
DEFAULT_WEIGHTS = {"tags": 1.0, "mtags": 1.0, "studios": 0.5, "look": 1.0, "text": 0.5, "look_sprites": 0.5}
WEIGHT_KEYS = VIEWS + ("look_sprites",)

PERF_QUERY = """
query($filter: FindFilterType) { findPerformers(filter: $filter) { count performers {
  id name disambiguation gender favorite rating100 o_counter scene_count alias_list
} } }
"""
SCENE_QUERY = """
query($filter: FindFilterType) { findScenes(filter: $filter) { count scenes {
  id o_counter rating100 studio { id name } tags { id name } performers { id }
} } }
"""


def perf_root(cache_dir) -> Path:
    d = Path(cache_dir) / "performers"
    d.mkdir(parents=True, exist_ok=True)
    return d


def cmd_build(args):
    t0 = time.time()
    stash = Stash(args.stash_url, args.api_key)
    try:
        perfs = stash.find_all(PERF_QUERY, "findPerformers", "performers")
    except RuntimeError as e:   # an older Stash without alias_list
        if "alias_list" not in str(e):
            raise
        perfs = stash.find_all(PERF_QUERY.replace(" alias_list", ""), "findPerformers", "performers")
    scenes = stash.find_all(SCENE_QUERY, "findScenes", "scenes")
    data = {
        "performers": [{"id": str(p["id"]), "name": p["name"], "dis": p.get("disambiguation") or "",
                        "gender": p.get("gender") or "", "fav": bool(p.get("favorite")),
                        "rating": p.get("rating100"), "o": p.get("o_counter") or 0,
                        "scenes": p.get("scene_count") or 0,
                        **({"aliases": [a for a in p["alias_list"] if a and a.strip()]} if p.get("alias_list") else {})} for p in perfs],
        "scenes": [{"id": str(s["id"]), "o": s.get("o_counter") or 0,
                    "studio": [str((s.get("studio") or {}).get("id", "")), (s.get("studio") or {}).get("name", "")],
                    "tags": [[str(t["id"]), t["name"]] for t in s.get("tags") or []],
                    "performers": [str(p["id"]) for p in s.get("performers") or []]} for s in scenes],
        "built": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:   # Gone (when on): note the performers that disappeared
        import gone
        gone.record_performers(args.cache_dir, read_json(perf_root(args.cache_dir) / "data.json", {}).get("performers", []),
                               data["performers"], log=log)
    except Exception as e:
        log(f"Gone: could not note deleted performers ({e})")
    write_json(perf_root(args.cache_dir) / "data.json", data)
    log(f"Got {len(perfs)} performers, {len(scenes)} scenes ({time.time() - t0:.1f}s)")


# ───────────────────────────── Features ─────────────────────────────

def _tfidf_rows(rows, P, min_df=2):
    """rows: [(performer row, feature id, weight)] -> TF-IDF (performer = document) -> unit-length rows"""
    from collections import defaultdict
    cols = defaultdict(set)
    for r, f, _ in rows:
        cols[f].add(r)
    vocab = sorted(f for f, rs in cols.items() if len(rs) >= min_df)
    if not vocab:
        return None
    pos = {f: i for i, f in enumerate(vocab)}
    M = np.zeros((P, len(vocab)), np.float32)
    for r, f, w in rows:
        if f in pos:
            M[r, pos[f]] += w
    M = np.log1p(M)   # so prolific performers don't dominate
    idf = np.log((1 + P) / (1 + np.array([len(cols[f]) for f in vocab], np.float32))) + 1
    M *= idf
    if M.shape[1] > 256:
        from sklearn.decomposition import TruncatedSVD
        M = TruncatedSVD(n_components=128, random_state=0).fit_transform(M).astype(np.float32)
    return M


def _unit(M):
    n = np.linalg.norm(M, axis=1, keepdims=True)
    return M / (n + 1e-12), (n[:, 0] > 1e-9)


class PerfIndex:
    def __init__(self, data, markers=None, emb_ids=None, emb_vecs=None, text_index=None, sprite_index=None,
                 ignored=frozenset(), marker_perfs=None, hidden=frozenset()):
        self.perfs = data["performers"]
        self.ids = [p["id"] for p in self.perfs]
        self.pos = {pid: i for i, pid in enumerate(self.ids)}
        P = len(self.ids)
        scenes = data["scenes"]
        scene_perf = {s["id"]: [self.pos[x] for x in s["performers"] if x in self.pos] for s in scenes}

        # Tags / Studios (scenes with several performers are discounted by headcount)
        trows, srows = [], []
        for s in scenes:
            ps = scene_perf[s["id"]]
            if not ps:
                continue
            w = 1.0 / len(ps)
            for r in ps:
                for tid, _ in s["tags"]:
                    if tid not in ignored:   # skip tags ignored in the main Tags tab
                        trows.append((r, tid, w))
                if s["studio"][0]:
                    srows.append((r, s["studio"][0], w))
        # Marker tags: how often each tag appears on the performer's markers (the ones you made in Stash),
        # discounted by headcount like scene tags; Hidden and deleted markers don't count
        mrows = []
        if markers is not None:
            over = marker_perfs or {}
            for m in markers:
                if m.get("deleted") or m["id"] in hidden:
                    continue
                if m["id"] in over:
                    ps = [self.pos[x] for x in over[m["id"]] if x in self.pos]
                else:
                    ps = [self.pos[str(x["id"])] for x in m.get("performers") or [] if str(x.get("id")) in self.pos] \
                        or scene_perf.get(m.get("scene_id"), [])
                if not ps:
                    continue
                w = 1.0 / len(ps)
                tids = {str(t["id"]) for t in m.get("tags") or []} - set(ignored)
                for r in ps:
                    for tid in tids:
                        mrows.append((r, tid, w))
        self.views, self.present = {}, {}
        for name, rows in (("tags", trows), ("mtags", mrows), ("studios", srows)):
            M = _tfidf_rows(rows, P)
            if M is not None:
                self.views[name], self.present[name] = _unit(M)

        # Markers: give each marker's image vector to the performers of its scene
        self.marker_count = np.zeros(P, np.int32)
        if markers is not None:
            epos = {mid: i for i, mid in enumerate(emb_ids or [])}
            acc = None
            wsum = np.zeros(P, np.float32)
            marker_perfs = marker_perfs or {}
            for m in markers:
                if m["id"] in marker_perfs:   # performers set on the marker itself in Marker Clusters
                    ps = [self.pos[x] for x in marker_perfs[m["id"]] if x in self.pos]
                else:
                    ps = scene_perf.get(m.get("scene_id"), [])
                for r in ps:
                    self.marker_count[r] += 1
                i = epos.get(m["id"])
                if i is None or not ps or not LOOK_ON:
                    continue
                if acc is None:
                    acc = np.zeros((P, emb_vecs.shape[1]), np.float32)
                w = 1.0 / len(ps)
                for r in ps:
                    acc[r] += w * emb_vecs[i]
                    wsum[r] += w
            if acc is not None:
                self.views["markers"], self.present["markers"] = _unit(acc)

        # Sprites: average all frames per scene first, then give it to the performers (one pass even with many frames)
        if LOOK_ON and sprite_index is not None and len(sprite_index.V):
            V = sprite_index.V.astype(np.float32)
            starts = np.r_[0, np.flatnonzero(np.diff(sprite_index.scene)) + 1]
            sums = np.add.reduceat(V, starts, axis=0)
            del V
            acc = np.zeros((P, sums.shape[1]), np.float32)
            for k, st in enumerate(starts):
                sid = sprite_index.scene_ids[int(sprite_index.scene[st])]
                ps = scene_perf.get(sid, [])
                if not ps:
                    continue
                v = sums[k] / (np.linalg.norm(sums[k]) + 1e-12)
                for r in ps:
                    acc[r] += v / len(ps)
            self.views["sprites"], self.present["sprites"] = _unit(acc)

        # Text: give the scene text vector to its performers
        if text_index is not None:
            V, H = text_index.field("both")
            acc = np.zeros((P, V.shape[1]), np.float32)
            for s in scenes:
                ps = scene_perf[s["id"]]
                i = text_index.pos.get(s["id"])
                if i is None or not H[i] or not ps:
                    continue
                w = 1.0 / len(ps)
                for r in ps:
                    acc[r] += w * V[i]
            self.views["text"], self.present["text"] = _unit(acc)

        # numbers for the list (scenes and markers in the library)
        self.scene_count = np.zeros(P, np.int32)
        for s in scenes:
            for r in scene_perf[s["id"]]:
                self.scene_count[r] += 1

    def available(self):
        return [v for v in VIEWS if v in self.views or (LOOK_ON and v == "look" and ("markers" in self.views or "sprites" in self.views))]

    def has(self, v, i):
        if v == "look":
            return any(p in self.views and self.present[p][i] for p in ("markers", "sprites"))
        return v in self.views and bool(self.present[v][i])

    def _look(self, rows, cols, share):
        """Look closeness = markers and sprites mixed at the ratio, averaged over what both have"""
        num = den = None
        for part, w in (("markers", 1 - share), ("sprites", share)):
            if part not in self.views or w <= 0:
                continue
            V, H = self.views[part], self.present[part]
            S = V[rows] @ (V.T if cols is None else V[cols].T)
            both = H[rows][:, None] & (H[None, :] if cols is None else H[cols][None, :])
            n, d = w * S * both, w * both.astype(np.float32)
            num, den = (n, d) if num is None else (num + n, den + d)
        if num is None:
            return None, None
        out = np.zeros_like(num)
        ok = den > 0
        out[ok] = num[ok] / den[ok]
        return out, ok

    def sim_rows(self, rows, weights, cols=None):
        """Similarity of the given performers to everyone (or to cols only), reweighting over the views both have"""
        P = len(self.ids) if cols is None else len(cols)
        num = np.zeros((len(rows), P), np.float32)
        den = np.zeros((len(rows), P), np.float32)
        share = float(weights.get("look_sprites", DEFAULT_WEIGHTS["look_sprites"]))
        for v in self.available():
            w = float(weights.get(v, 0))
            if w <= 0:
                continue
            if v == "look":
                S, both = self._look(rows, cols, share)
                if S is None:
                    continue
            else:
                V, H = self.views[v], self.present[v]
                Vc, Hc = (V, H) if cols is None else (V[cols], H[cols])
                S = V[rows] @ Vc.T
                both = H[rows][:, None] & Hc[None, :]
            num += w * S * both
            den += w * both
        out = np.full_like(num, -np.inf)
        ok = den > 0
        out[ok] = num[ok] / den[ok]
        return out, den

    def similar(self, pid, weights, k=40, unrated_only=False):
        i = self.pos.get(pid)
        if i is None:
            raise RuntimeError("Unknown performer")
        S, den = self.sim_rows([i], weights)
        sc = S[0]
        sc[i] = -np.inf
        if unrated_only:   # a condition of the search, not a filter on the top few
            sc[np.array([p["rating"] is not None for p in self.perfs])] = -np.inf
        order = np.argsort(-sc)[:k]
        return [{"id": self.ids[j], "score": round(float(sc[j]), 3),
                 "views": self.view_breakdown(i, j, weights)} for j in order if np.isfinite(sc[j])]

    def view_breakdown(self, i, j, weights):
        out = {}
        share = float(weights.get("look_sprites", DEFAULT_WEIGHTS["look_sprites"]))
        for v in self.available():
            if weights.get(v, 0) <= 0:
                continue
            if v == "look":
                S, ok = self._look([i], [j], share)
                if S is not None and ok[0, 0]:
                    out[v] = round(float(S[0, 0]), 3)
            elif self.present[v][i] and self.present[v][j]:
                out[v] = round(float(self.views[v][i] @ self.views[v][j]), 3)
        return out

    def suggest(self, pos, neg, weights, match="mean", k=60, unrated_only=False, neg_weight=0.5):
        """Performers close to the Custom group members (pos) and far from the excluded (neg)"""
        P_ = [self.pos[x] for x in pos if x in self.pos]
        N_ = [self.pos[x] for x in neg if x in self.pos]
        if not P_:
            raise RuntimeError("No members")

        def agg(rows):
            S, _ = self.sim_rows(rows, weights)
            S = np.where(np.isfinite(S), S, np.nan)
            with np.errstate(all="ignore"):
                v = np.nanmax(S, axis=0) if match == "max" else np.nanmean(S, axis=0)
            return np.nan_to_num(v, nan=-np.inf)
        sc = agg(P_)
        if N_:
            n = agg(N_)
            sc = sc - neg_weight * np.where(np.isfinite(n), n, 0)
        skip = set(P_) | set(N_)
        out = []
        for j in np.argsort(-sc):
            if j in skip or not np.isfinite(sc[j]):
                continue
            if unrated_only and self.perfs[j]["rating"] is not None:
                continue
            out.append({"id": self.ids[j], "score": round(float(sc[j]), 3)})
            if len(out) >= k:
                break
        return out

    def discover(self, weights, min_rating=80, k=60, per_seed=3):
        """Find unrated performers close to highly rated ones, and say which rated ones they resemble"""
        rated = [i for i, p in enumerate(self.perfs) if (p["rating"] or 0) >= min_rating]
        if not rated:
            raise RuntimeError(f"No performers rated {min_rating} or higher")
        S, _ = self.sim_rows(rated, weights)            # (rated × all)
        unr = np.array([p["rating"] is None for p in self.perfs])
        S[:, ~unr] = -np.inf
        best = np.argmax(S, axis=0)
        top = -np.sort(-S, axis=0)[:per_seed]           # mean closeness to the top few (avoids one-off matches)
        top[~np.isfinite(top)] = np.nan
        with np.errstate(all="ignore"):
            score = np.nanmean(top, axis=0)
        score[~np.isfinite(score)] = -np.inf
        order = np.argsort(-score)[:k]
        return {"seeds": len(rated),
                "results": [{"id": self.ids[j], "score": round(float(score[j]), 3),
                             "like": self.ids[rated[best[j]]]} for j in order if np.isfinite(score[j])]}

    def digest(self):
        """A fingerprint of everything Groups is computed from (performers, scene counts, view vectors).
        Saved Groups results carry it, so a result made from other data is never used."""
        if getattr(self, "_digest", None) is None:
            import hashlib
            h = hashlib.sha1("\n".join(self.ids).encode())
            h.update(np.ascontiguousarray(self.scene_count).tobytes())
            for v in sorted(self.views):
                h.update(v.encode()); h.update(np.ascontiguousarray(self.views[v]).tobytes())
                h.update(np.ascontiguousarray(self.present[v]).tobytes())
            self._digest = h.hexdigest()
        return self._digest

    def _group_sim(self, rows, weights):
        S, den = self.sim_rows(rows, weights, cols=rows)   # only the performers being grouped
        # data coverage: views both have, as a share of all views in use. Pairs alike in one view only
        # (e.g. the same studio) count for less, so they don't tie unrelated groups together
        wsum = sum(float(weights.get(v, 0)) for v in self.available() if float(weights.get(v, 0)) > 0)
        if wsum > 0:
            S = S * ((1 - GROUP_COVERAGE) + GROUP_COVERAGE * np.minimum(den / wsum, 1))
        S[~np.isfinite(S)] = -1.0
        return np.maximum(S, S.T)

    def groups(self, weights, min_size=5, min_scenes=2, remember=True):
        """Group per view. Another view gives another grouping (= one performer can be in several groups).
        Kept in memory and in gdir (cache/performers/groups) when set: the map (UMAP) per weights + min_scenes,
        the grouping per min_size too, both under digest(), so changed data is never served from there.
        remember: note these settings as the last used (the background refresh redoes those).
        timing: seconds per step (0 = reused)."""
        import hashlib
        import json
        T, t0 = {}, time.time()
        rows = [i for i in range(len(self.ids)) if self.scene_count[i] >= min_scenes]
        if len(rows) < min_size * 2:
            raise RuntimeError("Too few performers with enough scenes")
        wk = tuple(sorted((k, float(v)) for k, v in weights.items()))
        gdir = getattr(self, "gdir", None)
        if gdir and remember:
            gdir.mkdir(parents=True, exist_ok=True)
            write_json(gdir / "last.json", {"weights": dict(wk), "min_size": min_size, "min_scenes": min_scenes})
        lock = self.__dict__.setdefault("_glock", __import__("threading").Lock())
        with lock:   # one computation at a time (a page request and the background refresh may ask together)
            cache = self.__dict__.setdefault("_gcache", {})
            ukey, gkey = (wk, min_scenes), (wk, min_scenes, min_size)
            base = f"{self.digest()}|{wk}|{min_scenes}|{GROUP_COVERAGE}|{GROUPS_FORMAT}"
            uf = gf = None
            if gdir:
                uf = gdir / f"u_{hashlib.sha1(base.encode()).hexdigest()[:20]}.npz"
                gf = gdir / f"g_{hashlib.sha1(f'{base}|{min_size}'.encode()).hexdigest()[:20]}.json"
            if gkey not in cache and gf and gf.exists():
                d = read_json(gf, {})
                if d.get("key") == f"{base}|{min_size}":
                    cache[gkey] = d["res"]
            if gkey in cache:
                T.update(sim=0, umap=0, hdbscan=0, near=0, reused=True)
                self.last_timing = T
                return {**cache[gkey], "timing": T}
            if ukey in cache:
                S, Z = cache[ukey]; T.update(sim=0, umap=0)
            else:
                t = time.time()
                S = self._group_sim(rows, weights)
                T["sim"] = round(time.time() - t, 2); t = time.time()
                Z = None
                if uf and uf.exists():
                    try:
                        with np.load(uf) as z:
                            if str(z["key"]) == base:
                                Z = z["Z"]
                    except Exception:
                        Z = None
                if Z is None:
                    import umap
                    D = np.clip(1 - S, 0, 2)
                    np.fill_diagonal(D, 0)
                    n_nb = int(min(15, len(rows) - 1))
                    Z = umap.UMAP(n_neighbors=n_nb, n_components=min(10, len(rows) - 2), min_dist=0.0,
                                  metric="precomputed", random_state=42).fit_transform(D)
                    del D
                    T["umap"] = round(time.time() - t, 2)
                    if uf:
                        tmp = uf.with_name(uf.stem + ".tmp.npz")
                        np.savez(tmp, Z=Z, key=np.array(base))
                        os.replace(tmp, uf)
                else:
                    T["umap"] = 0
                for k in [k for k in cache if len(k) == 2][:-1]:   # keep the newest two maps (each holds an N×N matrix)
                    cache.pop(k)
                cache[ukey] = (S, Z)
            from sklearn.cluster import HDBSCAN
            t = time.time()
            lab = HDBSCAN(min_cluster_size=min_size, min_samples=max(2, min_size // 2)).fit_predict(Z)
            T["hdbscan"] = round(time.time() - t, 2); t = time.time()
            out = []
            for g in sorted(set(lab.tolist()) - {-1}):
                mem = [r for r, l in zip(range(len(rows)), lab) if l == g]
                # borderline: non-members with high mean closeness to the members (listed in both)
                avg = S[mem].mean(axis=0)
                avg[mem] = -np.inf
                near = [int(x) for x in np.argsort(-avg)[:5] if np.isfinite(avg[x]) and avg[x] > 0]
                sub = S[np.ix_(mem, mem)]   # tightness: mean closeness between members (higher = more alike)
                tight = float((sub.sum() - np.trace(sub)) / max(1, len(mem) * (len(mem) - 1)))
                out.append({"members": [self.ids[rows[r]] for r in sorted(mem, key=lambda r: -self.scene_count[rows[r]])],
                            "near": [self.ids[rows[r]] for r in near], "tight": round(tight, 3)})
            out.sort(key=lambda g: -len(g["members"]))
            T["near"] = round(time.time() - t, 2)
            res = {"groups": out, "unclustered": int((lab == -1).sum()), "N": len(rows)}
            cache[gkey] = res
            if gf:
                write_json(gf, {"key": f"{base}|{min_size}", "res": res})
                for pat in ("u_*.npz", "g_*.json"):   # keep the newest few of each
                    for f in sorted(gdir.glob(pat), key=lambda f: f.stat().st_mtime)[:-GROUPS_KEEP]:
                        f.unlink(missing_ok=True)
            T["total"] = round(time.time() - t0, 2)
            self.last_timing = T
            return {**res, "timing": T}

    def listing(self):
        return [{**p, "lib_scenes": int(self.scene_count[i]), "markers": int(self.marker_count[i]),
                 "has": [v for v in self.available() if self.has(v, i)],
                 "look_parts": [x for x in ("markers", "sprites") if x in self.views and self.present[x][i]]}
                for i, p in enumerate(self.perfs)]


# ───────────────────────────── Performer sets (used as filters) ─────────────────────────────

def sets_path(cache_dir):
    return perf_root(cache_dir) / "sets.json"


def load_sets(cache_dir):
    return read_json(sets_path(cache_dir), {"next_id": 1, "sets": []})


def save_set(cache_dir, data):
    st = load_sets(cache_dir)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    fields = {"name": (data.get("name") or "").strip(),
              "members": [str(x) for x in data.get("members", [])],
              "excluded": [str(x) for x in data.get("excluded", [])],
              "seen": [str(x) for x in data.get("seen", [])],
              "source": data.get("source", "custom"), "updated": now}
    cur = next((x for x in st["sets"] if x["id"] == data.get("id")), None) if data.get("id") else None
    if cur:
        cur.update(fields)
    else:
        cur = {"id": st["next_id"], "created": now, **fields}
        cur["name"] = cur["name"] or f"Group {cur['id']}"
        st["next_id"] += 1
        st["sets"].append(cur)
    write_json(sets_path(cache_dir), st)
    return cur, st["sets"]


def delete_set(cache_dir, sid):
    st = load_sets(cache_dir)
    st["sets"] = [x for x in st["sets"] if x["id"] != sid]
    write_json(sets_path(cache_dir), st)
    return st["sets"]


def scene_performer_ids(cache_dir):
    """Scene ID -> set of performer IDs (from the fetched performer data)"""
    data = read_json(perf_root(cache_dir) / "data.json", {})
    return {s["id"]: set(s["performers"]) for s in data.get("scenes", [])}


def main():
    ap = argparse.ArgumentParser(description="Performer similarity")
    ap.add_argument("--stash-url", default=os.environ.get("STASH_URL", "http://localhost:9999"))
    ap.add_argument("--api-key", default=os.environ.get("STASH_API_KEY"))
    ap.add_argument("--cache-dir", default=str(HERE / "cache"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build").set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
