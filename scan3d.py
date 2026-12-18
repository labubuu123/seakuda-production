"""Shipping check: a 3D model of a unit from the still pictures taken around it (no video).

Built on this PC with only OpenCV / NumPy / SciPy / scikit-image (no GPU, nothing to install):
  1. where each picture was taken from: matching points between the pictures (SIFT), then all camera positions
     and the focal length adjusted together (bundle adjustment). If that fails, the phone's own angle sensors.
  2. the unit's shape: its outline in every picture (the background removed) - space carving. Good for box-shaped
     units, and not fooled by shiny / black / plain surfaces the way point matching is.
  3. colour: every surface point painted from the pictures that see it straight on.
  4. a .glb file (opens in Windows 3D Viewer, phones, browsers) and pictures from standard angles.
"""
import json
import math
import struct

import numpy as np


# ---------------------------------------------------------------- small helpers
def _rotate(P, rv):
    """Points P (n,3) turned by rotation vectors rv (n,3) (Rodrigues)."""
    th = np.linalg.norm(rv, axis=1)[:, None]
    with np.errstate(invalid="ignore", divide="ignore"):
        k = np.where(th > 1e-12, rv / th, 0.0)
    c, s = np.cos(th), np.sin(th)
    return P * c + np.cross(k, P) * s + k * np.sum(k * P, axis=1)[:, None] * (1 - c)


def _rmat(rv):
    import cv2
    return cv2.Rodrigues(np.asarray(rv, "float64").reshape(3, 1))[0]


def _rvec(R):
    import cv2
    return cv2.Rodrigues(np.asarray(R, "float64"))[0].ravel()


# ---------------------------------------------------------------- 1. camera positions
def _features(imgs, masks):
    import cv2
    sift = cv2.SIFT_create(2500)
    kps, des = [], []
    for im, m in zip(imgs, masks):
        g = cv2.cvtColor(im, cv2.COLOR_RGB2GRAY)
        mm = cv2.dilate((m > 0.5).astype("uint8") * 255, np.ones((31, 31), "uint8"))  # the unit and its edge only
        k, d = sift.detectAndCompute(g, mm)
        kps.append(np.float32([p.pt for p in k]).reshape(-1, 2))
        des.append(d if d is not None else np.zeros((0, 128), "float32"))
    return kps, des


def _pairs(kps, des, K, progress):
    import cv2
    n = len(kps)
    fl = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=40))
    out = {}
    todo = [(i, j) for i in range(n) for j in range(i + 1, n)]
    for k, (i, j) in enumerate(todo):
        if k % 40 == 0:
            progress(5 + 25 * k / max(1, len(todo)), "Matching the pictures")
        if len(des[i]) < 30 or len(des[j]) < 30:
            continue
        mm = fl.knnMatch(des[i], des[j], k=2)
        g = np.array([(a.queryIdx, a.trainIdx) for a, b in (x for x in mm if len(x) == 2) if a.distance < 0.75 * b.distance])
        if len(g) < 25:
            continue
        E, inl = cv2.findEssentialMat(kps[i][g[:, 0]], kps[j][g[:, 1]], K, cv2.RANSAC, 0.999, 2.0)
        if E is None or inl is None:
            continue
        g = g[inl.ravel().astype(bool)]
        if len(g) >= 25:
            out[(i, j)] = g
    return out


