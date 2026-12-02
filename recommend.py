"""Recommended: unrated markers you will probably like, predicted from the ones you have rated.

Three clues, each worked out for every marker:
  near  - image: the ratings of the most similar rated markers (the closest 5, weighted by similarity), so a
          marker very close to one high-rated marker scores high even if your favourites differ a lot from each
          other (an average of all of them would point nowhere);
  perf  - performers: the average rating of each performer's rated markers, pulled towards the overall average
          when there are only a few (3 count as much as the average);
  tags  - marker and scene tags: the same per tag (5 count as much as the average), averaged over the marker's tags.
How much each clue counts is learnt from the rated markers themselves: for each rated marker the clues are worked
out *without* it (leave one out), and a small least-squares fit finds the mix that predicts its rating best.
The fitted weights are evaluated on the same rows (Spearman fit check, not held-out validation).

The list: highest predicted first, at most 2 from one scene, and every 4th place goes to an unsure one
(a performer with no rated markers, nothing rated that looks alike) so the predictions keep learning.
Delete this file and its route in marker_cluster.py to remove the feature.
"""
from __future__ import annotations

import numpy as np

NEAR_K = 5
PERF_PRIOR = 3.0
TAG_PRIOR = 5.0
PER_SCENE = 2
EXPLORE_EVERY = 4


def _spearman(a, b):
    if len(a) < 3:
        return None
    def average_rank(x):
        _, inv, counts = np.unique(x, return_inverse=True, return_counts=True)
        ranks = np.cumsum(counts) - (counts+1)/2
        return ranks[inv]
    ra, rb = average_rank(a), average_rank(b)
    if ra.std() == 0 or rb.std() == 0:
        return None
    return float(np.corrcoef(ra, rb)[0, 1])


