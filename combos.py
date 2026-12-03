"""Tag combos (test): tag combinations that are rated higher together than their parts are.

From the rated markers (not deleted, not Hidden); ignored tags are left out. Marker tags and scene tags are kept apart:
a combo is `a` marker tags + `b` scene tags (e.g. 2 + 2), and the same tag is not used on both sides of one combo.
  mean   - the combo's average rating, pulled towards the overall average when there are few (PRIOR counts as much)
  alone  - the best of its parts: each single tag, and each combo one tag smaller, pulled the same way
  lift   - mean - alone: how much more the combo is liked than its best part. High = "especially together".
Support: rated markers with the combo, and how many different performers and scenes they come from (one performer's
favourites would otherwise look like a combo). Unrated markers with the combo are counted too (what's left to find).
Counting is apriori-style: a combo is only counted when every smaller piece of it is frequent enough already.
"""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations

PRIOR = 5.0


def _label(c, names):
    """c = (marker tag ids, scene tag ids) -> display parts"""
    return [names.get(t, t) for t in c[0]], [names.get(t, t) for t in c[1]]


def analyse(markers, ratings, mtags_of, stags_of, perfs_of, names, a=2, b=0, min_n=5, min_perf=3, sort="lift", k=150):
    """a marker tags + b scene tags per combo (a + b = 2..4). mtags_of / stags_of(m) -> set of tag ids"""
    if not (2 <= a + b <= 4 and 0 <= a <= 3 and 0 <= b <= 2):
        raise RuntimeError("Choose 2 to 4 tags in all")
    rated = [m for m in markers if m["id"] in ratings]
    if len(rated) < 10:
        raise RuntimeError("Too few rated markers")
    mu = sum(ratings[m["id"]] for m in rated) / len(rated)
    shrink = lambda s, n: (s + PRIOR * mu) / (n + PRIOR)
    M = {m["id"]: (mtags_of(m), stags_of(m)) for m in markers}

    # frequent pieces per side, level by level (apriori): sets of size j whose (j-1)-pieces are all frequent
    def side_sets(side, upto):
        F = {0: {()}}
        for j in range(1, upto + 1):
            cnt = defaultdict(int)
            for m in rated:
                ts = sorted(t for t in M[m["id"]][side] if (t,) in F.get(1, {(t,)}))
                for c in combinations(ts, j):
                    if j == 1 or all(sub in F[j - 1] for sub in combinations(c, j - 1)):
                        cnt[c] += 1
            F[j] = {c for c, n in cnt.items() if n >= min_n}
        return F
    Fm, Fs = side_sets(0, a), side_sets(1, b)

    # every shape needed: the combo itself, the pieces one tag smaller, single tags
    shapes = {(a, b)}
    if a: shapes.add((a - 1, b))
    if b: shapes.add((a, b - 1))
    shapes |= {(1, 0), (0, 1)}
    shapes = {s for s in shapes if sum(s) >= 1 and s[0] <= a and s[1] <= b}
    st_sum, st_n = defaultdict(float), defaultdict(int)
    c_perf, c_scene, c_best = defaultdict(lambda: defaultdict(int)), defaultdict(set), defaultdict(list)
    for m in rated:
        r, (mt, stg) = ratings[m["id"]], M[m["id"]]
        ps = None
        for sa, sb in shapes:
            ml = [c for c in combinations(sorted(mt), sa) if c in Fm[sa]]
            if not ml:
                continue
            sl = [c for c in combinations(sorted(stg), sb) if c in Fs[sb]]
            for cm in ml:
                for cs in sl:
                    if set(cm) & set(cs):
                        continue
                    key = (cm, cs)
                    st_sum[key] += r; st_n[key] += 1
                    if (sa, sb) == (a, b):
                        if ps is None:
                            ps = perfs_of(m)
                        for p in ps:
                            c_perf[key][p] += 1
                        c_scene[key].add(str(m["scene_id"]))
                        c_best[key].append((r, m["id"]))
    mean_of = lambda key: shrink(st_sum[key], st_n[key]) if key in st_n else None
    out = []
    for key in c_best:
        n = st_n[key]
        if n < min_n or len(c_perf[key]) < min_perf:
            continue
        cm, cs = key
        parts = [((t,), ()) for t in cm] + [((), (t,)) for t in cs]
        parts += [(sub, cs) for sub in combinations(cm, len(cm) - 1)] if cm and len(cm) + len(cs) > 2 else []
        parts += [(cm, sub) for sub in combinations(cs, len(cs) - 1)] if cs and len(cm) + len(cs) > 2 else []
        scored = [(p, mean_of(p)) for p in dict.fromkeys(parts) if sum(map(len, p)) >= 1]
        scored = [x for x in scored if x[1] is not None]
        best = max(scored, key=lambda x: x[1])
        mean = shrink(st_sum[key], n)
        bm, bs = _label(best[0], names)
        top_p = sorted(c_perf[key].items(), key=lambda kv: -kv[1])
        lm, ls = _label(key, names)
        out.append({"mtags": lm, "stags": ls, "ids": [list(cm), list(cs)], "n": n, "mean": round(mean, 1),
                    "raw": round(st_sum[key] / n, 1), "alone": round(best[1], 1),
                    "alone_of": " + ".join(bm + [f"{x} (scene)" for x in bs]),
                    "lift": round(mean - best[1], 1), "perfs": len(c_perf[key]), "scenes": len(c_scene[key]),
                    "top_perf": [[p, k_] for p, k_ in top_p[:3]],
                    "top_share": round(top_p[0][1] / n, 2) if top_p else 0,
                    "best": [mid for _, mid in sorted(c_best[key], reverse=True)[:6]]})
    order = {"lift": lambda x: (-x["lift"], -x["n"]), "mean": lambda x: (-x["mean"], -x["n"]),
             "n": lambda x: (-x["n"], -x["lift"])}[sort]
    out.sort(key=order)
    out = out[:k]
    # unrated markers with each listed combo (what is still to be found)
    for x in out:
        x["unrated"] = 0
    for m in markers:
        if m["id"] in ratings:
            continue
        mt, stg = M[m["id"]]
        for x in out:
            if all(t in mt for t in x["ids"][0]) and all(t in stg for t in x["ids"][1]):
                x["unrated"] += 1
    return {"rated": len(rated), "mean": round(mu, 1), "combos": out,
            "tags_used": len(Fm.get(1, ())) + len(Fs.get(1, ()))}
