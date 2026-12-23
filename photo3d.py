"""Outside photos of a unit: works out from where a photo was taken, so it can be laid on the product's shape.

A pose is [rx, ry, rz, tx, ty, tz, f]: turn (rotation vector) and move (mm) from product to camera, focal length in
pixels of the saved photo. Camera: x right, y down, z away. The shapes are data/models/<CODE>.bin.gz (not on GitHub).
"""
import gzip, json, math, os, struct, threading

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # the cores work on different tries at the same time (see many)
from concurrent.futures import ThreadPoolExecutor

import cv2
import numba as nb
import numpy as np
from scipy.optimize import least_squares, minimize

from sides import SIDES  # noqa: E402
_once, _refs_lock = threading.Lock(), threading.Lock()
_pool, _own = ThreadPoolExecutor(max(2, min(8, os.cpu_count() or 4))), threading.local()


def many(fn, items):
    """The same work for many tries, one try per core. fn itself must not call many."""
    items = list(items)
    return [fn(a) for a in items] if len(items) < 2 else list(_pool.map(fn, items))


DIR = {"front": (0, .1), "back": (math.pi, .1), "left": (-math.pi / 2, .1), "right": (math.pi / 2, .1), "top": (0, 1.5), "bottom": (0, -1.5)}
CABLE = {"CRADLE"}  # a cable hangs out of it: not part of the shape
PLAIN = 4.5  # below this a side has too little on it to compare
LOCK = threading.Lock()  # one photo at a time: the PC stays free for the rest of the website
_models, _refs = {}, {}


def load(path):
    """The product's shape (triangles, colours, stickers) from the 3D file."""
    key = (path, os.path.getmtime(path))
    if key in _models:
        return _models[key]
    b = gzip.open(path).read()
    n = struct.unpack("<I", b[:4])[0]
    M, o = json.loads(b[4:4 + n]), (4 + n + 3) & ~3
    V, T, C, K, at = [], [], [], [], 0
    for i, m in M["inst"]:
        p = M["parts"][i]
        ix = np.frombuffer(b, "<u4" if p["it"] else "<u2", p["ic"], o + M["vbytes"] + p["i"]).astype(np.int64).reshape(-1, 3)
        v = np.frombuffer(b, np.uint8, (ix.max() + 1) * 12, o + p["v"]).reshape(-1, 12)
        q = v[:, :6].copy().view("<u2").reshape(-1, 3) * p["q"][3] + np.array(p["q"][:3])
        q = (np.c_[q, np.ones(len(q))] @ np.array(m).reshape(4, 4))[:, :3] * 1000
        V.append(q); T.append(ix + at); at += len(q)
        C.append(np.tile(p["c"], (len(ix), 1))); K.append(np.full(len(ix), p["k"]))
    a = o + M["vbytes"] + M["ibytes"]
    tex = cv2.imdecode(np.frombuffer(b[a:a + M["pbytes"]], np.uint8), -1)
    out = dict(V=np.concatenate(V), T=np.concatenate(T), C=np.concatenate(C).astype(np.float32), K=np.concatenate(K).astype(np.float32),
               tex=tex, dec=[(d["at"], d["pl"], d["lim"]) for d in M["decals"]], c=np.array(M["center"]) * 1000,
               h=np.array(M["half"]) * 1000, mip={})
    _models.clear() if len(_models) > 8 else None
    _models[key] = out
    return out


@nb.njit(cache=True, nogil=True)
def _raster(c, T, f, w, h, Z, I):
    n = len(c)
    X, Y, Q = np.empty(n), np.empty(n), np.empty(n)
    for i in range(n):
        Q[i] = 1 / c[i, 2] if c[i, 2] >= 5 else 0.
        X[i] = c[i, 0] * Q[i] * f + w / 2; Y[i] = c[i, 1] * Q[i] * f + h / 2
    for top, end in ((0, h),):
        for t in range(len(T)):
            a, b, d = T[t]
            i0 = Q[a]; i1 = Q[b]; i2 = Q[d]
            if i0 == 0 or i1 == 0 or i2 == 0:
                continue
            y0 = Y[a]; y1 = Y[b]; y2 = Y[d]
            lo = max(top, int(np.ceil(min(y0, y1, y2) - .5))); hi = min(end - 1, int(max(y0, y1, y2) - .5))
            if lo > hi:
                continue
            x0 = X[a]; x1 = X[b]; x2 = X[d]
            A = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            if abs(A) < 1e-9:
                continue
            # the shares of the three corners change evenly along a row: the part of the row inside the triangle is known at once
            du = (y1 - y2) / A; dv = (y2 - y0) / A; dz = du * i0 + dv * i1 - (du + dv) * i2
            le = max(0, int(np.ceil(min(x0, x1, x2) - .5))); ri = min(w - 1, int(max(x0, x1, x2) - .5))
            for y in range(lo, hi + 1):
                py = y + .5; px = le + .5
                u = ((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / A
                v = ((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / A
                g0 = 0.; g1 = float(ri - le)
                for p, q in ((u, du), (v, dv), (1 - u - v, -du - dv)):
                    if q > 1e-12:
                        g0 = max(g0, (-1e-6 - p) / q)
                    elif q < -1e-12:
                        g1 = min(g1, (-1e-6 - p) / q)
                    elif p < -1e-6:
                        g1 = -1.
                if g1 < g0:
                    continue
                a0 = int(np.ceil(g0)); z = u * i0 + v * i1 + (1 - u - v) * i2 + a0 * dz
                for x in range(le + a0, le + int(g1) + 1):
                    if z > Z[y, x]:
                        Z[y, x] = z; I[y, x] = t
                    z += dz


@nb.njit(cache=True, nogil=True)
def _place(Z, I, R, t, f, W):
    """The point on the product under each pixel (mm); returns the mean distance."""
    h, w = I.shape
    far, cnt = np.zeros(h), np.zeros(h)
    for y in range(h):
        for x in range(w):
            if I[y, x] >= 0:
                z = 1 / Z[y, x]
                a = (x + .5 - w / 2) / f * z - t[0]; b = (y + .5 - h / 2) / f * z - t[1]; c = z - t[2]
                for i in range(3):
                    W[y, x, i] = a * R[0, i] + b * R[1, i] + c * R[2, i]
                far[y] += z; cnt[y] += 1
    return far.sum() / max(1., cnt.sum())


@nb.njit(cache=True, nogil=True)
def _colour(W, I, N, C, col):
    for y in range(I.shape[0]):
        for x in range(I.shape[1]):
            if I[y, x] >= 0:
                for i in range(3):
                    col[y, x, i] = C[I[y, x], i]


@nb.njit(cache=True, nogil=True)
def _sticker(W, I, N, K, at, pl, lim, tex, zoom, col):
    ax, s = lim[0], lim[1]
    th, tw = tex.shape[:2]
    for y in range(I.shape[0]):
        for x in range(I.shape[1]):
            t = I[y, x]
            if t < 0 or K[t] != lim[3]:
                continue
            up = N[t, 0] * s if ax < .5 else N[t, 2] * s if ax < 1.5 else N[t, 1] * s
            if up <= .8:
                continue
            a0 = ((-W[y, x, 2] * s if ax < .5 else W[y, x, 0] * s if ax < 1.5 else W[y, x, 0]) - pl[0]) * pl[2]
            a1 = -((-W[y, x, 2] if ax > 1.5 else W[y, x, 1]) - pl[1]) * pl[2]
            if a0 <= 0 or a1 <= 0 or a0 >= at[3] or a1 >= lim[2]:
                continue
            u = min(max((at[0] + a0 * at[2]) * zoom, 0.), tw - 1.001); v = min(max((at[1] + a1 * at[2]) * zoom, 0.), th - 1.001)
            i = int(u); j = int(v); p = u - i; q = v - j
            al = 0.
            px = np.zeros(4)
            for k in range(4):
                px[k] = ((tex[j, i, k] * (1 - p) + tex[j, i + 1, k] * p) * (1 - q) + (tex[j + 1, i, k] * (1 - p) + tex[j + 1, i + 1, k] * p) * q) / 255
            al = px[3]
            for k in range(3):
                col[y, x, k] = col[y, x, k] * (1 - al) + px[2 - k] * al


@nb.njit(cache=True, nogil=True)
def _light(W, I, N, eye, col, out):
    L = np.array([.35, .85, .4])
    for y in range(I.shape[0]):
        for x in range(I.shape[1]):
            t = I[y, x]
            if t < 0:
                continue
            a = eye[0] - W[y, x, 0]; b = eye[1] - W[y, x, 1]; c = eye[2] - W[y, x, 2]
            g = (N[t, 0] * a + N[t, 1] * b + N[t, 2] * c) / np.sqrt(a * a + b * b + c * c)
            l = (N[t, 0] * L[0] + N[t, 1] * L[1] + N[t, 2] * L[2]) * (1. if g > 0 else -1. if g < 0 else 0.)
            sh = .5 + .35 * max(l, 0.) + .25 * abs(g)
            for k in range(3):
                out[y, x, 2 - k] = int(min(max(col[y, x, k] * sh, 0.), 1.) * 255)


def shadow(m, v, w, h):
    """Only where the product is in the picture, from a simpler shape: quick, for trying many positions."""
    if "low" not in m:
        q, i = np.unique(np.round(m["V"] / 2.5).astype(np.int64), axis=0, return_inverse=True)
        t = i.ravel()[m["T"]]
        t = t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]
        m["low"] = q * 2.5, t[np.unique(np.sort(t, 1), axis=0, return_index=True)[1]]
    Z, I = np.zeros((h, w)), np.full((h, w), -1, np.int32)
    _raster(m["low"][0] @ rmat(v[:3]).T + np.asarray(v[3:6], float), m["low"][1], float(v[6]), w, h, Z, I)
    return I >= 0


def rmat(r):
    return cv2.Rodrigues(np.asarray(r, float))[0]


def normals(m):
    if "N" not in m:
        X, T = m["V"], m["T"]
        n = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
        m["N"] = n / np.maximum(np.linalg.norm(n, axis=1), 1e-9)[:, None]
    return m["N"]


def render(m, v, w, h, colour=True):
    """The shape as the camera would see it: picture, point on the product under each pixel (mm), triangle (-1 = none)."""
    R, t, f = rmat(v[:3]), np.asarray(v[3:6], float), float(v[6])
    Z, I = np.zeros((h, w)), np.full((h, w), -1, np.int32)
    _raster(m["V"] @ R.T + t, m["T"], f, w, h, Z, I)
    W = np.zeros((h, w, 3))
    far = _place(Z, I, R, t, f, W)
    if not colour or not far:
        return None, W, I
    N, col = normals(m), np.zeros((h, w, 3), np.float32)
    _colour(W, I, N, m["C"], col)
    for at, pl, lim in m["dec"]:
        step = min((1, 1.5, 2, 3, 4, 6, 9), key=lambda a: abs(a - far / f * at[2]))  # the sticker as blurred as it is seen from there
        with _once:  # made once, not by every core
            tex = m["mip"].get(step)
            if tex is None:
                small = 1 / int(step)
                tex = m["tex"] if step == 1 else cv2.GaussianBlur(m["tex"], (0, 0), step / 2.2)
                tex = m["mip"][step] = (cv2.resize(tex, None, fx=small, fy=small, interpolation=cv2.INTER_AREA) if small < 1 else tex), tex.shape[1]
        _sticker(W, I, N, m["K"], np.array(at, float), np.array(pl, float), np.array(lim, float), tex[0], tex[0].shape[1] / tex[1], col)
    out = np.full((h, w, 3), 140, np.uint8)
    _light(W, I, N, -t @ R, col, out)
    return out, W, I


def look(m, yaw, pitch, dist, f, roll=0.):
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    r, fw = np.array([cy, 0, -sy]), -np.array([sy * cp, sp, cy * cp])
    R = np.stack([r, np.cross(fw, r), fw])
    c, s = math.cos(roll), math.sin(roll)
    R = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]]) @ R
    return np.r_[cv2.Rodrigues(R)[0].ravel(), np.array([0, 0, dist]) - R @ m["c"], f]


