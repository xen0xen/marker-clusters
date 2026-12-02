"""Missing tags (formerly Tag pairing): pick the tags to add first, then get the markers (or scenes) that probably need them,
ranked by how likely they are to need them.

The result is a ranking: each piece of evidence has a strength, and items with more and stronger
evidence come first. Every weight below can be changed on the page (DEFAULT_W). For a marker without tag T:
  scene      its scene has T                 W.scene
  siblings   other markers of its scene have T   W.sib x (0.36 + 0.64 x share of the other markers that have T)
  with X     it has tag X                    share of markers with X that also have T  (e.g. "Cosplay": 45 %)
  scene X    its scene has tag X             share of markers in scenes with X that have T
For a scene without T:
  markers    some of its markers have T      W.mk x (0.5 + 0.5 x share of its markers that have T)
  with X     it has scene tag X              share of scenes with X that also have T
  marker X   some of its markers have X      share of scenes with such markers that have T
"Together" strengths (with X kinds) = share x W.tog x (1 + W.rare x how many times more often than T overall,
on a log scale: 16x or more = full), at most 0.95. The 2nd and 3rd strongest X of each kind count at W.second.
The first two of each are fixed strengths, not rates measured in the library: the library is exactly what is
incomplete (a tag used on scenes but not yet on markers would otherwise never be suggested for markers).
The "X" kinds are measured: they count only for tags X that come with T clearly more often than T comes
overall (lift). By default only the strongest X of each kind is used (tags that come together tend to say
the same thing twice). Ties are broken by the marker's rating (Marker Clusters' own), then the newest first.

The kinds are combined as "any of them" (noisy-or), so more independent evidence ranks higher.
With several tags chosen, the scores of the missing tags are multiplied (ties: their average).
Items that already have all the chosen tags are not candidates.

Nothing is cut off: every item that lacks one of the chosen tags is listed (narrow the list with the page's
filters); the evidence only decides the order. Items without any evidence come last.

Tags on the Exclude list (ignored tags) are never used as evidence ("with X" kinds).

Suggestions marked "not this" are remembered per target and tag combination (cache/pairing.json) and hidden,
or shown dimmed when asked for (to take one back).

No image similarity is used: every suggestion comes with reasons that can be checked by eye.
"""

# Weights (all adjustable on the page; these are the defaults)
DEFAULT_W = {
    "scene": 0.6,      # marker: its scene has T
    "sib": 0.7,        # marker: other markers of its scene have T (this when all of them do; about a third of it for one)
    "mk": 0.8,         # scene: its markers have T (this when all do; half of it for one)
    "tog": 1.0,        # "together" evidence: the measured share is multiplied by this
    "second": 0.0,     # the 2nd and 3rd strongest "together" tags of each kind also count, at this share
    "rare": 0.0,       # how much more a "together" tag counts when it comes with T many times more often than T overall
}
MIN_SUPPORT = 3        # a tag X is used only if at least this many items have it
MIN_TOGETHER = 2       # ... and at least this many of them have T
MIN_LIFT = 1.5         # "with X": the share with X must be this many times T's share overall
                       # (a tag on nearly everything, like "HD", says nothing about T)


def _rate(hit, n):
    """A share with a little smoothing toward 0, so 1 of 1 is not taken as certainty"""
    return hit / (n + 1.0)


def _cond(pairs, base):
    """pairs: {x: [items with x, of those having T]} -> {x: (share, lift)} for x passing support and lift"""
    out = {}
    for x, (n, h) in pairs.items():
        if n >= MIN_SUPPORT and h >= MIN_TOGETHER:
            r = _rate(h, n)
            if r >= MIN_LIFT * base:
                out[x] = (r, r / base if base > 0 else 99.0)
    return out


def weights(w):
    """The defaults with the given ones (0..1, "tog" 0..2) on top"""
    out = dict(DEFAULT_W)
    for k, v in (w or {}).items():
        if k in out:
            try:
                out[k] = max(0.0, min(2.0 if k == "tog" else 1.0, float(v)))
            except (TypeError, ValueError):
                pass
    return out