def _tracks(kps, pairs):
    """Points seen in several pictures: one track per physical point."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    off = np.cumsum([0] + [len(k) for k in kps])
    if not pairs:
        return off, np.full(off[-1], -1)
    a = np.concatenate([off[i] + g[:, 0] for (i, j), g in pairs.items()])
    b = np.concatenate([off[j] + g[:, 1] for (i, j), g in pairs.items()])
    N = off[-1]
    _, lab = connected_components(coo_matrix((np.ones(len(a)), (a, b)), shape=(N, N)), directed=False)
    img = np.searchsorted(off, np.arange(N), side="right") - 1
    size = np.bincount(lab)
    uniq = np.bincount(np.unique(lab * len(kps) + img) // len(kps), minlength=len(size))
    ok = (size >= 2) & (uniq == size)  # a point may appear once per picture
    return off, np.where(ok[lab], lab, -1)


def _ba(f, cams, X, obs, c, iters=40):
    """Bundle adjustment: all camera positions, the 3D points and the focal length together."""
    from scipy.optimize import least_squares
    from scipy.sparse import lil_matrix
    ci, pi, uv = obs
    m, p = len(cams), len(X)
    x0 = np.concatenate([[f], cams.ravel(), X.ravel()])

    def res(x):
        ff, cc, PP = x[0], x[1:1 + 6 * m].reshape(m, 6), x[1 + 6 * m:].reshape(p, 3)
        Pc = _rotate(PP[pi], cc[ci, :3]) + cc[ci, 3:]
        z = np.where(np.abs(Pc[:, 2]) < 1e-6, 1e-6, Pc[:, 2])
        return (ff * Pc[:, :2] / z[:, None] + c - uv).ravel()

    A = lil_matrix((2 * len(ci), len(x0)), dtype=int)
    r = np.arange(len(ci))
    for k in range(2):
        A[2 * r + k, 0] = 1
        for s in range(6):
            A[2 * r + k, 1 + 6 * ci + s] = 1
        for s in range(3):
            A[2 * r + k, 1 + 6 * m + 3 * pi + s] = 1
    sol = least_squares(res, x0, jac_sparsity=A, x_scale="jac", loss="huber", f_scale=2.0, max_nfev=iters, method="trf")
    x = sol.x
    return x[0], x[1:1 + 6 * m].reshape(m, 6), x[1 + 6 * m:].reshape(p, 3)


def solve_cameras(imgs, masks, progress=lambda p, m: None):
    """Camera of each picture (rotation vector, translation; None if it could not be placed), the focal length and
    the 3D points (n,3). World -> camera: x_cam = R x + t."""
    import cv2
    n = len(imgs)
    h, w = imgs[0].shape[:2]
    c = np.array([w / 2, h / 2])
    f = 0.8 * max(w, h)  # a phone camera's usual angle of view; adjusted below
    K = lambda ff: np.array([[ff, 0, c[0]], [0, ff, c[1]], [0, 0, 1]])
    progress(3, "Finding points on the unit")
    kps, des = _features(imgs, masks)
    pairs = _pairs(kps, des, K(f), progress)
    if not pairs:
        return [None] * n, f, np.zeros((0, 3))
    off, lab = _tracks(kps, pairs)
    L = lab.max() + 1 if (lab >= 0).any() else 0
    X = np.full((L, 3), np.nan)
    node_img = np.searchsorted(off, np.arange(off[-1]), side="right") - 1
    uv_all = np.concatenate(kps) if off[-1] else np.zeros((0, 2))
    cams = {}

    # the first two pictures: many shared points, seen from clearly different angles
    best = None
    for (i, j), g in sorted(pairs.items(), key=lambda kv: -len(kv[1]))[:60]:
        p1, p2 = kps[i][g[:, 0]], kps[j][g[:, 1]]
        E, inl = cv2.findEssentialMat(p1, p2, K(f), cv2.RANSAC, 0.999, 1.5)
        if E is None:
            continue
        _, R, t, mk = cv2.recoverPose(E[:3], p1, p2, K(f), mask=inl.copy())
        ok = mk.ravel() > 0
        if ok.sum() < 25:
            continue
        # a flat surface only (one side of a box) can fool the start: two sides (a corner) are needed
        Hm, hin = cv2.findHomography(p1, p2, cv2.RANSAC, 3.0)
        if hin is not None and hin.ravel().mean() > 0.75:
            continue
        P1 = K(f) @ np.hstack([np.eye(3), np.zeros((3, 1))])
        P2 = K(f) @ np.hstack([R, t])
        Xh = cv2.triangulatePoints(P1, P2, p1[ok].T, p2[ok].T)
        Xp = (Xh[:3] / Xh[3]).T
        d1 = Xp / np.linalg.norm(Xp, axis=1)[:, None]
        cj = -R.T @ t.ravel()
        d2 = (Xp - cj) / np.linalg.norm(Xp - cj, axis=1)[:, None]
        ang = np.degrees(np.median(np.arccos(np.clip(np.sum(d1 * d2, 1), -1, 1))))
        score = ok.sum() * min(1.0, ang / 6.0)
        if ang > 2 and (best is None or score > best[0]):
            best = (score, i, j, R, t)
    if best is None:
        return [None] * n, f, np.zeros((0, 3))
    _, i0, j0, R, t = best
    cams[i0] = np.zeros(6)
    cams[j0] = np.concatenate([_rvec(R), t.ravel()])

    def P_of(i, ff):
        return K(ff) @ np.hstack([_rmat(cams[i][:3]), cams[i][3:, None]])

    def triangulate(ff):
        """New 3D points for tracks seen by 2+ placed pictures."""
        reg = np.isin(node_img, list(cams)) & (lab >= 0)
        nodes = np.nonzero(reg)[0]
        if not len(nodes):
            return
        order = np.lexsort((node_img[nodes], lab[nodes]))
        nodes = nodes[order]
        tl = lab[nodes]
        first = np.r_[True, tl[1:] != tl[:-1]]
        last = np.r_[tl[1:] != tl[:-1], True]
        a, b = nodes[first], nodes[last]
        sel = (a != b) & np.isnan(X[lab[a], 0])
        a, b = a[sel], b[sel]
        groups = {}
        for na, nb in zip(a, b):
            groups.setdefault((node_img[na], node_img[nb]), []).append((na, nb))
        for (ia, ib), lst in groups.items():
            lst = np.array(lst)
            pa, pb = uv_all[lst[:, 0]], uv_all[lst[:, 1]]
            Pa, Pb = P_of(ia, ff), P_of(ib, ff)
            Xh = cv2.triangulatePoints(Pa, Pb, pa.T.astype("float64"), pb.T.astype("float64"))
            Xp = (Xh[:3] / Xh[3]).T
            good = np.ones(len(Xp), bool)
            for Pm, pp, ci in ((Pa, pa, ia), (Pb, pb, ib)):
                xh = (Pm @ np.hstack([Xp, np.ones((len(Xp), 1))]).T).T
                good &= xh[:, 2] > 0
                good &= np.linalg.norm(xh[:, :2] / xh[:, 2:3] - pp, axis=1) < 4
            ca = -_rmat(cams[ia][:3]).T @ cams[ia][3:]
            cb = -_rmat(cams[ib][:3]).T @ cams[ib][3:]
            da, db = Xp - ca, Xp - cb
            cosang = np.sum(da * db, 1) / (np.linalg.norm(da, axis=1) * np.linalg.norm(db, axis=1) + 1e-12)
            good &= cosang < math.cos(math.radians(1.5))
            X[lab[lst[good, 0]]] = Xp[good]

    def bundle(ff, iters=30):
        idx = sorted(cams)
        pos = {k: s for s, k in enumerate(idx)}
        reg = np.isin(node_img, idx) & (lab >= 0)
        reg &= ~np.isnan(X[np.maximum(lab, 0), 0])
        nodes = np.nonzero(reg)[0]
        tr = np.unique(lab[nodes])
        if len(tr) > 6000:  # enough points: keep it quick
            tr = np.random.default_rng(0).choice(tr, 6000, replace=False)
            nodes = nodes[np.isin(lab[nodes], tr)]
        tpos = {t: s for s, t in enumerate(tr)}
        ci = np.array([pos[node_img[nd]] for nd in nodes])
        pi = np.array([tpos[lab[nd]] for nd in nodes])
        ff, cc, XX = _ba(ff, np.array([cams[k] for k in idx]), X[tr], (ci, pi, uv_all[nodes]), c, iters)
        for k in idx:
            cams[k] = cc[pos[k]]
        X[tr] = XX
        # points that still do not fit are dropped
        Pc = _rotate(XX[pi], cc[ci, :3]) + cc[ci, 3:]
        err = np.linalg.norm(ff * Pc[:, :2] / Pc[:, 2:3] + c - uv_all[nodes], axis=1)
        bad = np.unique(pi[(err > 6) | (Pc[:, 2] <= 0)])
        X[tr[bad]] = np.nan
        return ff

    triangulate(f)
    f = bundle(f)
    tried = set()
    while True:
        progress(30 + 35 * len(cams) / n, "Working out where each picture was taken")
        best = None
        for i in range(n):
            if i in cams or i in tried:
                continue
            nd = np.arange(off[i], off[i + 1])
            l = lab[nd]
            ok = (l >= 0)
            ok[ok] = ~np.isnan(X[l[ok], 0])
            if best is None or ok.sum() > best[1]:
                best = (i, ok.sum(), nd[ok])
        if best is None or best[1] < 12:
            break
        i, _, nd = best
        tried.add(i)
        okp, rv, tv, inl = cv2.solvePnPRansac(X[lab[nd]].astype("float64"), uv_all[nd].astype("float64"), K(f), None,
                                              iterationsCount=500, reprojectionError=4.0, flags=cv2.SOLVEPNP_SQPNP)
        # placed only when most of its points agree (a side seen flat can also fit a mirrored position)
        if not okp or inl is None or len(inl) < max(15, 0.4 * len(nd)):
            continue
        inl = inl.ravel()
        rv, tv = cv2.solvePnPRefineLM(X[lab[nd[inl]]].astype("float64"), uv_all[nd[inl]].astype("float64"), K(f), None, rv, tv)
        cams[i] = np.concatenate([rv.ravel(), tv.ravel()])
        tried.clear()
        triangulate(f)
        if len(cams) % 4 == 0:
            f = bundle(f, 20)
    f = bundle(f, 60)
    triangulate(f)
    out = [cams.get(i) for i in range(n)]
    return out, f, X[~np.isnan(X[:, 0])]


def sensor_cameras(angles):
    """Fallback: cameras from the phone's angle sensors only, on a sphere around the unit, all looking at its centre."""
    out = []
    for yaw, pitch in angles:
        a, e = math.radians(yaw), math.radians(pitch)
        d = np.array([math.sin(a) * math.cos(e), math.sin(e), -math.cos(a) * math.cos(e)])  # viewing direction (y up)
        C = -d * 3.0
        z = d
        x = np.cross(z, [0, 1, 0])
        x = x / (np.linalg.norm(x) + 1e-9)
        y = np.cross(z, x)
        R = np.stack([x, y, z])
        out.append(np.concatenate([_rvec(R), -R @ C]))
    return out