def project(v, X, w, h):
    c = np.asarray(X, float) @ rmat(v[:3]).T + v[3:6]
    z = np.maximum(c[:, 2], 1)
    return c[:, :2] / z[:, None] * v[6] + [w / 2, h / 2]


def solve(v, X, p, w, h, f0, scale=2.):
    fun = lambda q: np.r_[(project(q, X, w, h) - p).ravel(), (q[6] / f0 - 1) * 60 * math.sqrt(len(X))]
    return least_squares(fun, v, loss="soft_l1", f_scale=scale, x_scale=np.array([.01] * 3 + [1.] * 3 + [5.]), max_nfev=60).x


# ---- finding the same details in two pictures
def _tools():  # each core its own: they cannot be shared
    if not hasattr(_own, "sift"):
        _own.clahe, _own.sift = cv2.createCLAHE(2., (8, 8)), cv2.SIFT_create(9000, contrastThreshold=.012, edgeThreshold=14)
    return _own


def feat(im):
    k, d = _tools().sift.detectAndCompute(_tools().clahe.apply(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)), None)
    if d is None:
        return np.zeros((0, 2)), np.zeros((0, 128), np.float32)
    return np.array([a.pt for a in k]) + .5, np.sqrt(d / np.maximum(d.sum(1, keepdims=True), 1e-9)).astype(np.float32)


def on_shape(m, im, v):
    """Details of a picture whose pose is known, each with its place on the product (mm)."""
    h, w = im.shape[:2]
    _, W, I = render(m, v, w, h, False)
    k, d = feat(im)
    i = np.clip(k.astype(int), 0, [w - 1, h - 1])
    ok = cv2.erode((I >= 0).astype(np.uint8), np.ones((5, 5)))[i[:, 1], i[:, 0]] > 0
    return W[i[ok, 1], i[ok, 0]].astype(np.float32), d[ok]


def face(m, side):
    """Corners of the box around the product on one side (mm)."""
    ax, up = dict(front=(2, 1), back=(2, -1), left=(0, -1), right=(0, 1), top=(1, 1), bottom=(1, -1))[side]
    s = np.array([[a, b, c] for a in (-1, 1) for b in (-1, 1) for c in (-1, 1)])
    return m["c"] + m["h"] * s[s[:, ax] == up]


def drawn_refs(path, code, side):
    """Details of the shape itself, seen from around one side (made once, then kept)."""
    with _refs_lock:  # two photos can be worked on at the same time
        return _drawn_refs(path, code, side)


def _drawn_refs(path, code, side):
    key = (path, os.path.getmtime(path), side)
    if key not in _refs:
        keep = os.path.join(os.path.dirname(path), "known", f"{code}-{side}-{int(key[1])}-2.npz")  # made once, kept on disk
        try:
            with np.load(keep) as a:
                got = [(a[f"X{i}"], a[f"d{i}"].astype(np.float32) / 255) for i in range(6)]
        except Exception:
            got = None
        if len(_refs) >= 23:
            _refs.pop(next(iter(_refs)))
        if got:
            _refs[key] = got
            return got
        m, (y, p), r, out = load(path), DIR[side], 0, []
        r = np.linalg.norm(m["h"])
        for dy, dp in ((0, 0), (-.4, .1), (.4, .1), (0, .35), (-.4, .4), (.4, .4)):
            v = look(m, y + dy, max(-1.55, min(1.55, p + dp)), r * 3.2, 1000)
            q = project(v, face(m, side), 1000, 1000) - 500
            v[6] *= 440 / np.abs(q - (q.max(0) + q.min(0)) / 2).max()
            z = (rmat(v[:3]) @ face(m, side).mean(0) + v[3:6])[2]
            v[3:5] -= (project(v, face(m, side), 1000, 1000).mean(0) - 500) * z / v[6]  # the side in the middle
            out.append(on_shape(m, render(m, v, 1000, 1000)[0], v))
        out = [(X, np.round(d * 255).astype(np.uint8)) for X, d in out]
        try:
            os.makedirs(os.path.dirname(keep), exist_ok=True)
            np.savez(keep, **{f"{n}{i}": a for i, o in enumerate(out) for n, a in zip("Xd", o)})
        except OSError:
            pass
        _refs[key] = [(X, d.astype(np.float32) / 255) for X, d in out]
    return _refs[key]