def _together(have, table, names, nm, label, W):
    """Evidence from tags that come with T: the strongest one, plus the next two at W["second"]"""
    import math
    cands = sorted(((table[x], x) for x in have if x in table), key=lambda c: -c[0][0])
    ev = []
    for i, ((rate, lift), x) in enumerate(cands[:3]):
        k = 1.0 if i == 0 else W["second"]
        if k <= 0 or W["tog"] <= 0:
            break
        boost = 1.0 + W["rare"] * min(1.0, math.log2(max(lift, 1.0)) / 4.0)   # 16x as often -> full boost
        p = min(0.95, rate * W["tog"] * boost) * k
        if p > 0:
            ev.append((p, f"{nm}: {label} {names.get(x, x)} ({_pct(rate)}{f', {lift:.0f}x' if W['rare'] > 0 else ''})"))
    return ev


def _noisy_or(ps):
    q = 1.0
    for p in ps:
        q *= 1.0 - max(0.0, min(1.0, p))
    return 1.0 - q


class MarkerStats:
    """Rates for one tag T over all markers (ignored tags are not used as X)"""
    def __init__(self, markers, by_scene, t, ignored=frozenset()):
        n = len(markers) or 1
        has = [t in m["tags"] for m in markers]
        self.base = sum(has) / n
        mx, sx = {}, {}
        for m, h in zip(markers, has):
            for x in set(m["tags"]):
                if x != t and x not in ignored:
                    e = mx.setdefault(x, [0, 0])
                    e[0] += 1
                    e[1] += h
            for x in set(m["scene_tags"]):
                if x != t and x not in ignored:
                    e = sx.setdefault(x, [0, 0])
                    e[0] += 1
                    e[1] += h
        self.with_tag = _cond(mx, self.base)
        self.with_scene_tag = _cond(sx, self.base)


class SceneStats:
    """Rates for one tag T over all scenes (mk: scene id -> its markers; ignored tags are not used as X)"""
    def __init__(self, scenes, mk, t, ignored=frozenset()):
        n = len(scenes) or 1
        has = [t in (s.get("tids") or []) for s in scenes]
        self.base = sum(has) / n
        sx, mx = {}, {}
        for s, h in zip(scenes, has):
            ms = mk.get(s["id"], [])
            for x in set(s.get("tids") or []):
                if x != t and x not in ignored:
                    e = sx.setdefault(x, [0, 0])
                    e[0] += 1
                    e[1] += h
            for x in {x for m in ms for x in m["tags"]}:
                if x != t and x not in ignored:
                    e = mx.setdefault(x, [0, 0])
                    e[0] += 1
                    e[1] += h
        self.with_tag = _cond(sx, self.base)
        self.with_marker_tag = _cond(mx, self.base)


def _pct(p):
    return f"{round(p * 100)}%"


def _order(out, rating):
    """Most likely first; ties: the average over the tags (an item with evidence for one of two tags comes
    before one with none), then higher rating, then newer (higher id)"""
    num = lambda i: int(i) if str(i).isdigit() else 0
    out.sort(key=lambda r: (-r["score"], -r["part"], -(rating.get(r["id"]) if rating.get(r["id"]) is not None else -1),
                            -num(r["id"])))
    return out