# ---------------------------------------------------------------- 2. shape from the outlines
def frame_of(cams, X):
    """A frame for the unit: centre, axes (x right, y up, z to the front = towards the first picture)."""
    Rs = [_rmat(cm[:3]) for cm in cams]
    Cs = np.array([-R.T @ cm[3:] for R, cm in zip(Rs, cams)])
    up = np.mean([-R.T @ np.array([0, 1.0, 0]) for R in Rs], axis=0)  # phones are held upright
    up /= np.linalg.norm(up)
    if len(X) >= 30:
        ctr = np.median(X, axis=0)
    else:  # the point all cameras look at
        A, b = np.zeros((3, 3)), np.zeros(3)
        for R, C in zip(Rs, Cs):
            d = R.T @ np.array([0, 0, 1.0])
            M = np.eye(3) - np.outer(d, d)
            A += M
            b += M @ C
        ctr = np.linalg.lstsq(A, b, rcond=None)[0]
    fr = Cs[0] - ctr
    fr -= up * fr.dot(up)
    fr /= np.linalg.norm(fr) + 1e-12
    x = np.cross(up, fr)
    return ctr, np.stack([x, up, fr]), Cs


def carve(masks, cams, f, c, ctr, B, half, res=110, tol=None, progress=lambda p, m: None):
    """Voxels inside the unit's outline in (nearly) every picture. half: half-size of the box searched, per axis."""
    import cv2
    n = len(cams)
    nx, ny, nz = [max(8, int(res * h / max(half))) for h in half]
    gx, gy, gz = [np.linspace(-h, h, k) for h, k in zip(half, (nx, ny, nz))]
    G = np.stack(np.meshgrid(gx, gy, gz, indexing="ij"), -1).reshape(-1, 3)
    W = ctr + G @ B  # unit frame -> world
    out_votes = np.zeros(len(W), np.int16)
    seen = np.zeros(len(W), np.int16)
    for k, (m, cm) in enumerate(zip(masks, cams)):
        progress(68 + 14 * k / n, "Shaping the unit from its outline")
        mm = cv2.dilate((m > 0.5).astype("uint8"), np.ones((3, 3), "uint8"))
        h, w = mm.shape
        Pc = W @ _rmat(cm[:3]).T + cm[3:]
        z = Pc[:, 2]
        u = np.round(f * Pc[:, 0] / np.maximum(z, 1e-6) + c[0]).astype(int)
        v = np.round(f * Pc[:, 1] / np.maximum(z, 1e-6) + c[1]).astype(int)
        inb = (z > 0) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        seen += inb
        outside = np.ones(len(W), bool)
        outside[inb] = mm[v[inb], u[inb]] == 0
        out_votes += inb & outside
    if tol is None:
        tol = max(1, round(0.06 * n))
    occ = ((out_votes <= tol) & (seen >= 3)).reshape(nx, ny, nz)
    return occ, (gx, gy, gz)