@nb.njit(cache=True, nogil=True)
def _two_best(D):
    n = len(D)
    j, s = np.zeros((n, 2), np.int64), np.full((n, 2), -1., np.float32)
    for a in range(n):
        for b in range(D.shape[1]):
            x = D[a, b]
            if x > s[a, 1]:
                if x > s[a, 0]:
                    s[a, 1] = s[a, 0]; j[a, 1] = j[a, 0]; s[a, 0] = x; j[a, 0] = b
                else:
                    s[a, 1] = x; j[a, 1] = b
    return j, s


@nb.njit(cache=True, nogil=True, fastmath=True)
def _near_best(k, d, kq, dq, rad):
    """For every detail the most similar one of the other picture within reach."""
    n = len(k)
    j, s = np.zeros(n, np.int64), np.full(n, -1., np.float32)
    for a in range(n):
        for b in range(len(kq)):
            if (k[a, 0] - kq[b, 0]) ** 2 + (k[a, 1] - kq[b, 1]) ** 2 <= rad * rad:
                x = np.float32(0)
                for i in range(d.shape[1]):
                    x += d[a, i] * dq[b, i]
                if x > s[a]:
                    s[a] = x; j[a] = b
    return j, s


def match(X, d, kq, dq, f, w, h):
    if len(d) < 8 or len(dq) < 8:
        return []
    j, s = _two_best(dq @ d.T)
    e = np.sqrt(np.maximum(2 - 2 * s, 0))
    g = e[:, 0] < .85 * e[:, 1]
    P, p = X[j[g, 0]].astype(float), kq[g].astype(float)
    if len(P) < 8 or len(np.unique(np.round(P), axis=0)) < 7:
        return []
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.]])
    tol, out = max(4., .006 * max(w, h)), []

    def keep(v):
        if not np.isfinite(v).all():
            return
        for lim in (2.5 * tol, tol):
            e = np.linalg.norm(project(v, P, w, h) - p, axis=1) < lim
            if e.sum() < 7 or len(np.unique(np.round(P[e]), axis=0)) < 6:
                return
            v = solve(v, P[e], p[e], w, h, f)
        if v[5] > 0 and np.isfinite(v).all():
            e = np.linalg.norm(project(v, P, w, h) - p, axis=1) < tol
            out.append((int(e.sum()), v, P[e], p[e]))
    # flat: most details of a side lie on one plane. The picture of a plane first, then its two possible tilts
    c = np.median(P, 0)
    n = np.linalg.svd(P[np.abs(P - c).max(1) < 400] - c, full_matrices=False)[2][2]
    d0 = (P - c) @ n
    flat = np.abs(d0 - np.median(d0)) < 4
    if flat.sum() >= 8:
        c = P[flat].mean(0)
        U = np.linalg.svd(P[flat] - c, full_matrices=False)[2]
        U[2] = np.cross(U[0], U[1])
        A, q = (P[flat] - c) @ U.T, p[flat]
        cv2.setRNGSeed(7)
        H, inl = cv2.findHomography(A[:, :2].copy(), q.copy(), cv2.USAC_MAGSAC, tol, maxIters=8000, confidence=.9999)
        if H is not None and inl.sum() >= 7:
            i = inl.ravel() > 0
            A[:, 2] = 0
            try:
                _, R, T, _ = cv2.solvePnPGeneric(A[i], q[i], K, None, flags=cv2.SOLVEPNP_IPPE)
            except cv2.error:
                R, T = (), ()
            for a, t in zip(R, T):
                R1 = rmat(a.ravel()) @ U
                keep(np.r_[cv2.Rodrigues(R1)[0].ravel(), t.ravel() - R1 @ c, f])
    try:
        ok, r, t, inl = cv2.solvePnPRansac(P, p, K, None, iterationsCount=700, reprojectionError=2 * tol, confidence=.999, flags=cv2.SOLVEPNP_EPNP)
        if ok and inl is not None and len(inl) >= 8 and t[2, 0] > 0:
            keep(np.r_[r.ravel(), t.ravel(), f])
    except cv2.error:
        pass
    return out