def recommend_markers(markers, tags, names, rating=None, only=None, ignored=frozenset(), W=None):
    """markers: [{id, scene_id, tags:[ids], scene_tags:[ids]}]; tags: chosen tag ids.
    Returns [{id, score, need:[tag ids], why:[text]}], most likely first"""
    tags = [str(t) for t in tags]
    by_scene = {}
    for m in markers:
        by_scene.setdefault(m["scene_id"], []).append(m)
    W = W or dict(DEFAULT_W)
    st = {t: MarkerStats(markers, by_scene, t, ignored) for t in tags}
    out = []
    for m in markers:
        if only is not None and m["id"] not in only:
            continue
        own, scn = set(m["tags"]), set(m["scene_tags"])
        need = [t for t in tags if t not in own]
        if not need:
            continue
        score, why, parts = 1.0, [], []
        for t in need:
            S, nm, ev = st[t], names.get(t, t), []
            if t in scn and W["scene"] > 0:
                ev.append((W["scene"], f"{nm}: on the scene"))
            others = [o for o in by_scene[m["scene_id"]] if o["id"] != m["id"]]
            sib = sum(1 for o in others if t in o["tags"])
            if sib and W["sib"] > 0:
                ev.append((W["sib"] * (0.36 + 0.64 * sib / len(others)), f"{nm}: {sib} of {len(others)} other markers of the scene"))
            ev += _together(own, S.with_tag, names, nm, "has", W)
            ev += _together(scn, S.with_scene_tag, names, nm, "scene has", W)
            p = _noisy_or([e[0] for e in ev])
            score *= p
            parts.append(p)
            why += [e[1] for e in sorted(ev, key=lambda e: -e[0])]
        out.append({"id": m["id"], "score": round(score, 4), "part": sum(parts) / len(parts), "need": need, "why": why})
    return _order(out, rating or {})


def recommend_scenes(scenes, markers, tags, names, rating=None, only=None, ignored=frozenset(), W=None):
    """scenes: [{id, tids:[ids]}]; markers as above. Returns [{id, score, need, why}], most likely first"""
    tags = [str(t) for t in tags]
    mk = {}
    for m in markers:
        mk.setdefault(str(m["scene_id"]), []).append(m)
    W = W or dict(DEFAULT_W)
    st = {t: SceneStats(scenes, mk, t, ignored) for t in tags}
    out = []
    for s in scenes:
        if only is not None and s["id"] not in only:
            continue
        own = set(s.get("tids") or [])
        need = [t for t in tags if t not in own]
        if not need:
            continue
        ms = mk.get(s["id"], [])
        mtags = {x for m in ms for x in m["tags"]}
        score, why, parts = 1.0, [], []
        for t in need:
            S, nm, ev = st[t], names.get(t, t), []
            hit = sum(1 for m in ms if t in m["tags"])
            if hit and W["mk"] > 0:
                ev.append((W["mk"] * (0.5 + 0.5 * hit / len(ms)), f"{nm}: {hit} of its {len(ms)} markers"))
            ev += _together(own, S.with_tag, names, nm, "has", W)
            ev += _together(mtags, S.with_marker_tag, names, nm, "a marker has", W)
            p = _noisy_or([e[0] for e in ev])
            score *= p
            parts.append(p)
            why += [e[1] for e in sorted(ev, key=lambda e: -e[0])]
        out.append({"id": s["id"], "score": round(score, 4), "part": sum(parts) / len(parts), "need": need, "why": why})
    return _order(out, rating or {})


class Dismissed:
    """Suggestions marked "not this", per target ("markers" / "scenes") and tag combination (cache/pairing.json)"""
    def __init__(self, root):
        from pathlib import Path
        import json
        self.path = Path(root) / "pairing.json"
        try:
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.data = {}
        self.data.setdefault("dismissed", {"markers": {}, "scenes": {}})

    @staticmethod
    def key(tags):
        return "+".join(sorted(str(t) for t in tags))

    def get(self, target, tags):
        return set(self.data["dismissed"].get(target, {}).get(self.key(tags), []))

    def change(self, target, tags, ids, undo=False):
        import json
        d = self.data["dismissed"].setdefault(target, {})
        k = self.key(tags)
        cur = set(d.get(k, []))
        cur = cur - set(map(str, ids)) if undo else cur | set(map(str, ids))
        if cur:
            d[k] = sorted(cur)
        else:
            d.pop(k, None)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)
        return len(cur)