def recommend(F, by_id, ratings, perfs_of, candidates, names=None):
    """F: features (ids, img, mtags, stags); ratings: {id: 0-100}; perfs_of(id) -> [performer ids];
    candidates: ids to rank (unrated). Returns (ordered [{id, score, why}], check dict)"""
    names = names or {}
    ids = F["ids"]
    pos = {m: i for i, m in enumerate(ids)}
    img = F["img"]
    R = [m for m in ratings if m in pos]
    if len(R) < 5:
        return [], {"n": len(R), "error": "Rate at least 5 markers first."}
    y = np.array([ratings[m] for m in R], float)
    ybar = float(y.mean())
    c = (y - ybar) / 50.0                       # centred, about -1..1
    Ri = np.array([pos[m] for m in R])
    tags_of = lambda m: [f"m{t}" for t in F["mtags"][pos[m]]] + [f"s{t}" for t in F["stags"][pos[m]]] if m in pos else []

    # performer and tag sums over the rated markers
    psum, pcnt, tsum, tcnt = {}, {}, {}, {}
    for j, m in enumerate(R):
        for p in set(perfs_of(m)):
            psum[p] = psum.get(p, 0) + c[j]; pcnt[p] = pcnt.get(p, 0) + 1
        for t in set(tags_of(m)):
            tsum[t] = tsum.get(t, 0) + c[j]; tcnt[t] = tcnt.get(t, 0) + 1

    def perf_clue(m, own=None):
        vals = []
        for p in set(perfs_of(m)):
            s, n = psum.get(p, 0.0), pcnt.get(p, 0)
            if own is not None:
                s, n = s - own, n - 1
            if n > 0:
                vals.append(s / (n + PERF_PRIOR))
        return (float(np.mean(vals)) if vals else 0.0), len(vals)

    def tag_clue(m, own=None):
        vals = []
        for t in set(tags_of(m)):
            s, n = tsum.get(t, 0.0), tcnt.get(t, 0)
            if own is not None:
                s, n = s - own, n - 1
            if n > 0:
                vals.append(s / (n + TAG_PRIOR))
        return float(np.mean(vals)) if vals else 0.0

    def near_clue(rows, self_rows=None):
        if len(rows) > 256:
            chunks = [near_clue(rows[i:i+256], None if self_rows is None else self_rows[i:i+256]) for i in range(0,len(rows),256)]
            return tuple(np.concatenate([c[j] for c in chunks]) for j in range(3))
        S = img[rows] @ img[Ri].T                      # len(rows) x len(R)
        if self_rows is not None:
            S[np.arange(len(rows)), self_rows] = -np.inf   # leave the marker itself out
        k = min(NEAR_K, S.shape[1] - (1 if self_rows is not None else 0))
        top = np.argpartition(-S, k - 1, axis=1)[:, :k]
        ts = np.take_along_axis(S, top, axis=1)
        w = np.clip(ts, 0, None) ** 4 + 1e-9
        val = (w * c[top]).sum(1) / w.sum(1)
        return val, ts.max(1), top[np.arange(len(top)), ts.argmax(1)]

    # leave-one-out clues for the rated markers, then the mix
    nv, _, _ = near_clue(Ri, np.arange(len(R)))
    pv = np.array([perf_clue(m, c[j])[0] for j, m in enumerate(R)])
    tv = np.array([tag_clue(m, c[j]) for j, m in enumerate(R)])
    X = np.column_stack([np.ones(len(R)), nv, pv, tv])
    # least squares with a little ridge; a clue that comes out negative (it would mean "the more alike, the less
    # you like it", which is noise) is dropped and the rest fitted again
    use = [0, 1, 2, 3]
    while True:
        Xu = X[:, use]
        lam = np.diag([0] + [0.5] * (len(use) - 1))
        wu = np.linalg.solve(Xu.T @ Xu + lam, Xu.T @ c)
        neg = [u for u, v in zip(use[1:], wu[1:]) if v < 0]
        if not neg:
            break
        use.remove(min(neg, key=lambda u: wu[use.index(u)]))
    w = np.zeros(4)
    w[use] = wu
    loo = X @ w
    check = {"n": len(R), "spearman": _spearman(loo, c),
             "weights": {"near": round(float(w[1]), 2), "perf": round(float(w[2]), 2), "tags": round(float(w[3]), 2)}}

    cand = [m for m in candidates if m in pos]
    if not cand:
        return [], check
    rows = np.array([pos[m] for m in cand])
    nv, near_sim, near_j = near_clue(rows)
    out = []
    for i, m in enumerate(cand):
        pc, npf = perf_clue(m)
        tc = tag_clue(m)
        pred = ybar + 50 * float(w[0] + w[1] * nv[i] + w[2] * pc + w[3] * tc)
        unsure = (1.0 if npf == 0 else 0.0) + (1 - float(near_sim[i]))
        parts = {"near": w[1] * nv[i], "perf": w[2] * pc, "tags": w[3] * tc}
        best = max(parts, key=lambda k: parts[k])
        nm = R[near_j[i]]
        why = ({"near": f"like {names.get(nm, '#' + nm)} ★{ratings[nm]}",
                "perf": "performer",
                "tags": "tags"}[best] if parts[best] > 0.01 else
               ("new performer" if not npf else "average"))
        out.append({"id": m, "score": round(min(100.0, max(0.0, pred)), 1), "unsure": unsure, "why": why,
                    "scene": by_id[m]["scene_id"]})
    # order: best first, at most PER_SCENE per scene; every EXPLORE_EVERY-th place an unsure one
    best = sorted(out, key=lambda x: -x["score"])
    explore = sorted(out, key=lambda x: (-x["unsure"], -x["score"]))
    used, per_scene, res = set(), {}, []
    ptr = {"best": 0, "explore": 0}
    src = {"best": best, "explore": explore}

    def take(name):
        lst = src[name]
        while ptr[name] < len(lst):
            cnd = lst[ptr[name]]; ptr[name] += 1
            if cnd["id"] in used or per_scene.get(cnd["scene"], 0) >= PER_SCENE:
                continue
            return cnd
        return None
    while True:
        first = "explore" if (len(res) + 1) % EXPLORE_EVERY == 0 else "best"
        x = take(first)
        if x is not None and first == "explore":
            x = {**x, "why": "check · " + x["why"]}
        if x is None:
            x = take("best" if first == "explore" else "explore")
        if x is None:
            break
        used.add(x["id"]); per_scene[x["scene"]] = per_scene.get(x["scene"], 0) + 1
        res.append(x)
    for x in res:
        x.pop("scene", None); x.pop("unsure", None)
    return res, check