def mesh_from(occ, grid):
    from scipy import ndimage
    from skimage import measure
    lab, k = ndimage.label(occ)
    if k == 0:
        return None
    sizes = ndimage.sum(occ, lab, range(1, k + 1))
    occ = lab == (1 + int(np.argmax(sizes)))  # the unit, without stray bits
    vol = ndimage.gaussian_filter(np.pad(occ, 2).astype("float32"), 1.0)
    V, F, Nn, _ = measure.marching_cubes(vol, 0.5)
    gx, gy, gz = grid
    step = np.array([gx[1] - gx[0], gy[1] - gy[0], gz[1] - gz[0]])
    V = (V - 2) * step + np.array([gx[0], gy[0], gz[0]])
    return V, F[:, ::-1].copy(), -Nn  # outward normals, faces turned to match


# ---------------------------------------------------------------- 3. colour
def colour(V, Nn, imgs, masks, cams, f, c, ctr, B):
    Wv = ctr + V @ B
    Wn = Nn @ B
    acc = np.zeros((len(V), 3))
    wsum = np.zeros(len(V))
    size = np.ptp(V, axis=0).max()
    for im, cm in zip(imgs, cams):
        R = _rmat(cm[:3])
        Pc = Wv @ R.T + cm[3:]
        C = -R.T @ cm[3:]
        h, w = im.shape[:2]
        z = Pc[:, 2]
        u = f * Pc[:, 0] / np.maximum(z, 1e-6) + c[0]
        v = f * Pc[:, 1] / np.maximum(z, 1e-6) + c[1]
        d = C - Wv
        d /= np.linalg.norm(d, axis=1)[:, None]
        facing = np.sum(d * Wn, 1)
        ok = (z > 0) & (u >= 0) & (u < w - 1) & (v >= 0) & (v < h - 1) & (facing > 0.15)
        # hidden behind another part of the unit? (a depth map of the surface points, at half size)
        s = 2
        ui, vi = (u / s).astype(int), (v / s).astype(int)
        zb = np.full((h // s + 1, w // s + 1), np.inf)
        idx = np.nonzero(ok)[0]
        for du in (-1, 0, 1):
            for dv in (-1, 0, 1):
                uu, vv = np.clip(ui[idx] + du, 0, w // s), np.clip(vi[idx] + dv, 0, h // s)
                np.minimum.at(zb, (vv, uu), z[idx])
        ok[idx] &= z[idx] <= zb[vi[idx], ui[idx]] + 0.03 * size
        idx = np.nonzero(ok)[0]
        col = im[np.round(v[idx]).astype(int), np.round(u[idx]).astype(int)].astype(float)
        wt = facing[idx] ** 4
        acc[idx] += col * wt[:, None]
        wsum[idx] += wt
    out = np.full((len(V), 3), 150.0)
    has = wsum > 0
    out[has] = acc[has] / wsum[has][:, None]
    return np.clip(out, 0, 255).astype("uint8")


# ---------------------------------------------------------------- 4. files
def write_glb(path, V, Nn, C, F):
    V = V.astype("<f4")
    Nn = (Nn / (np.linalg.norm(Nn, axis=1)[:, None] + 1e-12)).astype("<f4")
    C4 = np.hstack([C, np.full((len(C), 1), 255, "uint8")]).astype("u1")
    I = F.astype("<u4").ravel()
    parts, views, acc = [], [], []
    off = 0
    for arr, target in ((V, 34962), (Nn, 34962), (C4, 34962), (I, 34963)):
        b = arr.tobytes()
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b), "target": target})
        pad = (-len(b)) % 4
        parts.append(b + b"\0" * pad)
        off += len(b) + pad
    acc = [
        {"bufferView": 0, "componentType": 5126, "count": len(V), "type": "VEC3", "min": V.min(0).tolist(), "max": V.max(0).tolist()},
        {"bufferView": 1, "componentType": 5126, "count": len(V), "type": "VEC3"},
        {"bufferView": 2, "componentType": 5121, "normalized": True, "count": len(V), "type": "VEC4"},
        {"bufferView": 3, "componentType": 5125, "count": len(I), "type": "SCALAR"},
    ]
    gl = {"asset": {"version": "2.0", "generator": "Seakuda shipping check"}, "scene": 0, "scenes": [{"nodes": [0]}],
          "nodes": [{"mesh": 0, "name": "unit"}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "indices": 3, "material": 0}]}],
          "materials": [{"pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0, "roughnessFactor": 0.9}, "doubleSided": True}],
          "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": off}]}
    js = json.dumps(gl, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binb = b"".join(parts)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + 8 + len(binb)))
        fh.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        fh.write(struct.pack("<II", len(binb), 0x004E4942) + binb)