def fine(m, im, v, f0, rounds=3):
    """Small patches of the drawn shape are looked for in the photo close to where they should be; then the pose is
    worked out again from all of them. Works on connectors, slots and edges too, not only on prints."""
    h, w = im.shape[:2]
    g = _tools().clahe.apply(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
    big = max(w, h)
    for r in range(rounds):
        d, W, I = render(m, v, w, h)
        if d is None:
            return v, 0
        d = _tools().clahe.apply(cv2.cvtColor(d, cv2.COLOR_BGR2GRAY))
        ok = cv2.erode((I >= 0).astype(np.uint8), np.ones((9, 9)))
        k = cv2.goodFeaturesToTrack(d, 260, .01, big * .012, mask=ok, blockSize=7)
        if k is None:
            return v, 0
        a, reach = int(big * .014), int(big * (.022, .012, .007)[min(r, 2)])
        A, B = [], []
        for x, y in k[:, 0].astype(int):
            if min(x, y) < a or x + a >= w or y + a >= h:
                continue
            t = d[y - a:y + a + 1, x - a:x + a + 1]
            x0, y0 = max(0, x - a - reach), max(0, y - a - reach)
            z = g[y0:y + a + reach + 1, x0:x + a + reach + 1]
            c = cv2.matchTemplate(z, t, cv2.TM_CCOEFF_NORMED)
            _, best, _, at = cv2.minMaxLoc(c)
            if best > .6:
                q = np.array(at, float)
                for j in (0, 1):  # between the pixels
                    i = at[j]
                    if 0 < i < c.shape[1 - j] - 1:
                        l, o, u = (c[at[1], i + e] if j == 0 else c[i + e, at[0]] for e in (-1, 0, 1))
                        q[j] += .5 * (l - u) / min(l - 2 * o + u, -1e-6)
                A.append(W[y, x]); B.append(q + [x0 + a + .5, y0 + a + .5])
        if len(A) < 12:
            return v, 0
        A, B = np.array(A), np.array(B)
        u = solve(v, A, B, w, h, f0, 1.5)
        e = np.linalg.norm(project(u, A, w, h) - B, axis=1)
        i = e < max(3., .004 * big)
        if i.sum() < 12 or not np.isfinite(u).all():
            return v, 0
        v = solve(u, A[i], B[i], w, h, f0, 1.)
    return v, int(i.sum())


def grow(m, v, kq, dq, f0, w, h, n, P):
    """Draw the shape from the pose found so far and look again, near the expected places: more details, spread wider."""
    rad = .035 * max(w, h)
    for _ in range(3):
        im, W, I = render(m, v, w, h)
        if im is None:
            break
        k, d = feat(im)
        i = np.clip(k.astype(int), 0, [w - 1, h - 1])
        ok = I[i[:, 1], i[:, 0]] >= 0
        k, d, X = k[ok], d[ok], W[i[ok, 1], i[ok, 0]]
        if len(k) < 8:
            break
        j, s = _near_best(k, d, kq, dq, rad)
        g = (s > .74) & (_near_best(kq, dq, k, d, rad)[0][j] == np.arange(len(k)))
        if g.sum() < 8:
            break
        A, p = X[g], kq[j[g]]
        v2 = solve(v, A, p, w, h, f0, 3.)
        e = np.linalg.norm(project(v2, A, w, h) - p, axis=1) < max(2.5, .003 * max(w, h))
        if e.sum() < 8:
            break
        v2 = solve(v2, A[e], p[e], w, h, f0, 1.5)
        v, n, P = v2, int(e.sum()), A[e]
        rad = max(.008 * max(w, h), rad * .6)
    return n, v, P


def spread(m, v, P, w, h):
    """How much of the visible product the matched details cover (0 to 1): a match on one sticker alone is not enough."""
    _, _, I = render(m, np.r_[v[:6], v[6] / 4], w // 4, h // 4, False)
    a = (I >= 0).sum()
    hull = cv2.contourArea(cv2.convexHull((project(v, P, w, h) / 4).astype(np.float32)))
    return float(hull / a) if a > 50 else 0.


@nb.njit(cache=True, nogil=True)
def _folds(W, I, N, r, tz, e, out):
    h, w = I.shape
    z = np.full((h, w), 1e5)
    for y in range(h):
        for x in range(w):
            if I[y, x] >= 0:
                z[y, x] = W[y, x, 0] * r[0] + W[y, x, 1] * r[1] + W[y, x, 2] * r[2] + tz
    for y in range(h):
        for x in range(w):
            for dy, dx in ((1, 0), (0, 1)):
                j = y + dy; i = x + dx
                if j >= h or i >= w:
                    continue
                a = I[y, x]; b = I[j, i]
                if a < 0 and b < 0:
                    continue
                jump = abs(z[y, x] - z[j, i]) > 6
                if jump and a >= 0 and b >= 0:  # a slanted surface far away also changes much per pixel, but evenly (in 1/z)
                    p = 2 / z[y, x] - 1 / z[j, i]; q = 2 / z[j, i] - 1 / z[y, x]
                    if y >= dy and x >= dx and I[y - dy, x - dx] >= 0 and abs(p - 1 / z[y - dy, x - dx]) * z[y, x] ** 2 < 3:
                        jump = False
                    elif j + dy < h and i + dx < w and I[j + dy, i + dx] >= 0 and abs(q - 1 / z[j + dy, i + dx]) * z[y, x] ** 2 < 3:
                        jump = False
                if a >= 0:
                    fold = b >= 0 and N[a, 0] * N[b, 0] + N[a, 1] * N[b, 1] + N[a, 2] * N[b, 2] < .82
                    if (jump or fold) and z[y, x] <= z[j, i]:
                        e[y, x] = True
                    if b < 0:
                        out[y, x] = True
                if b >= 0:
                    if jump and z[j, i] < z[y, x]:
                        e[j, i] = True
                    if a < 0:
                        out[j, i] = True


def lines(m, v, w, h):
    """Lines of the shape as seen by the camera (outer edge, folds, sticker prints): place on the product, picture position, direction."""
    im, W, I = render(m, v, w, h)
    if im is None:
        return None
    ok = I >= 0
    e, out = np.zeros((h, w), bool), np.zeros((h, w), bool)
    _folds(W, I, normals(m), rmat(v[:3])[2].copy(), float(v[5]), e, out)
    e |= (cv2.Canny(im, 70, 160) > 0) & ok
    y, x = np.where(e | out)
    if len(x) < 30:
        return None
    g = cv2.GaussianBlur((e | out).astype(np.float32), (0, 0), 1.6)
    gx, gy = cv2.Sobel(g, 5, 2, 0)[y, x], cv2.Sobel(g, 5, 0, 2)[y, x]
    gm = cv2.Sobel(g, 5, 1, 1)[y, x]
    a = .5 * np.arctan2(2 * gm, gx - gy) + np.pi / 2  # across the line
    return W[y, x], np.c_[x, y] + .5, np.c_[np.cos(a), np.sin(a)], out[y, x]


def photo_edges(im, mask, size):
    """Edges of a photo at one size, by direction, as distance to the nearest one."""
    k = size / max(im.shape[:2])
    s = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    g = cv2.GaussianBlur(_tools().clahe.apply(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)), (0, 0), 1.2)
    E = cv2.Canny(g, 25, 70) > 0
    lab = cv2.GaussianBlur(cv2.cvtColor(s, cv2.COLOR_BGR2LAB), (0, 0), 1.2)
    for c in (1, 2):
        E |= cv2.Canny(lab[..., c], 18, 45) > 0
    gx, gy = cv2.Sobel(g, 5, 1, 0), cv2.Sobel(g, 5, 0, 1)
    a = np.arctan2(gy, gx) % np.pi
    M = cv2.resize(mask, (s.shape[1], s.shape[0]), interpolation=cv2.INTER_AREA)
    near = cv2.dilate((M > 100).astype(np.uint8), np.ones((3, 3)), iterations=max(2, size // 60)) > 0
    E &= near
    mo = cv2.morphologyEx((M > 127).astype(np.uint8), cv2.MORPH_GRADIENT, np.ones((3, 3))) > 0
    D = []
    for b in range(8):
        d = np.abs((a - b * np.pi / 8 + np.pi / 2) % np.pi - np.pi / 2)
        D.append(cv2.distanceTransform((~(E & (d < .33))).astype(np.uint8), cv2.DIST_L2, 5))
    return k, s.shape[:2], np.stack(D), cv2.distanceTransform((~mo).astype(np.uint8), cv2.DIST_L2, 5)


def _look_up(D, b, p):
    h, w = D.shape[-2:]
    x, y = np.clip(p[:, 0] - .5, 0, w - 1.01), np.clip(p[:, 1] - .5, 0, h - 1.01)
    i, j = x.astype(int), y.astype(int)
    u, t = x - i, y - j
    g = (lambda a, c: D[b, a, c]) if D.ndim == 3 else (lambda a, c: D[a, c])
    return (g(j, i) * (1 - u) + g(j, i + 1) * u) * (1 - t) + (g(j + 1, i) * (1 - u) + g(j + 1, i + 1) * u) * t


@nb.njit(cache=True, nogil=True)
def _at(D, b, x, y):
    h, w = D.shape[1:]
    x = min(max(x - .5, 0.), w - 1.01); y = min(max(y - .5, 0.), h - 1.01)
    i = int(x); j = int(y); u = x - i; t = y - j
    return (D[b, j, i] * (1 - u) + D[b, j, i + 1] * u) * (1 - t) + (D[b, j + 1, i] * (1 - u) + D[b, j + 1, i + 1] * u) * t


@nb.njit(cache=True, nogil=True)
def _far(q, R, X, b, out, wt, D, O, w, h, lim, f0):
    """How far the lines of the shape are from the edges of the photo, weighted (for least squares)."""
    n = len(X)
    e = np.zeros(2 * n + 1)
    for i in range(n):
        z = max(R[2, 0] * X[i, 0] + R[2, 1] * X[i, 1] + R[2, 2] * X[i, 2] + q[5], 1.)
        x = (R[0, 0] * X[i, 0] + R[0, 1] * X[i, 1] + R[0, 2] * X[i, 2] + q[3]) / z * q[6] + w / 2
        y = (R[1, 0] * X[i, 0] + R[1, 1] * X[i, 1] + R[1, 2] * X[i, 2] + q[4]) / z * q[6] + h / 2
        e[i] = min(_at(D, b[i], x, y), lim) / lim * wt[i]
        if out[i]:
            e[n + i] = min(_at(O, 0, x, y), 2 * lim) / (2 * lim) * wt[i] * .5
    e[2 * n] = (q[6] / f0 - 1) * 40
    return e


@nb.njit(cache=True, nogil=True)
def _rod(r):
    a = np.sqrt(r[0] ** 2 + r[1] ** 2 + r[2] ** 2)
    K = np.array([[0., -r[2], r[1]], [r[2], 0., -r[0]], [-r[1], r[0], 0.]])
    if a < 1e-9:
        return np.eye(3) + K
    s, c = np.sin(a) / a, (1 - np.cos(a)) / a ** 2
    R = np.eye(3)
    for i in range(3):
        for j in range(3):
            R[i, j] += s * K[i, j] + c * (K[i, 0] * K[0, j] + K[i, 1] * K[1, j] + K[i, 2] * K[2, j])
    return R


@nb.njit(cache=True, nogil=True)
def _solve7(A, g):
    """A x = g for a small symmetric A (Cholesky); written out, so the cores do not wait for one shared library."""
    n = len(g)
    L, x = np.zeros((n, n)), g.copy()
    for i in range(n):
        for j in range(i + 1):
            a = A[i, j]
            for k in range(j):
                a -= L[i, k] * L[j, k]
            L[i, j] = np.sqrt(max(a, 1e-12)) if i == j else a / L[j, j]
    for i in range(n):
        for k in range(i):
            x[i] -= L[i, k] * x[k]
        x[i] /= L[i, i]
    for i in range(n - 1, -1, -1):
        for k in range(i + 1, n):
            x[i] -= L[k, i] * x[k]
        x[i] /= L[i, i]
    return x


@nb.njit(cache=True, nogil=True)
def _fit(q, X, b, out, wt, D, O, w, h, lim, f0):
    """Least squares (Levenberg-Marquardt): the pose with the lines nearest to the edges."""
    unit = np.array([.01, .01, .01, 1., 1., 1., 5.])
    e = _far(q, _rod(q[:3]), X, b, out, wt, D, O, w, h, lim, f0)
    c, lam = (e * e).sum(), 1e-3
    J, A, g = np.empty((7, len(e))), np.empty((7, 7)), np.empty(7)
    for _ in range(14):
        for i in range(7):
            u = q.copy()
            step = max(abs(q[i]) * 1e-4, 2e-5 if i < 3 else .01 if i < 6 else .05)
            u[i] += step
            J[i] = (_far(u, _rod(u[:3]), X, b, out, wt, D, O, w, h, lim, f0) - e) * (unit[i] / step)
        for i in range(7):
            g[i] = (J[i] * e).sum()
            for j in range(i + 1):
                A[i, j] = A[j, i] = (J[i] * J[j]).sum()
        better = False
        for _ in range(7):
            B = A.copy()
            for i in range(7):
                B[i, i] += lam * A[i, i] + 1e-9
            u = q - _solve7(B, g) * unit
            e2 = _far(u, _rod(u[:3]), X, b, out, wt, D, O, w, h, lim, f0)
            c2 = (e2 * e2).sum()
            if c2 < c:
                better = c - c2 > 1e-5 * c
                q, e, c, lam = u, e2, c2, max(lam * .3, 1e-7)
                break
            lam *= 4
        if not better:
            break
    return q


def settle(m, v, ed, f0, rounds, reach):
    """Move the shape until its lines lie on the edges of the photo. Returns the pose and how well they lie (0 to 1)."""
    k, (h, w), D, O = ed
    v = np.r_[v[:6], v[6] * k]
    f0 = f0 * k
    score = 0.
    for r in range(rounds + 1):
        L = lines(m, v, w, h)
        if L is None:
            return np.r_[v[:6], v[6] / k], 0.
        X, p, nn, out = L
        inn = (p[:, 0] > 3) & (p[:, 1] > 3) & (p[:, 0] < w - 3) & (p[:, 1] < h - 3)
        X, p, nn, out = X[inn], p[inn], nn[inn], out[inn]
        if len(X) < 30:
            return np.r_[v[:6], v[6] / k], 0.
        b = np.round((np.arctan2(nn[:, 1], nn[:, 0]) % np.pi) / (np.pi / 8)).astype(int) % 8
        d = _look_up(D, b, p)
        s = np.exp(-(d / (.006 * max(w, h))) ** 2)
        score = float(.5 * s[out].mean() + .5 * s[~out].mean()) if out.any() and (~out).sum() > 20 else float(s.mean())
        if r == rounds:
            break
        lim = max(1.5, reach * max(w, h) * .7 ** r)
        step = max(1, len(X) // 2500)
        X, b, out = X[::step], b[::step], out[::step]
        # folds count as much as the outer edge, however many points each has
        wt = np.where(out, 1 / max(1, out.sum()), 1 / max(1, (~out).sum())) ** .5 * 30

        v = _fit(v, X.astype(np.float64), b, out, wt, D, O[None], w, h, float(lim), float(f0))
    return np.r_[v[:6], v[6] / k], score


def proof(m, v, ed, mask):
    """Is it really there? peak: how much better the lines fit here than a little beside it; cover: overlap with the cut-out
    product; seen: how much of the product is inside the photo."""
    k, (h, w), D, O = ed
    q = np.r_[v[:6], v[6] * k]
    L = lines(m, q, w, h)
    if L is None:
        return dict(peak=0., cover=0., seen=0.)
    X, p, nn, out = L
    b = np.round((np.arctan2(nn[:, 1], nn[:, 0]) % np.pi) / (np.pi / 8)).astype(int) % 8
    wt = np.where(out, 1 / max(1, out.sum()), 1 / max(1, (~out).sum()))
    fit = lambda dx, dy: float((np.exp(-(_look_up(D, b, p + [dx, dy]) / (.006 * max(w, h))) ** 2) * wt).sum() / wt.sum())
    far = [fit(math.cos(a) * g, math.sin(a) * g) for g in (.025 * max(w, h), .045 * max(w, h)) for a in np.arange(8) * math.pi / 4]
    I, M = shadow(m, q, w, h), cv2.resize(mask, (w, h), interpolation=cv2.INTER_AREA) > 127
    big = shadow(m, np.r_[q[:6], q[6] / 4], w // 2, h // 2)  # the same view, twice as wide
    y, x = np.where(big)
    inside = (x >= w / 8) & (x < w * 3 / 8) & (y >= h / 8) & (y < h * 3 / 8)
    return dict(peak=round(fit(0, 0) - float(np.mean(far)), 2), cover=round(float((I & M).sum() / max(1, (I | M).sum())), 2), seen=round(float(inside.mean()) if len(x) else 0., 2))


def alike(m, v, im, size=480):
    """Does the photo show the prints, connectors and folds where the shape has them? (1 = the same, 0 = nothing alike),
    and how much there is to compare: some sides are plain."""
    k = size / max(im.shape[:2])
    s = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    r, _, I = render(m, np.r_[v[:6], v[6] * k], s.shape[1], s.shape[0])
    if r is None:
        return 0., 0.
    ok = (I >= 0).astype(np.float32)

    def detail(x):
        x = cv2.cvtColor(x, cv2.COLOR_BGR2LAB).astype(np.float32) * ok[..., None]
        near, wide = (cv2.GaussianBlur(x, (0, 0), g) / np.maximum(cv2.GaussianBlur(ok, (0, 0), g), 1e-3)[..., None] for g in (.004 * size, .02 * size))
        return (near - wide)[cv2.erode(ok, np.ones((5, 5))) > 0]
    a, b = detail(r), detail(s)
    if len(a) < 200:
        return 0., 0.
    return float((a * b).sum() / math.sqrt((a * a).sum() * (b * b).sum() + 1e-6)), float(np.sqrt((a * a).sum(1).mean()))


def other_way(m, v):
    """The product turned round by half a turn in the picture, on the same place."""
    R = rmat(v[:3])
    c = R @ m["c"] + v[3:6]
    R = rmat(c / np.linalg.norm(c) * math.pi) @ R
    return np.r_[cv2.Rodrigues(R)[0].ravel(), c - R @ m["c"], v[6]]


def outline_fit(m, side, mask, f):
    """Poses whose outline fits the cut-out photo, best first: [(fit, pose)]."""
    H, W = mask.shape
    k = (160 if m["h"].max() > 4 * m["h"].min() else 112) / max(H, W)  # finer for a long, thin product
    s = cv2.resize(mask, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) > 127
    h, w = s.shape
    ys, xs = np.where(s)
    if len(xs) < 40:
        return []
    yaw, pitch = DIR[side]
    r3 = np.linalg.norm(m["h"])

    def pose(q):
        z = math.exp(q[5])
        v = look(m, q[0], q[1], z, f * k, q[2])
        v[3:5] += np.array([q[3], q[4]]) * z
        return v

    def cost(q):
        I = shadow(m, pose(q), w, h)
        return 1 - (I & s).sum() / max(1, (I | s).sum())
    c, tries = [], []
    e = np.linalg.eigvalsh(np.cov(np.stack(np.where(s))))
    square = e[1] < 1.5 * e[0]  # as wide as high: which way it lies cannot be read from the outline
    ax = lambda a: .5 * math.atan2(2 * np.cov(np.where(a))[0, 1], np.cov(np.where(a))[1, 1] - np.cov(np.where(a))[0, 0])
    for dy in (-.3, 0, .3) if abs(pitch) < 1 else (0,):
        for dp in (-.35, -.1, .15, .45) if abs(pitch) < 1 else (-.15, .1, .35):
            y, p = yaw + dy, pitch + (dp if abs(pitch) < 1 else math.copysign(dp, -pitch) * .7)
            I = shadow(m, look(m, y, p, r3 * 3, f * k), w * 2, h * 2)
            if I.sum() < 40:
                continue
            near = abs(math.sin(y) * math.cos(p)) * m["h"][0] + abs(math.sin(p)) * m["h"][1] + abs(math.cos(y) * math.cos(p)) * m["h"][2]
            z = near + (r3 * 3 - near) * math.sqrt(I.sum() / s.sum())  # the side towards the camera counts, not the middle
            base = ax(s) - ax(I)
            for roll in (base, base + math.pi, *((0, math.pi, math.pi / 2, -math.pi / 2) if square else ())):
                roll = (roll + math.pi) % (2 * math.pi) - math.pi
                q = np.array([y, p, roll, ((xs.mean() + .5) - w / 2) / (f * k) * (1 - near / z), ((ys.mean() + .5) - h / 2) / (f * k) * (1 - near / z), math.log(z)])
                tries.append(q)
    c = sorted(zip(many(cost, tries), tries), key=lambda a: a[0])
    top = []
    for a in c:  # the best few that really differ
        if all(abs(a[1][0] - b[1][0]) > .2 or abs(math.remainder(a[1][2] - b[1][2], 2 * math.pi)) > .4 for b in top):
            top.append(a)
        if len(top) == (10 if square else 6):
            break
    shadow(m, pose(c[0][1]), w, h) if c else None

    def closer(q):
        r = minimize(cost, q, method="Nelder-Mead", options=dict(initial_simplex=np.vstack([q, q + np.diag([.2, .15, .08, .03, .03, .08])]), maxfev=110, xatol=1e-4, fatol=1e-5))
        return float(1 - r.fun), r.x

    def again(a):
        fit, q = a
        if fit < .9 and not square:  # a second look from there
            r = minimize(cost, q, method="Nelder-Mead", options=dict(initial_simplex=np.vstack([q, q + np.diag([-.15, -.12, .06, .04, -.04, -.12])]), maxfev=160, xatol=1e-4, fatol=1e-5))
            return float(1 - r.fun), r.x
        return a
    out = sorted(many(closer, [q for _, q in top]), key=lambda a: -a[0])
    out = many(again, out[:4]) + out[4:]
    return sorted(((a, np.r_[pose(q)[:6], f]) for a, q in out), key=lambda a: -a[0])


def by_lines(m, side, im, mask, f, start=(), fits=None):
    """Outline first, then the lines of the shape on the edges of the photo, then the prints. [(how good, pose, numbers)]"""
    small, big = photo_edges(im, mask, 320), photo_edges(im, mask, 640)
    c = []

    def add(a):
        v, s = settle(m, a[0], small, f, *a[1:])
        if near_side(v, side):
            return (s + max(0, alike(m, v, im, 320)[0]) - .02 * (1 - math.cos(tilt(v, side))), v)  # alike both ways round: the upright one
    adds = lambda a: c.extend(q for q in many(add, a) if q)
    adds([(v, 4, .04) for v in [*start, *(v for fit, v in (fits or outline_fit(m, side, mask, f))[:8] if fit > .6)]])
    if not c or max(a[0] for a in c) <= 1.15:  # not clear yet: look further around, and turned round
        first = sorted(c, key=lambda a: -a[0])
        adds([(np.r_[v[:3], v[3:6] * z, v[6]], 6, .08) for _, v in first[:3] for z in (.93, 1.07)] + [(other_way(m, v), 3, .03) for _, v in first[:2]])
        adds([(other_way(m, v), 3, .03) for _, v in sorted(c, key=lambda a: -a[0])[:1]])
    seen = []
    for _, v in sorted(c, key=lambda a: -a[0]):
        if len(seen) < 4 and not any(np.abs(v[:6] - u[:6]).max() < .01 * abs(v[5]) and np.abs(v[:3] - u[:3]).max() < .03 for u in seen):
            seen.append(v)

    def end(v):
        v, s = settle(m, v, big, f, 3, .012)
        if near_side(v, side):
            same, much = alike(m, v, im)
            return (s + max(0, same) - .02 * (1 - math.cos(tilt(v, side))), v,
                    dict(score=round(s, 2), alike=round(same, 2), much=round(much, 1), **proof(m, v, big, mask)))
    out = [a for a in many(end, seen) if a]
    return sorted(out, key=lambda a: -a[0])


def tilt(v, side):
    """How far the product is turned round in the picture (0 = upright)."""
    return float(np.linalg.norm(cv2.Rodrigues(rmat(v[:3]) @ rmat(look(dict(c=np.zeros(3)), *DIR[side], 1, 1)[:3]).T)[0]))


def no_cable(im, mask):
    """The cut-out without a loose black cable (it lies differently in every photo) and what it encircles."""
    k = 480 / max(mask.shape)
    s = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    m = cv2.resize(mask, (s.shape[1], s.shape[0]), interpolation=cv2.INTER_AREA) > 127
    lab = cv2.cvtColor(cv2.GaussianBlur(s, (0, 0), 1), cv2.COLOR_BGR2LAB).astype(int)
    if not m.any():
        return mask
    dark = m & (lab[..., 0] < max(66, np.percentile(lab[..., 0][m], 60) * .5))
    far = np.zeros_like(m)  # the table seen through the coil: the colour of what lies around the product, and not grey
    around = lab[cv2.dilate(m.astype(np.uint8), np.ones((25, 25))).astype(bool) & ~m]
    if len(around):
        table = np.median(around[:, 1:], 0)
        if np.linalg.norm(table - 128) > 8:
            far = np.linalg.norm(lab[..., 1:] - table, axis=2) < .45 * np.linalg.norm(table - 128)
    m &= ~cv2.morphologyEx(far.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3))).astype(bool)
    thick = cv2.morphologyEx(dark.astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (21, 21))) > 0
    cable = cv2.morphologyEx((dark & ~thick).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5)))
    n, L, st, _ = cv2.connectedComponentsWithStats(cable)
    big = np.zeros_like(m)
    for i in range(1, n):
        if max(st[i, 2:4]) > 40 and st[i, 4] > 150:  # long: a cable; screws, holes and shadows are short
            big |= L == i
    if not big.any():
        return mask
    wide = cv2.dilate(big.astype(np.uint8), np.ones((7, 7))) > 0
    rest = (m & ~wide).astype(np.uint8)
    n, L, st, _ = cv2.connectedComponentsWithStats(rest)
    keep = np.zeros_like(m)
    main = 1 + int(st[1:, 4].argmax()) if n > 1 else 0
    for i in range(1, n):
        ring = cv2.dilate((L == i).astype(np.uint8), np.ones((5, 5))) > 0
        ring &= L != i
        bright = np.linalg.norm(lab[L == i][:, 1:].mean(0) - 128) > 40  # the green parts, held by something grey the cut-out missed
        if i == main or (ring & wide).sum() < .5 * ring.sum() and (st[i, 4] > .1 * st[main, 4] or bright and st[i, 4] > 30):  # not a piece of table seen through the coil
            keep |= L == i
    # give the product back the edge the wide brush took
    keep |= m & ~big & (cv2.dilate(keep.astype(np.uint8), np.ones((9, 9))) > 0)
    return np.where(cv2.resize(keep.astype(np.float32), (mask.shape[1], mask.shape[0])) > .5, 255, 0).astype(np.uint8)


