"""Ratings from battles.

Every battle result is kept (cache/battles.json). After each one, the strength of every rated marker is
worked out again from all results together (Bradley-Terry: the chance that A beats B is
1 / (1 + e^-(sA - sB))), with the rating a person gave the marker by hand as a prior worth about two
battles. So one surprising pick moves things a little, the same result again and again moves them a lot,
and the outcome doesn't depend on the order the battles happened in.

The rating shown (0-100) comes from the order: 80 % position (the weakest is 0, the strongest 100,
equal ones share the average) and 20 % strength (the expected share of wins against all the others),
as in DirtyRank. So the ratings always spread over the whole 0-100 range.
"""
from __future__ import annotations

import numpy as np

PRIOR_SCALE = 12.0   # hand ratings: 12 points apart = 1 unit of strength (about 73 : 27)
PRIOR_PREC = 0.5     # weight of a hand rating: about two battles between equals
NO_PRIOR_PREC = 0.25 # rated by battles only (no hand rating): a weaker pull to the middle (one battle)


def fit(ids, r0, battles, s0=None):
    """ids: rated marker ids; r0: {id: hand rating or None}; battles: [(a, b, w)] with w = 1 a won, 0 b won, .5 draw;
    s0: {id: starting strength} for hand ratings given after battles began (already on the shown scale, see
    strength_at). Returns {id: (rating 0-100, strength, sd, battles)}"""
    s0 = s0 or {}
    n = len(ids)
    if not n:
        return {}
    idx = {m: i for i, m in enumerate(ids)}
    start = [s0[m] if s0.get(m) is not None else ((r0[m] - 50.0) / PRIOR_SCALE if r0.get(m) is not None else None) for m in ids]
    known = [x for x in start if x is not None]
    mid = float(np.median(known)) if known else 0.0
    mu = np.array([x if x is not None else mid for x in start])
    prec = np.array([PRIOR_PREC if x is not None else NO_PRIOR_PREC for x in start])
    bs = [(idx[a], idx[b], float(w)) for a, b, w in battles if a in idx and b in idx and a != b]
    A = np.array([x[0] for x in bs], dtype=int)
    B = np.array([x[1] for x in bs], dtype=int)
    W = np.array([x[2] for x in bs], dtype=float)
    cnt = np.zeros(n)
    np.add.at(cnt, A, 1); np.add.at(cnt, B, 1)
    s = mu.copy()
    h = prec.copy()
    for _ in range(300):   # Newton steps, one variable at a time (the problem is concave)
        g = prec * (mu - s)
        h = prec.copy()
        if len(bs):
            p = 1.0 / (1.0 + np.exp(-(s[A] - s[B])))
            np.add.at(g, A, W - p)
            np.add.at(g, B, p - W)
            q = p * (1 - p)
            np.add.at(h, A, q); np.add.at(h, B, q)
        step = np.clip(g / h, -2, 2)
        s += step
        if np.abs(step).max() < 1e-5:
            break
    sd = 1 / np.sqrt(h)
    # position: rank from 0 (weakest) to n-1, equal strengths share the average rank
    order = np.argsort(s, kind="stable")
    rank = np.empty(n)
    rank[order] = np.arange(n)
    rs = np.round(s, 9)
    _, inv = np.unique(rs, return_inverse=True)
    sums = np.bincount(inv, weights=rank); cnts = np.bincount(inv)
    rank = (sums / cnts)[inv]
    pos = 100.0 * rank / (n - 1) if n > 1 else np.full(n, 50.0)
    # strength: expected share of wins against everyone else
    st = np.zeros(n)
    for i0 in range(0, n, 512):
        d = s[i0:i0 + 512, None] - s[None, :]
        st[i0:i0 + 512] = (1 / (1 + np.exp(-d))).sum(axis=1) - 0.5   # minus itself (0.5)
    st = 100.0 * st / max(1, n - 1) if n > 1 else np.full(n, 50.0)
    score = np.clip(np.round(0.8 * pos + 0.2 * st), 0, 100).astype(int)
    return {m: (int(score[i]), float(s[i]), float(sd[i]), int(cnt[i])) for i, m in enumerate(ids)}


def strength_at(rating, fitted):
    """The strength where a shown rating sits now: a hand rating given after battles began means
    "about where the markers shown with that rating are", not the old hand scale.
    fitted: {id: (rating, strength, ...)} from fit(). None when there is nothing to compare with."""
    pts = sorted((v[0], v[1]) for v in fitted.values())
    if len(pts) < 2:
        return None
    xs, ys = [], []
    for r, st in pts:   # equal ratings: their average strength
        if xs and xs[-1] == r:
            ys[-1].append(st)
        else:
            xs.append(r); ys.append([st])
    ys = [sum(y) / len(y) for y in ys]
    if len(xs) < 2:
        return None
    return float(np.interp(rating, xs, ys))
