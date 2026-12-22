"""Outside photos of a unit: works out from where a photo was taken, so it can be laid on the product's shape.

A pose is [rx, ry, rz, tx, ty, tz, f]: turn (rotation vector) and move (mm) from product to camera, focal length in
pixels of the saved photo. Camera: x right, y down, z away. The shapes are data/models/<CODE>.bin.gz (not on GitHub).
"""
import gzip, json, math, os, struct, threading
from concurrent.futures import ThreadPoolExecutor

import cv2
import numba as nb
import numpy as np
from scipy.optimize import least_squares, minimize

_all = ["front", "back", "left", "right", "top", "bottom"]
SIDES = {"BATTERY": _all, "UPS": _all, "LCD": _all, "CRADLE": ["front", "back", "left", "right", "bottom"]}
DIR = {"front": (0, .1), "back": (math.pi, .1), "left": (-math.pi / 2, .1), "right": (math.pi / 2, .1), "top": (0, 1.5), "bottom": (0, -1.5)}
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
    for t in range(len(T)):
        a, b, d = T[t]
        if c[a, 2] < 5 or c[b, 2] < 5 or c[d, 2] < 5:
            continue
        x0 = c[a, 0] / c[a, 2] * f + w / 2; y0 = c[a, 1] / c[a, 2] * f + h / 2
        x1 = c[b, 0] / c[b, 2] * f + w / 2; y1 = c[b, 1] / c[b, 2] * f + h / 2
        x2 = c[d, 0] / c[d, 2] * f + w / 2; y2 = c[d, 1] / c[d, 2] * f + h / 2
        A = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(A) < 1e-9:
            continue
        i0 = 1 / c[a, 2]; i1 = 1 / c[b, 2]; i2 = 1 / c[d, 2]
        for y in range(max(0, int(np.ceil(min(y0, y1, y2) - .5))), min(h - 1, int(max(y0, y1, y2) - .5)) + 1):
            for x in range(max(0, int(np.ceil(min(x0, x1, x2) - .5))), min(w - 1, int(max(x0, x1, x2) - .5)) + 1):
                px = x + .5; py = y + .5
                u = ((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / A
                v = ((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / A
                s = 1 - u - v
                if u < -1e-6 or v < -1e-6 or s < -1e-6:
                    continue
                z = u * i0 + v * i1 + s * i2
                if z > Z[y, x]:
                    Z[y, x] = z; I[y, x] = t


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
    ok = I >= 0
    yy, xx = np.nonzero(ok)
    z = 1 / Z[ok]
    W = np.zeros((h, w, 3))
    W[ok] = q = (np.c_[(xx + .5 - w / 2) / f * z, (yy + .5 - h / 2) / f * z, z] - t) @ R
    if not colour or not ok.any():
        return None, W, I
    n = normals(m)[I[ok]]
    col, k = m["C"][I[ok]].copy(), m["K"][I[ok]]
    for at, pl, lim in m["dec"]:
        ax, s = lim[0], lim[1]
        fx = -q[:, 2] * s if ax < .5 else q[:, 0] * s if ax < 1.5 else q[:, 0]
        fy = -q[:, 2] if ax > 1.5 else q[:, 1]
        up = n[:, 0] * s if ax < .5 else n[:, 2] * s if ax < 1.5 else n[:, 1] * s
        a0, a1 = (fx - pl[0]) * pl[2], -(fy - pl[1]) * pl[2]
        j = np.where((up > .8) & (k == lim[3]) & (a0 > 0) & (a1 > 0) & (a0 < at[3]) & (a1 < lim[2]))[0]
        if len(j):
            step = round(max(1., z.mean() / f * at[2]) * 2) / 2  # the sticker as blurred as it is seen from there
            tex = m["mip"].get(step)
            if tex is None:
                small = 1 / max(1, int(step))
                tex = m["tex"] if step <= 1.3 else cv2.GaussianBlur(m["tex"], (0, 0), step / 2.2)
                tex = m["mip"][step] = (cv2.resize(tex, None, fx=small, fy=small, interpolation=cv2.INTER_AREA) if small < 1 else tex), tex.shape[1]
            tex, zoom = tex[0], tex[0].shape[1] / tex[1]
            g = lambda a: np.resize(a.astype(np.float32), (len(j) // 1024 + 1, 1024))
            x = cv2.remap(tex, g((at[0] + a0[j] * at[2]) * zoom), g((at[1] + a1[j] * at[2]) * zoom), cv2.INTER_LINEAR).reshape(-1, 4)[:len(j), [2, 1, 0, 3]] / 255.
            col[j] = col[j] * (1 - x[:, 3:]) + x[:, :3] * x[:, 3:]
    vw = -t @ R - q
    vw /= np.linalg.norm(vw, axis=1)[:, None]
    n *= np.sign((n * vw).sum(1))[:, None]
    sh = .5 + .35 * np.maximum(n @ np.array([.35, .85, .4]), 0) + .25 * np.abs((n * vw).sum(1))
    out = np.full((h, w, 3), .55, np.float32)
    out[ok] = np.clip(col * sh[:, None], 0, 1)[:, ::-1]
    return (out * 255).astype(np.uint8), W, I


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
_clahe = cv2.createCLAHE(2., (8, 8))
_sift = cv2.SIFT_create(9000, contrastThreshold=.012, edgeThreshold=14)


def feat(im):
    k, d = _sift.detectAndCompute(_clahe.apply(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)), None)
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
    key = (path, os.path.getmtime(path), side)
    if key not in _refs:
        keep = os.path.join(os.path.dirname(path), "known", f"{code}-{side}-{int(key[1])}-2.npz")  # made once, kept on disk
        try:
            with np.load(keep) as a:
                got = [(a[f"X{i}"], a[f"d{i}"].astype(np.float32) / 255) for i in range(6)]
        except Exception:
            got = None
        if len(_refs) >= 8:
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


def match(X, d, kq, dq, f, w, h):
    if len(d) < 8 or len(dq) < 8:
        return []
    D = dq @ d.T
    j = np.argpartition(-D, 1, axis=1)[:, :2]
    s = np.take_along_axis(D, j, 1)
    o = np.argsort(-s, 1)
    j, s = np.take_along_axis(j, o, 1), np.take_along_axis(s, o, 1)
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
        ok, r, t, inl = cv2.solvePnPRansac(P, p, K, None, iterationsCount=1500, reprojectionError=2 * tol, confidence=.999, flags=cv2.SOLVEPNP_EPNP)
        if ok and inl is not None and len(inl) >= 8 and t[2, 0] > 0:
            keep(np.r_[r.ravel(), t.ravel(), f])
    except cv2.error:
        pass
    return out


def fine(m, im, v, f0, rounds=3):
    """Small patches of the drawn shape are looked for in the photo close to where they should be; then the pose is
    worked out again from all of them. Works on connectors, slots and edges too, not only on prints."""
    h, w = im.shape[:2]
    g = _clahe.apply(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY))
    big = max(w, h)
    for r in range(rounds):
        d, W, I = render(m, v, w, h)
        if d is None:
            return v, 0
        d = _clahe.apply(cv2.cvtColor(d, cv2.COLOR_BGR2GRAY))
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
        D = d @ dq.T
        far = (k[:, None, 0] - kq[None, :, 0]) ** 2 + (k[:, None, 1] - kq[None, :, 1]) ** 2 > rad * rad
        D[far] = -1
        j = D.argmax(1)
        g = (D[np.arange(len(k)), j] > .74) & (D.argmax(0)[j] == np.arange(len(k)))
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


def lines(m, v, w, h):
    """Lines of the shape as seen by the camera (outer edge, folds, sticker prints): place on the product, picture position, direction."""
    im, W, I = render(m, v, w, h)
    if im is None:
        return None
    ok = I >= 0
    n = normals(m)[I]
    n[~ok] = 0
    z = np.where(ok, (W @ rmat(v[:3]).T + v[3:6])[..., 2], 1e5)
    e = np.zeros((h, w), bool)
    out = np.zeros((h, w), bool)
    for ax in (0, 1):
        a = [slice(None)] * 2; b = [slice(None)] * 2
        a[ax], b[ax] = slice(0, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        jump = np.abs(z[a] - z[b]) > 6
        fold = (n[a] * n[b]).sum(2) < .82
        e[a] |= (jump | (fold & ok[b])) & ok[a] & (z[a] <= z[b])
        e[b] |= jump & ok[b] & (z[b] < z[a])
        out[a] |= ok[a] & ~ok[b]
        out[b] |= ok[b] & ~ok[a]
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
    g = cv2.GaussianBlur(_clahe.apply(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY)), (0, 0), 1.2)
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

        def fun(q):
            c = project(q, X, w, h)
            a = np.minimum(_look_up(D, b, c), lim) / lim
            o = np.minimum(_look_up(O, None, c[out]), 2 * lim) / (2 * lim)
            return np.r_[a * wt, o * wt[out] * .5, (q[6] / f0 - 1) * 40]
        v = least_squares(fun, v, x_scale=np.array([.01] * 3 + [1.] * 3 + [5.]), diff_step=1e-4, max_nfev=12).x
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
    k = 112 / max(H, W)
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
    c = []
    ax = lambda a: .5 * math.atan2(2 * np.cov(np.where(a))[0, 1], np.cov(np.where(a))[1, 1] - np.cov(np.where(a))[0, 0])
    for dy in (-.3, 0, .3):
        for dp in (-.15, .25):
            y, p = yaw + dy, pitch + (dp if abs(pitch) < 1 else math.copysign(dp, -pitch) * .7)
            I = shadow(m, look(m, y, p, r3 * 3, f * k), w * 2, h * 2)
            if I.sum() < 40:
                continue
            z = r3 * 3 * math.sqrt(I.sum() / s.sum())
            base = ax(s) - ax(I)
            for roll in (base, base + math.pi):
                roll = (roll + math.pi) % (2 * math.pi) - math.pi
                q = np.array([y, p, roll, ((xs.mean() + .5) - w / 2) / (f * k), ((ys.mean() + .5) - h / 2) / (f * k), math.log(z)])
                c.append((cost(q), q))
    c.sort(key=lambda a: a[0])
    top = []
    for a in c:  # the best few that really differ
        if all(abs(a[1][0] - b[1][0]) > .2 or abs(math.remainder(a[1][2] - b[1][2], 2 * math.pi)) > .4 for b in top):
            top.append(a)
        if len(top) == 6:
            break
    out = []
    for _, q in top:
        r = minimize(cost, q, method="Nelder-Mead", options=dict(initial_simplex=np.vstack([q, q + np.diag([.2, .15, .08, .03, .03, .08])]), maxfev=110, xatol=1e-4, fatol=1e-5))
        v = pose(r.x)
        v[6] = f
        out.append((float(1 - r.fun), v))
    return sorted(out, key=lambda a: -a[0])


def by_lines(m, side, im, mask, f, start=()):
    """Outline first, then the lines of the shape on the edges of the photo, then the prints. [(how good, pose, numbers)]"""
    small, big = photo_edges(im, mask, 320), photo_edges(im, mask, 640)
    c = []

    def add(v, n, reach):
        v, s = settle(m, v, small, f, n, reach)
        if near_side(v, side):
            c.append((s + max(0, alike(m, v, im, 320)[0]) - .02 * (1 - math.cos(tilt(v, side))), v))  # alike both ways round: the upright one
    for v in [*start, *(v for fit, v in outline_fit(m, side, mask, f)[:4] if fit > .6)]:
        add(v, 4, .04)
        if c and c[-1][0] > 1.15:
            break  # clearly right already
    for _, v in [] if c and c[-1][0] > 1.15 else sorted(c, key=lambda a: -a[0])[:2]:
        add(other_way(m, v), 3, .03)
    out = []
    for _, v in sorted(c, key=lambda a: -a[0])[:2]:
        v, s = settle(m, v, big, f, 3, .012)
        if near_side(v, side):
            same, much = alike(m, v, im)
            out.append((s + max(0, same) - .02 * (1 - math.cos(tilt(v, side))), v,
                        dict(score=round(s, 2), alike=round(same, 2), much=round(much, 1), **proof(m, v, big, mask))))
            if s + same > 1.05:
                break
    return sorted(out, key=lambda a: -a[0])


def tilt(v, side):
    """How far the product is turned round in the picture (0 = upright)."""
    return float(np.linalg.norm(cv2.Rodrigues(rmat(v[:3]) @ rmat(look(dict(c=np.zeros(3)), *DIR[side], 1, 1)[:3]).T)[0]))


def guess(path, code, side, im, f, known=(), cut=None):
    """Pose of a new photo. known = [(picture, pose)] of earlier units whose photos were confirmed. Returns pose, how, sure."""
    m = load(path)
    h, w = im.shape[:2]
    pool = ThreadPoolExecutor(1)
    ahead = pool.submit(cut, im) if cut else None  # cutting out the product runs at the same time
    pool.shutdown(wait=False)
    kq, dq = feat(im)
    c = []
    for how, src in (("photo", (on_shape(m, a, b) for a, b in known)), ("shape", drawn_refs(path, code, side))):
        for X, d in src:
            c += [(*r[:3], how) for r in match(X, d, kq, dq, f, w, h) if r[0] >= 9 and near_side(r[1], side)]
    # the place where the drawn shape looks most like the photo counts, not the number of details
    c = [(alike(m, v, im, 400)[0] + min(n, 60) / 300, n, v, P, how) for n, v, P, how in sorted(c, key=lambda q: -q[0])[:8]]
    mask, best = None, None
    for _, n, v, P, how in sorted(c, key=lambda q: -q[0])[:3]:
        n, v, P = grow(m, v, kq, dq, f, w, h, n, P)
        v, k = fine(m, im, v, f)
        if not near_side(v, side) or v[5] <= 0:
            continue
        same, much = alike(m, v, im)
        if best is None or same > best[3]["alike"]:
            best = v, how, much, dict(alike=round(same, 2), n=n, patches=k, spread=round(spread(m, v, P, w, h), 2))
        if same > .55:
            break
    mask = ahead.result() if ahead else None
    if best and mask is not None:
        q = best[3]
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
    if mask is None:
        return None, "none", False, {}
    r = by_lines(m, side, im, mask, f, [best[0]] if best and best[3]["alike"] > .2 else [])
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
    else:
        good = good and q["score"] >= .65 and q["peak"] >= .35 and q["cover"] >= .85
    return v, "lines", good, q


def place(path, code, side, im, f, known=(), cut=None):
    """Best pose for a new photo: worked out on a small copy."""
    k = min(1, 1280 / max(im.shape[:2]))
    fit = lambda a, q: (cv2.resize(a, None, fx=1280 / max(a.shape[:2]), fy=1280 / max(a.shape[:2]), interpolation=cv2.INTER_AREA),
                        np.r_[q[:6], q[6] * 1280 / max(a.shape[:2])]) if max(a.shape[:2]) > 1280 else (a, np.asarray(q, float))
    small = cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else im
    v, how, sure, _ = guess(path, code, side, small, f * k, [fit(a, q) for a, q in known], cut)
    return [round(float(x), 5) for x in (*v[:6], v[6] / k)] if v is not None else None, how, bool(sure)


def near_side(v, side):
    """Was the photo taken from the side it was added for? (within about 45 degrees)"""
    cam = -rmat(v[:3]).T[:, 2]
    y, p = DIR[side]
    return float(cam @ [math.sin(y) * math.cos(p), math.sin(p), math.cos(y) * math.cos(p)]) > .7
