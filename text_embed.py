#!/usr/bin/env python3
"""
Vectorize scene titles and details, and search by meaning (separate module)

  python text_embed.py build --model en-bge-base   # get scenes from Stash and vectorize (changes only)
  python text_embed.py build --model tfidf         # light baseline that only counts character n-grams

Models (see TEXT_MODELS):
  English  : en-minilm (fastest), en-bge-base (better)
  German   : de-cross-roberta (German + English), de-mxbai-large (best, slower)
  Japanese : ruri-v3-30m / 130m / 310m (cl-nagoya/ruri-v3-*)
  tfidf    : no extra install; closer when more character n-grams match (any language)
The neural models need: pip install -U "transformers>=4.48.0" sentence-transformers (setup_text.bat / setup_text.command)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from marker_cluster import Stash, FileLock, read_json, write_json, replace_file, log  # noqa: E402

# hf: Hugging Face model name. query / doc: text put in front of search queries / scene texts,
# as each model expects. Directory names under cache/text/ are the ids, so don't rename them.
TEXT_MODELS = [
    {"id": "en-bge-base", "lang": "English", "label": "BGE base (English) — balanced",
     "hf": "BAAI/bge-base-en-v1.5", "query": "Represent this sentence for searching relevant passages: ", "doc": ""},
    {"id": "en-minilm", "lang": "English", "label": "MiniLM L6 (English) — fastest",
     "hf": "sentence-transformers/all-MiniLM-L6-v2", "query": "", "doc": ""},
    {"id": "de-cross-roberta", "lang": "German", "label": "Cross EN-DE RoBERTa (German + English) — balanced",
     "hf": "T-Systems-onsite/cross-en-de-roberta-sentence-transformer", "query": "", "doc": ""},
    {"id": "de-mxbai-large", "lang": "German", "label": "mxbai embed DE large (German) — best, slower",
     "hf": "mixedbread-ai/deepset-mxbai-embed-de-large-v1", "query": "query: ", "doc": "passage: "},
    {"id": "ruri-v3-130m", "lang": "Japanese", "label": "Ruri v3 130m (Japanese) — balanced",
     "hf": "cl-nagoya/ruri-v3-130m", "query": "", "doc": ""},
    {"id": "ruri-v3-310m", "lang": "Japanese", "label": "Ruri v3 310m (Japanese) — best, slower",
     "hf": "cl-nagoya/ruri-v3-310m", "query": "", "doc": ""},
    {"id": "ruri-v3-30m", "lang": "Japanese", "label": "Ruri v3 30m (Japanese) — fastest",
     "hf": "cl-nagoya/ruri-v3-30m", "query": "", "doc": ""},
    {"id": "tfidf", "lang": "Any", "label": "TF-IDF (word overlap) — baseline, no install"},
]
MODEL_BY_ID = {m["id"]: m for m in TEXT_MODELS}
DEFAULT_MODEL = "en-bge-base"
FIELDS = ("title", "details")

SCENE_QUERY = """
query FindScenes($filter: FindFilterType) {
  findScenes(filter: $filter) {
    count
    scenes {
      id title details date rating100 o_counter
      studio { id name }
      performers { id name }
      tags { id name }
    }
  }
}
"""


def text_root(cache_dir) -> Path:
    d = Path(cache_dir) / "text"
    d.mkdir(parents=True, exist_ok=True)
    return d


def model_dir(cache_dir, model_id) -> Path:
    d = text_root(cache_dir) / model_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def clean(s):
    return " ".join((s or "").split())


def chunks(text, size=1000, overlap=100):
    """Split long texts every 1000 characters (with a little overlap)"""
    if len(text) <= size * 1.5:
        return [text]
    out, i = [], 0
    while i < len(text):
        out.append(text[i:i + size])
        i += size - overlap
    return out


# ───────────────────────────── Encoders ─────────────────────────────

class STEncoder:
    """A sentence-transformers model. Scene texts get the model's document prefix, search queries its query prefix"""
    def __init__(self, model_id, device="auto"):
        import torch
        from sentence_transformers import SentenceTransformer
        if device == "auto":
            device = ("cuda" if torch.cuda.is_available()
                      else "mps" if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available() else "cpu")
        self.spec = MODEL_BY_ID[model_id]
        log(f"[text] loading {self.spec['hf']} (device={device})…")
        self.model = SentenceTransformer(self.spec["hf"], device=device)

    def encode(self, texts, batch=32, query=False):
        pre = self.spec.get("query" if query else "doc", "")
        return self.model.encode([pre + t for t in texts], batch_size=batch, normalize_embeddings=True,
                                 show_progress_bar=False, convert_to_numpy=True).astype(np.float32)