VIEWS = [  # name, azimuth (0 = front, 90 = right side), elevation
    ("front", 0, 12), ("right", 90, 12), ("back", 180, 12), ("left", -90, 12), ("top", 0, 89),
    ("front-right", 40, 30), ("back-left", -140, 30), ("front-left", -40, 30), ("back-right", 140, 30)]


def render(V, Nn, C, F, az, el, size=720):
    """A picture of the model from one angle (z-sorted triangles, soft light from the viewer)."""
    import cv2
    a, e = math.radians(az), math.radians(el)
    d = np.array([math.sin(a) * math.cos(e), math.sin(e), math.cos(a) * math.cos(e)])  # from the unit to the eye
    z = -d
    upv = np.array([0, 0, -1.0]) if el > 80 else np.array([0, 1.0, 0])
    x = np.cross(upv, z)
    x /= np.linalg.norm(x)
    y = np.cross(z, x)
    R = np.stack([x, -y, z])  # image y downwards
    P = V @ R.T
    r = np.linalg.norm(V, axis=1).max()
    s = 2
    S = size * s
    k = 0.45 * S / r
    uv = P[:, :2] * k + S / 2
    img = np.full((S, S, 3), 255, "uint8")
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    fn /= np.linalg.norm(fn, axis=1)[:, None] + 1e-12
    light = np.clip(0.55 + 0.45 * np.abs(fn @ d) + 0.1 * (fn @ np.array([0, 1.0, 0])), 0, 1.15)
    front = fn @ d > -0.05
    order = np.argsort(-P[F, 2].mean(1))
    col = (C[F].mean(1) * light[:, None]).clip(0, 255).astype(int)
    for t in order:
        if not front[t]:
            continue
        cv2.fillConvexPoly(img, np.round(uv[F[t]] * 4).astype(np.int32), tuple(int(v) for v in col[t]), cv2.LINE_8, 2)
    img = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
    return img