def guess(path, code, side, im, f, known=(), cut=None, seen=None, slow=True, start=None):
    """Pose of a new photo. known = [(picture, pose)] of earlier units whose photos were confirmed. Returns pose, how, sure."""
    m = load(path)
    h, w = im.shape[:2]
    pool = ThreadPoolExecutor(1)
    ahead = pool.submit((lambda a: no_cable(a, cut(a))) if code in CABLE else cut, im) if cut else None  # cutting out the product runs at the same time
    pool.shutdown(wait=False)
    kq, dq, memo = seen or (*feat(im), {})  # memo: comparisons already done for this photo
    c = []
    normals(m)

    def compare(a):
        if id(a[1]) not in memo:
            memo[id(a[1])] = a[1], match(*a, kq, dq, f, w, h)
        got = [r[:3] for r in memo[id(a[1])][1] if r[0] >= 9 and near_side(r[1], side)]
        return got, any(n >= 40 and alike(m, v, im, 400)[0] > .55 for n, v, _ in got)
    for how, src in (("photo", many(lambda a: on_shape(m, *a), known)), ("shape", None)):
        got = many(compare, drawn_refs(path, code, side) if src is None else src)
        c += [(*r, how) for g, _ in got for r in g]
        if any(clear for _, clear in got):
            break  # this already gives a clear answer
    # the place where the drawn shape looks most like the photo counts, not the number of details
    c = many(lambda a: (alike(m, a[1], im, 400)[0] + min(a[0], 60) / 300, *a), sorted(c, key=lambda q: -q[0])[:8])
    mask, best = None, None

    def exact(a):
        _, n, v, P, how = a
        n, v, P = grow(m, v, kq, dq, f, w, h, n, P)
        v, k = fine(m, im, v, f)
        if near_side(v, side) and v[5] > 0:
            same, much = alike(m, v, im)
            return v, how, much, dict(alike=round(same, 2), n=n, patches=k, spread=round(spread(m, v, P, w, h), 2))
    c = sorted(c, key=lambda q: -q[0])
    for a in many(exact, [a for a in c[:3] if a[0] > c[0][0] - .15]):  # not the clearly worse ones
        if a and (best is None or a[3]["alike"] > best[3]["alike"]):
            best = a
        if best and best[3]["alike"] > .55:
            break
    mask = ahead.result() if ahead else None
    if best and mask is not None:
        q = best[3]
        q["much"], q["score"] = best[2], 0.
        E = photo_edges(im, mask, 640)
        q.update(proof(m, best[0], E, mask))
        if q["cover"] < .9 and q["alike"] >= .4:  # held by a label only: let the outline of the product pull it straight
            for reach in (.05, .02):
                v = best[0]
                for ed, n, z in ((photo_edges(im, mask, 320), 6, reach), (E, 5, .012)):
                    v, _ = settle(m, v, ed, f, n, z)
                same, pr = alike(m, v, im)[0], proof(m, v, E, mask)
                if near_side(v, side) and same >= q["alike"] - .12 and pr["cover"] > q["cover"] + .05 and pr["seen"] >= q["seen"] - .05:
                    best = v, best[1], best[2], dict(q, alike=round(same, 2), **pr)
                    q = best[3]
        if best[2] >= PLAIN and q["alike"] >= .4 and (q["cover"] >= .8 or q["alike"] >= .55 and q["patches"] >= 40 and q["spread"] >= .3) and (q["n"] >= 25 or q["patches"] >= 40):
            return best[0], best[1], True, q
        if best[2] >= PLAIN and q["alike"] >= .6 and q["cover"] >= .8 and q["seen"] >= .9 and q["n"] + q["patches"] >= 30:
            return best[0], best[1], True, q
    if mask is None or not slow:
        return None, "none", False, {}
    r = by_lines(m, side, im, mask, f, [best[0]] if best and best[3]["alike"] > .2 else [], start)
    if not r:
        return None, "none", False, {}
    _, v, q = r[0]
    u, k = fine(m, im, v, f)
    if k >= 25 and near_side(u, side):
        same = alike(m, u, im)[0]
        if same > q["alike"]:
            v, q = u, dict(q, alike=round(same, 2), patches=k, **proof(m, u, photo_edges(im, mask, 640), mask))
    if best and best[3]["alike"] > max(.4, q["alike"] + .1):  # the lines led away from a better place
        return best[0], best[1], False, best[3]
    good = q["cover"] >= .8 and q["seen"] >= .9 and q["score"] >= .5
    if q["much"] >= PLAIN:  # right ones reached 1.04 to 1.6 together, wrong ones at most .8
        good = good and q["alike"] >= .3 and q["score"] + q["alike"] >= 1
        # the cut-out may miss a part that looks like the background: prints and lines both clearly right count more
        good = good or q["cover"] >= .7 and q["seen"] >= .9 and q["score"] >= .7 and q["alike"] >= .45
    else:
        good = good and q["score"] >= .65 and q["peak"] >= .35 and q["cover"] >= .85
    return v, "lines", good, q