class TfidfEncoder:
    """Count 2-3 character n-grams, TF-IDF -> compress to 256 dims. Works for any language without tokenizing"""
    def __init__(self, path: Path):
        self.path = path
        self.vec = self.svd = None
        if path.exists():
            import pickle
            with open(path, "rb") as f:
                self.vec, self.svd = pickle.load(f)

    def fit(self, texts):
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.decomposition import TruncatedSVD
        import pickle
        self.vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 3), min_df=2,
                                   max_features=200000, sublinear_tf=True)
        X = self.vec.fit_transform(texts)
        k = max(2, min(256, X.shape[1] - 1, X.shape[0] - 1))
        self.svd = TruncatedSVD(n_components=k, random_state=0).fit(X)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "wb") as f:
            pickle.dump((self.vec, self.svd), f)
        replace_file(tmp, self.path)

    def encode(self, texts, batch=0, query=False):
        Z = self.svd.transform(self.vec.transform(list(texts))).astype(np.float32)
        return Z / (np.linalg.norm(Z, axis=1, keepdims=True) + 1e-12)


def get_encoder(cache_dir, model_id, device="auto"):
    if model_id == "tfidf":
        return TfidfEncoder(model_dir(cache_dir, model_id) / "tfidf.pkl")
    if os.environ.get("MARKER_CLUSTER_FAKE_TEXT"):   # for tests
        return _FakeEncoder()
    return STEncoder(model_id, device)


class _FakeEncoder:
    def encode(self, texts, batch=0, query=False):
        out = []
        for t in texts:
            v = np.zeros(64, np.float32)
            for i in range(len(t) - 1):
                v[int(hashlib.md5(t[i:i + 2].encode()).hexdigest(), 16) % 64] += 1
            out.append(v / (np.linalg.norm(v) + 1e-12))
        return np.stack(out) if out else np.zeros((0, 64), np.float32)


# ───────────────────────────── Build (changes only) ─────────────────────────────