def build(frames, angles, mask_fn, out_dir, progress=lambda p, m: None):
    """frames: list of RGB arrays (same size), angles: [(yaw, pitch)] from the phone (or None), mask_fn(rgb) -> 0..1
    mask. Writes model.glb and view_<name>.jpg in out_dir. Returns a report dict."""
    import os
    import cv2
    progress(1, "Finding the unit in each picture")
    masks = []
    for k, im in enumerate(frames):
        masks.append(mask_fn(im))
        progress(1 + 2 * (k + 1) / len(frames), "Finding the unit in each picture")
    keep = [k for k, m in enumerate(masks) if 0.01 < (m > 0.5).mean() < 0.97]
    if len(keep) < 6:
        raise ValueError("The unit could not be found in enough pictures.")
    imgs = [frames[k] for k in keep]
    masks = [masks[k] for k in keep]
    h, w = imgs[0].shape[:2]
    c = np.array([w / 2, h / 2])
    cams, f, X = solve_cameras(imgs, masks, progress)
    placed = [k for k, cm in enumerate(cams) if cm is not None]
    how = "points"
    if len(placed) < max(6, 0.5 * len(imgs)):
        if not angles or any(a is None for a in angles):
            raise ValueError("The pictures could not be put together. Take them again, moving slowly all the way round.")
        how = "sensors"
        ang = [angles[k] for k in keep]
        cams = sensor_cameras(ang)
        placed = list(range(len(imgs)))
        f = 0.8 * max(w, h)
        X = np.zeros((0, 3))
    if how == "points":
        ups = np.array([-_rmat(cams[k][:3]).T @ np.array([0, 1.0, 0]) for k in placed])
        med = np.median(ups, axis=0)
        med /= np.linalg.norm(med)
        placed = [k for k, u in zip(placed, ups) if u @ med > 0.2]
    cams_p = [cams[k] for k in placed]
    masks_p = [masks[k] for k in placed]
    imgs_p = [imgs[k] for k in placed]
    ctr, B, Cs = frame_of(cams_p, X)
    # how big a box to search: from the 3D points (or the camera distance)
    if len(X) >= 30:
        L = (X - ctr) @ B.T
        half = np.maximum(np.percentile(np.abs(L), 97, axis=0) * 1.6, 1e-3)
        half = np.maximum(half, 0.35 * half.max())
    else:
        dist = np.median(np.linalg.norm(Cs - ctr, axis=1))
        half = np.full(3, 0.45 * dist * max(w, h) / (2 * f))
    occ, grid = carve(masks_p, cams_p, f, c, ctr, B, half, progress=progress)
    # the unit touches the edge of the box searched: search a bigger box
    for _ in range(2):
        if occ[[0, -1]].any() or occ[:, [0, -1]].any() or occ[:, :, [0, -1]].any():
            half = half * 1.5
            occ, grid = carve(masks_p, cams_p, f, c, ctr, B, half, progress=progress)
    progress(84, "Making the 3D surface")
    m = mesh_from(occ, grid)
    if m is None:
        raise ValueError("No solid shape came out. Take the pictures again with the whole unit in view.")
    V, F, Nn = m
    progress(88, "Painting the colours on")
    C = colour(V, Nn, imgs_p, masks_p, cams_p, f, c, ctr, B)
    finish(V, Nn, C, F, out_dir, progress)
    used = set(keep[k] for k in placed)
    progress(100, "Done")
    return {"how": how, "pictures": len(frames), "placed": len(placed), "unused": [k for k in range(len(frames)) if k not in used],
            "faces": int(len(F)), "focal": float(f / max(w, h))}