def edge_gap(m, v, mask, w, h):
    """Mean distance between the outline of the shape and the outline of the cut-out product (pixels); the worst tenth is left
    out: a cable, a hand or a gap in the cut-out."""
    I = shadow_full(m, v, w, h).astype(np.uint8)
    M = (mask > 127).astype(np.uint8)
    a, b = (cv2.morphologyEx(x, cv2.MORPH_GRADIENT, np.ones((2, 2), np.uint8)) > 0 for x in (I, M))
    d = cv2.distanceTransform((~b).astype(np.uint8), cv2.DIST_L2, 5)[a]
    d = np.sort(d[: len(d)])[: max(1, int(.9 * len(d)))]
    return float(d.mean()) if len(d) else 99.


def shadow_full(m, v, w, h):
    return render(m, v, w, h, False)[2] >= 0


def polish(m, v, im, mask, f):
    """The last step: the lines of the shape onto the edges of the photo, at full detail. The lens is worked out too: many
    phones do not tell it, and a wrong lens shows as edges that run off. Kept only when it fits better."""
    h, w = im.shape[:2]
    E, best, same = photo_edges(im, mask, 960), v, alike(m, v, im)[0]
    gap = edge_gap(m, v, mask, w, h)
    if gap > 2.5:
        small, k = photo_edges(im, mask, 480), 480 / max(h, w)
        tiny = cv2.resize(mask, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
        near = v[5] - (np.abs(rmat(v[:3])) @ m["h"])[2]  # the side towards the camera keeps its size

        def lens(z):
            u, _ = settle(m, np.r_[v[:5], near * z + v[5] - near, v[6] * z], small, v[6] * z, 5, .02)
            if u[5] > 0 and np.isfinite(u).all():
                return edge_gap(m, np.r_[u[:6], u[6] * k], tiny, tiny.shape[1], tiny.shape[0]), u

        def sharp(a):
            u, _ = settle(m, a[1], E, a[1][6], 2, .008)
            return edge_gap(m, u, mask, w, h), alike(m, u, im)[0], u
        c = [a for a in many(lens, (.7, .76, .82, .91, 1.1, 1.18, 1.25, 1.35)) if a]
        first, g0 = same, gap
        for g, a, u in many(sharp, sorted(c, key=lambda a: a[0])[:4]):
            if g < gap and (g < g0 * .85 and a >= first - .08 or g < g0 * .4 and a >= first - .15):
                best, gap, same = u, g, a
    for reach in (.012, .005):
        u, _ = settle(m, best, E, best[6], 4, reach)
        if u[5] > 0 and np.isfinite(u).all():
            g, a = edge_gap(m, u, mask, w, h), alike(m, u, im)[0]
            if g < gap - .05 and a >= same - .06:
                best, gap = u, g
    return best


def turned(m, v, im, mask):
    """Some products look the same from left and right except for a print. Is it the other one? Only the parts that differ
    are compared. Returns the pose turned half round, or None."""
    k = 640 / max(im.shape[:2])
    s = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    h, w = s.shape[:2]
    R = rmat(v[:3])
    c, R = R @ m["c"] + v[3:6], R @ rmat([0, math.pi, 0])
    u = np.r_[cv2.Rodrigues(R)[0].ravel(), c - R @ m["c"], v[6]]
    small = lambda a: np.r_[a[:6], a[6] * k]
    A, B = shadow(m, small(v), w, h), shadow(m, small(u), w, h)
    if (A & B).sum() < .93 * (A | B).sum():
        return None
    for size, n, reach in ((640, 3, .012), (960, 2, .006)):
        u, _ = settle(m, u, photo_edges(im, mask, size), u[6], n, reach)
    (a, _, I), (b, _, J) = render(m, small(v), w, h), render(m, small(u), w, h)
    if a is None or b is None:
        return None
    ok = ((I >= 0) & (J >= 0)).astype(np.uint8)
    only = cv2.dilate((np.abs(cv2.blur(a, (3, 3)).astype(int) - cv2.blur(b, (3, 3))).max(2) > 30).astype(np.uint8) * ok, np.ones((7, 7))) > 0
    only &= cv2.erode(ok, np.ones((5, 5))) > 0
    if only.sum() < 400:
        return None

    def detail(x):
        x = cv2.cvtColor(x, cv2.COLOR_BGR2LAB).astype(np.float32)
        d = (cv2.GaussianBlur(x, (0, 0), 1.5) - cv2.GaussianBlur(x, (0, 0), 14))[only]
        return d - d.mean(0)
    p, a, b = detail(s), detail(a), detail(b)
    fit = lambda q: float((p * q).sum() / math.sqrt((p * p).sum() * (q * q).sum() + 1e-6))
    m["turned"] = fit(a), fit(b)
    return u if fit(b) > .35 and fit(b) > fit(a) + .25 else None


def smaller(im):
    """The copy of the photo that is worked on."""
    k = min(1, 1280 / max(im.shape[:2]))
    return cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else im


def place(path, code, side, im, f, known=None, cut=None, move=True, early=None):
    """Best pose for a new photo, worked out on a small copy: pose, how, sure, side. known = {side: [(picture, pose)]}.
    When it does not fit the side it was added for, the other sides are tried: the worker may have mixed them up.
    early(pose, side) is told the place as soon as it is certain, before the last exact step."""
    k = min(1, 1280 / max(im.shape[:2]))
    fit = lambda a, q: (cv2.resize(a, None, fx=1280 / max(a.shape[:2]), fy=1280 / max(a.shape[:2]), interpolation=cv2.INTER_AREA),
                        np.r_[q[:6], q[6] * 1280 / max(a.shape[:2])]) if max(a.shape[:2]) > 1280 else (a, np.asarray(q, float))
    small = smaller(im)

    def end(v, how, s, sure):
        if early and sure and v is not None:
            early([round(float(x), 5) for x in (*v[:6], v[6] / k)], s)
        if v is not None and cut:
            q = cut1(small)
            q = no_cable(small, q) if code in CABLE else q
            v = polish(load(path), np.asarray(v, float), small, q, f)
            if sure and s in ("left", "right") and (u := turned(load(path), v, small, q)) is not None:
                v, s = u, "right" if s == "left" else "left"
        return [round(float(x), 5) for x in (*v[:6], v[6] / k)] if v is not None else None, how, bool(sure), s
    done = []

    def once(a):  # the cut-out is the same for every side
        if not done:
            done.append(cut(a))
        return done[0]
    small_refs = {}

    def refs(s):  # pictures of other units, made small once
        if s not in small_refs:
            small_refs[s] = [fit(a, q) for a, q in (known or {}).get(s, ())]
        return small_refs[s]
    f, cut1, seen, sides = f * k, once if cut else None, (*feat(small), {}), [s for s in SIDES[code] if s != side and move]
    v, how, sure, _ = guess(path, code, side, small, f, refs(side), cut1, seen, slow=False)
    if sure or not cut:
        return end(v, how, side, sure)
    # 1. do its prints and connectors belong to another side?
    m, (h, w), c = load(path), small.shape[:2], []
    todo = [(s, *a) for s in sides for a in drawn_refs(path, code, s)[::3]]

    def compare(a):
        if id(a[2]) not in seen[2]:
            seen[2][id(a[2])] = a[2], match(*a[1:], *seen[:2], f, w, h)
        n = [alike(m, r[1], small, 400)[0] + min(r[0], 60) / 300 for r in seen[2][id(a[2])][1] if r[0] >= 15 and near_side(r[1], a[0])]
        return max(n, default=0), a[0]
    for n, s in many(compare, todo):
        if n > .4:
            c.append((n, s))
    c = [(max(n for n, t in c if t == s), s) for s in {s for _, s in c}]
    for _, s in sorted(c, reverse=True)[:2]:
        u, h2, ok, q = guess(path, code, s, small, f, refs(s), cut1, seen, slow=False)
        if ok and q["alike"] >= .5:
            return end(u, h2, s, True)
    # 2. the lines of the shape on the side it was added for
    v, how, sure, _ = guess(path, code, side, small, f, refs(side), cut1, seen)
    if sure:
        return end(v, how, side, True)
    # 3. the lines of the sides whose outline fits best
    mask = no_cable(small, cut1(small)) if code in CABLE else cut1(small)
    c = [(max((a for a, u in o if near_side(u, s)), default=0), s, o) for s in sides if (o := outline_fit(m, s, mask, f))]
    best = 1.2
    for _, s, o in sorted((q for q in c if q[0] > .6), key=lambda q: -q[0])[:4]:
        u, h2, ok, q = guess(path, code, s, small, f, (), cut1, seen, start=o)
        good = max(0, q.get("alike", 0)) + q.get("cover", 0) if ok else 0
        if ok and q["much"] < PLAIN and q["cover"] >= .9 and q["score"] >= .7:
            good = max(good, q["cover"] + .35)  # a side without prints: its outline and edges fit very well
        elif q.get("alike", 0) < .38:
            good = 0
        if good > best:  # moved only when there is no doubt
            best, v, how, sure, side = good, u, h2, True, s
    return end(v, how, side, sure)


def near_side(v, side):
    """Was the photo taken from the side it was added for? (within about 45 degrees)"""
    cam = -rmat(v[:3]).T[:, 2]
    y, p = DIR[side]
    return float(cam @ [math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)]) > .7