def cmd_build(args):
    root = text_root(args.cache_dir)
    lock = FileLock(root / "build.lock")
    if not lock.acquire():
        log("Another text vector build is running. Run again after it finishes.")
        sys.exit(2)

    t0 = time.time()
    stash = Stash(args.stash_url, args.api_key)
    scenes = stash.gql(SCENE_QUERY, {"filter": {"per_page": -1}})["findScenes"]["scenes"]
    slim = [{
        "id": str(s["id"]), "title": clean(s.get("title")), "details": clean(s.get("details")),
        "date": s.get("date") or "", "rating": s.get("rating100"), "o": s.get("o_counter") or 0,
        "studio": (s.get("studio") or {}).get("name", ""),
        "performers": [p["name"] for p in s.get("performers") or []],
        "tags": [t["name"] for t in s.get("tags") or []],
    } for s in scenes]
    write_json(root / "scenes.json", slim)
    n_t = sum(1 for s in slim if s["title"])
    n_d = sum(1 for s in slim if s["details"])
    log(f"Got {len(slim)} scenes ({n_t} with title, {n_d} with details, {time.time() - t0:.1f}s)")

    d = model_dir(args.cache_dir, args.model)
    meta_path, vec_path = d / "meta.json", d / "vectors.npz"
    meta = read_json(meta_path, {})
    if getattr(args, "threads", 0):   # Settings → Background work → CPU cores
        try:
            import torch
            torch.set_num_threads(int(args.threads))
        except ImportError:
            pass
    enc = get_encoder(args.cache_dir, args.model, args.device)

    if args.model == "tfidf":   # refit on everything each time (seconds to tens of seconds)
        corpus = [s[f] for s in slim for f in FIELDS if s[f]]
        if len(corpus) < 3:
            log("Too little text")
            sys.exit(1)
        enc.fit(corpus)
        meta, old = {}, {}
    else:
        old = {}
        if vec_path.exists() and meta.get("hash"):
            with np.load(vec_path) as z:
                for i, sid in enumerate(z["ids"]):
                    old[str(sid)] = {f: z[f][i] for f in FIELDS}
    hashes = meta.get("hash", {})

    def h(s):
        return hashlib.sha1((s["title"] + "\x00" + s["details"]).encode("utf-8")).hexdigest()

    todo = [s for s in slim if not (s["id"] in old and hashes.get(s["id"]) == h(s))]
    log(f"{len(todo)} to vectorize ({len(slim) - len(todo)} already saved)")

    vecs = {}
    t1 = time.time()
    step = 64
    stop = Path(args.stop_file) if getattr(args, "stop_file", None) else None
    paused = False
    if stop and stop.exists():
        stop.unlink()
    for c in range(0, len(todo), step):
        if stop and stop.exists():   # the background schedule's time is over: keep what is done, the rest next time
            stop.unlink()
            log(f"Paused after {c} of {len(todo)} (the background schedule's time is over)")
            paused = True
            break
        part = todo[c:c + step]
        # titles as they are; long details are split and averaged
        titles = [s["title"] for s in part if s["title"]]
        tv = enc.encode(titles) if titles else None
        pieces, owner = [], []
        for j, s in enumerate(part):
            if s["details"]:
                for ch in chunks(s["details"]):
                    pieces.append(ch)
                    owner.append(j)
        dv = enc.encode(pieces) if pieces else None
        owner = np.array(owner)
        ti = 0
        for j, s in enumerate(part):
            rec = {}
            if s["title"]:
                rec["title"] = tv[ti]
                ti += 1
            if s["details"]:
                v = dv[owner == j].mean(axis=0)
                rec["details"] = v / (np.linalg.norm(v) + 1e-12)
            vecs[s["id"]] = rec
            hashes[s["id"]] = h(s)
        done = min(c + step, len(todo))
        el = time.time() - t1
        log(f"  {done}/{len(todo)}  elapsed {el:.0f}s  eta {el / done * (len(todo) - done):.0f}s")

    # save (all scenes in one file; empty fields get a zero vector + has=False)
    dim = None
    for src in (vecs, old):
        for rec in src.values():
            for v in rec.values():
                if v is not None and np.any(v):
                    dim = len(v)
                    break
            if dim:
                break
        if dim:
            break
    dim = dim or 1
    ids = [s["id"] for s in slim]
    arrs = {f: np.zeros((len(ids), dim), np.float32) for f in FIELDS}
    has = {f: np.zeros(len(ids), bool) for f in FIELDS}
    for i, s in enumerate(slim):
        rec = vecs.get(s["id"]) or old.get(s["id"]) or {}
        for f in FIELDS:
            v = rec.get(f)
            if s[f] and v is not None and np.any(v) and len(v) == dim:
                arrs[f][i] = v
                has[f][i] = True
    tmp = d / "vectors.tmp.npz"
    np.savez(tmp, ids=np.array(ids, dtype=str), **arrs, **{f"has_{f}": has[f] for f in FIELDS})
    replace_file(tmp, vec_path)
    write_json(meta_path, {"model": args.model, "hash": {k: v for k, v in hashes.items() if k in set(ids)},
                           "dim": dim,   # a paused run keeps the last full build's time, so the schedule goes on next time
                           "built": (meta.get("built") or "") if paused else time.strftime("%Y-%m-%d %H:%M:%S")})
    log(f"Done: {len(ids)} ({time.time() - t0:.0f}s)")


# ───────────────────────────── Loading and search ─────────────────────────────

class TextIndex:
    def __init__(self, cache_dir, model_id):
        d = model_dir(cache_dir, model_id)
        self.model_id, self.cache_dir = model_id, cache_dir
        with np.load(d / "vectors.npz") as z:
            self.ids = [str(x) for x in z["ids"]]
            self.vec = {f: np.array(z[f]) for f in FIELDS}
            self.has = {f: np.array(z[f"has_{f}"]) for f in FIELDS}
        self.pos = {sid: i for i, sid in enumerate(self.ids)}
        self.mtime = (d / "vectors.npz").stat().st_mtime
        self._enc = None

    def field(self, f):
        """f = title / details / both. both = mean over the fields that exist"""
        if f in FIELDS:
            return self.vec[f], self.has[f]
        V = self.vec["title"] * self.has["title"][:, None] + self.vec["details"] * self.has["details"][:, None]
        H = self.has["title"] | self.has["details"]
        return V / (np.linalg.norm(V, axis=1, keepdims=True) + 1e-12), H

    def encoder(self):
        if self._enc is None:
            self._enc = get_encoder(self.cache_dir, self.model_id)
        return self._enc

    def search(self, q, f="both", k=50):
        qv = self.encoder().encode([q], query=True)[0]
        V, H = self.field(f)
        sc = V @ qv
        sc[~H] = -np.inf
        return self._top(sc, k)

    def similar(self, sid, f="both", k=50):
        V, H = self.field(f)
        i = self.pos.get(sid)
        if i is None or not H[i]:
            raise RuntimeError("This scene has no text in the selected field")
        sc = V @ V[i]
        sc[~H] = -np.inf
        sc[i] = -np.inf
        return self._top(sc, k)

    def _top(self, sc, k):
        idx = np.argsort(-sc)[:k]
        return [{"id": self.ids[i], "score": round(float(sc[i]), 3)} for i in idx if np.isfinite(sc[i])]