def square_up(V, Nn, F):
    """Level the model on its own flat sides (most units are boxes): up = the main flat surface near "up",
    then turned so its sides face front / right / back / left, keeping the side nearest the first picture in front."""
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    area = np.linalg.norm(fn, axis=1)
    n = fn / (area[:, None] + 1e-12)
    R = np.eye(3)
    near = n[:, 1] > np.cos(np.radians(25))
    if area[near].sum() > 0.03 * area.sum():
        up = (n[near] * area[near, None]).sum(0)
        up /= np.linalg.norm(up)
        v = np.cross([0, 1.0, 0], up)
        s, c = np.linalg.norm(v), up[1]
        if s > 1e-6:
            K = np.array([[0, -v[2], v[1]], [v[2], 0, -v[0]], [-v[1], v[0], 0]])
            R = (np.eye(3) + K + K @ K * ((1 - c) / s ** 2)).T  # turns `up` onto +y
    n2 = n @ R.T
    side = np.abs(n2[:, 1]) < 0.3
    if area[side].sum() > 0.05 * area.sum():
        ang = np.arctan2(n2[side, 0], n2[side, 2]) * 4  # four sides: the same angle 90 degrees apart
        w = area[side]
        a = np.arctan2((w * np.sin(ang)).sum(), (w * np.cos(ang)).sum()) / 4
        ca, sa = np.cos(-a), np.sin(-a)
        R = np.array([[ca, 0, sa], [0, 1, 0], [-sa, 0, ca]]) @ R
    return V @ R.T, Nn @ R.T


