"""
Tuned image space for Auto and sprite search

CLIP image vectors are mapped into a space tuned on hand-sorted examples, so pictures that look alike to a
person (pose, framing, outfit...) come closer than in plain CLIP. The mapping is a fixed set of numbers in
tuned_space.npz next to this file; nothing is learned on your PC.

- Only for the image model it was made with (the file says which). Any other model: plain CLIP, as before.
- Delete tuned_space.npz to go back to plain CLIP.
- Words (Look) always use plain CLIP: words cannot be placed in the tuned space.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
FILE = HERE / "tuned_space.npz"


class Tuned:
    def __init__(self, path: Path):
        with np.load(path, allow_pickle=False) as z:
            self.model, self.pretrained = str(z["model"]), str(z["pretrained"])
            self.TV, self.C, self.b = z["TV"].astype(np.float32), z["C"].astype(np.float32), z["b"].astype(np.float32)
            self.has, self.w, self.off = z["has"].astype(bool), z["w"].astype(np.float32), z["off"].astype(int)
            self.mu, self.W = z["mu"].astype(np.float32), z["W"].astype(np.float32)
        self.key = hashlib.sha1(path.read_bytes()).hexdigest()[:12]
        self.dims = int(len(self.TV) + self.W.shape[1])

    def _probs(self, V, a, e):
        """One facet's value probabilities: plain CLIP guesses, mixed with the learned ones by trust w."""
        S = V @ self.TV[a:e].T * 100.0
        S -= S.max(axis=1, keepdims=True)
        Pz = np.exp(S); Pz /= Pz.sum(axis=1, keepdims=True)
        tr = np.flatnonzero(self.has[a:e])
        if not len(tr):
            return Pz
        P = np.zeros_like(Pz)
        for j in tr:
            p = 1.0 / (1.0 + np.exp(-(V @ self.C[a + j] + self.b[a + j])))
            P[:, j] = self.w[a + j] * p + (1.0 - self.w[a + j]) * Pz[:, j]
        un = [j for j in range(e - a) if j not in set(tr.tolist())]
        if un:
            rest = Pz[:, un] / np.maximum(Pz[:, un].sum(axis=1, keepdims=True), 1e-12)
            P[:, un] = rest * (0.5 * (1.0 - P[:, tr].max(axis=1)))[:, None]
        return P / np.maximum(P.sum(axis=1, keepdims=True), 1e-12)

    def __call__(self, V):
        """CLIP vectors (n, 512) or (n, frames, 512) -> tuned vectors (unit length)."""
        V = np.asarray(V, np.float32)
        if V.ndim == 3:
            n, k, d = V.shape
            return self(V.reshape(-1, d)).reshape(n, k, -1)
        V = V / np.maximum(np.linalg.norm(V, axis=1, keepdims=True), 1e-12)
        F = np.hstack([self._probs(V, a, e) for a, e in zip(self.off[:-1], self.off[1:])])
        F /= np.maximum(np.linalg.norm(F, axis=1, keepdims=True), 1e-12)
        M = (V - self.mu) @ self.W
        M /= np.maximum(np.linalg.norm(M, axis=1, keepdims=True), 1e-12)
        return (np.hstack([F, M]) / np.sqrt(2.0)).astype(np.float32)


def load(model, pretrained):
    """The tuned space for this image model, or None (no file, another model, or a broken file)."""
    if not FILE.exists():
        return None
    try:
        t = Tuned(FILE)
    except Exception:
        return None
    return t if (t.model, t.pretrained) == (model, pretrained) else None


def sprite_view(idx, tuned, cache_dir):
    """The sprite index with its frames in the tuned space: converted once, then kept in memory and on disk
    (cache/sprites/<model>/tuned_<file>.npy, rebuilt when the sprite index or tuned_space.npz changes)."""
    import copy
    import time
    got = getattr(idx, "_tuned", None)
    if got is None or got[0] != tuned.key:
        d = Path(cache_dir)
        tag = f"{tuned.key}_{len(idx.V)}_{int(getattr(idx, 'mtime', 0))}"
        f = d / f"tuned_{tag}.npy"
        U = None
        if f.exists():
            try:
                U = np.load(f, mmap_mode=None)
                if U.shape != (len(idx.V), tuned.dims):
                    U = None
            except Exception:
                U = None
        if U is None:
            t = time.time()
            U = np.empty((len(idx.V), tuned.dims), np.float16)
            for i in range(0, len(idx.V), 20000):
                U[i:i + 20000] = tuned(idx.V[i:i + 20000].astype(np.float32))
            for old in d.glob("tuned_*.npy"):   # one kept: the current one
                try:
                    old.unlink()
                except OSError:
                    pass
            tmp = d / f"tuned_{tag}.tmp.npy"
            np.save(tmp, U)
            tmp.replace(f)
            print(f"Sprite frames moved into the tuned space: {len(U)} frames ({time.time() - t:.1f}s, once)", flush=True)
        idx._tuned = got = (tuned.key, U)
    w = copy.copy(idx)
    w.V = got[1]
    return w