def neighbor_check(index: TextIndex, scenes, f="both", k=10, seed=0):
    """How often the k nearest by text share the studio, a performer or tags, compared with random"""
    V, H = index.field(f)
    rows = np.where(H)[0]
    if len(rows) < k + 2:
        raise RuntimeError("Too few scenes with text")
    by = {s["id"]: s for s in scenes}
    meta = [by.get(index.ids[i], {}) for i in rows]
    studio = [m.get("studio", "") for m in meta]
    perf = [set(m.get("performers", [])) for m in meta]
    tags = [set(m.get("tags", [])) for m in meta]
    W = V[rows]
    N = len(rows)

    def stats(pairs):
        st = [1.0 if studio[a] and studio[a] == studio[b] else 0.0 for a, b in pairs]
        pf = [1.0 if perf[a] & perf[b] else 0.0 for a, b in pairs]
        tg = [len(tags[a] & tags[b]) / len(tags[a] | tags[b]) if (tags[a] | tags[b]) else 0.0 for a, b in pairs]
        return float(np.mean(st)), float(np.mean(pf)), float(np.mean(tg))

    pairs = []
    for c in range(0, N, 512):
        S = W[c:c + 512] @ W.T
        r = np.arange(S.shape[0])
        S[r, c + r] = -np.inf
        nn = np.argpartition(-S, kth=k - 1, axis=1)[:, :k]
        for a, row in zip(range(c, c + S.shape[0]), nn):
            pairs.extend((a, int(b)) for b in row)
    rng = np.random.default_rng(seed)
    rnd = [(int(a), int(b)) for a, b in rng.integers(0, N, size=(min(len(pairs), 50000), 2)) if a != b]
    near, base = stats(pairs), stats(rnd)
    return {"field": f, "k": k, "N": N,
            "rows": [{"name": "Same studio", "near": round(near[0], 3), "random": round(base[0], 3)},
                     {"name": "Shares a performer", "near": round(near[1], 3), "random": round(base[1], 3)},
                     {"name": "Tag overlap (Jaccard)", "near": round(near[2], 3), "random": round(base[2], 3)}]}


def built_models(cache_dir):
    out = []
    for m in TEXT_MODELS:
        d = text_root(cache_dir) / m["id"]
        meta = read_json(d / "meta.json", {})
        if (d / "vectors.npz").exists():
            out.append({**m, "count": len(meta.get("hash", {})), "built": meta.get("built", "")})
    return out


def preferred_model(cache_dir):
    """The text model used by Sprite search and Performers: the most recently built neural model, else TF-IDF"""
    best, bt = None, -1.0
    for m in TEXT_MODELS:
        vp = text_root(cache_dir) / m["id"] / "vectors.npz"
        if vp.exists() and m["id"] != "tfidf" and vp.stat().st_mtime > bt:
            best, bt = m["id"], vp.stat().st_mtime
    if best is None and (text_root(cache_dir) / "tfidf" / "vectors.npz").exists():
        best = "tfidf"
    return best


def main():
    ap = argparse.ArgumentParser(description="Vectorize scene titles and details")
    ap.add_argument("--stash-url", default=os.environ.get("STASH_URL", "http://localhost:9999"))
    ap.add_argument("--api-key", default=os.environ.get("STASH_API_KEY"))
    ap.add_argument("--cache-dir", default=str(HERE / "cache"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--model", default=DEFAULT_MODEL, choices=[m["id"] for m in TEXT_MODELS])
    b.add_argument("--device", default="auto")
    b.add_argument("--threads", type=int, default=0, help="CPU threads for the text model (0: as many as it likes)")
    b.add_argument("--stop-file", default="", help="stop between batches when this file appears")
    b.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