def finish(V, Nn, C, F, out_dir, progress=lambda p, m: None):
    """The model file and the check pictures. V in the unit's frame (x right, y up, z front)."""
    import os
    import cv2
    V, Nn = square_up(V, Nn, F)
    sc = 1.0 / np.ptp(V, axis=0).max()  # longest side = 1 (the real size is not known from pictures)
    V = (V - (V.max(0) + V.min(0)) / 2) * sc
    write_glb(os.path.join(out_dir, "model.glb"), V, Nn, C, F)
    progress(93, "Making the check pictures")
    for name, az, el in VIEWS:
        cv2.imwrite(os.path.join(out_dir, f"view_{name}.jpg"), cv2.cvtColor(render(V, Nn, C, F, az, el), cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 88])


SIDES = [("front", 0), ("right", 6), ("back", 12), ("left", 18)]  # side slots: 24 around (15 degrees each), 0 = front


def side_photos(folder, lst):
    """The sharpest real picture of each side (and of the top): pictures for checking, next to the 3D model."""
    import os
    from PIL import Image, ImageOps
    def best(ok):
        c = [x for x in lst if x.get("slot") is not None and ok(x["slot"])]
        return max(c, key=lambda x: x.get("sharp") or 0) if c else None
    want = [(n, (lambda s0: lambda s: min((s - s0) % 24, (s0 - s) % 24) <= 1 and s < 24)(s0)) for n, s0 in SIDES]
    want.append(("top", lambda s: s >= 24))
    for name, ok in want:
        x = best(ok)
        if x:
            with Image.open(os.path.join(folder, "frames", x["name"])) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((1400, 1400))
                im.save(os.path.join(folder, f"photo_{name}.jpg"), "JPEG", quality=88)


def build_scan(folder, mask_fn, progress=lambda p, m: None, colmap=None):
    """A shipping check's pictures (folder/frames.json) -> model.glb, view_*.jpg, photo_*.jpg in the folder."""
    import os
    from PIL import Image, ImageOps
    lst = json.load(open(os.path.join(folder, "frames.json"), encoding="utf-8"))
    for n in os.listdir(folder):
        if n.startswith(("view_", "photo_")) or n == "model.glb":
            os.remove(os.path.join(folder, n))
    side_photos(folder, lst)
    note = ""
    if colmap:
        try:
            from scan_colmap import build_colmap
            rep = build_colmap(folder, lst, mask_fn, colmap, progress)
            rep["how"] = "colmap"
            return rep
        except Exception as e:  # the graphics-card way did not work: the PC's own way
            note = f"Graphics card step: {e}. "
    frames, angles = [], []
    for x in lst:
        with Image.open(os.path.join(folder, "frames", x["name"])) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((900, 900))
            frames.append(np.asarray(im))
        angles.append((-x["yaw"], x["pitch"]) if x.get("yaw") is not None and x.get("pitch") is not None else None)
    sz = frames[0].shape[:2]
    keep = [k for k, im in enumerate(frames) if im.shape[:2] == sz]
    rep = build([frames[k] for k in keep], [angles[k] for k in keep], mask_fn, folder, progress)
    rep["note"] = note + ("Rough model: made from the phone's angle sensors only." if rep["how"] == "sensors" else "")
    return rep
