"""Shipping check, the detailed way: COLMAP (tools/colmap, uses the NVIDIA graphics card).

The worker walks round a unit standing still, so the whole picture (the table too) helps to work out where each
picture was taken. Then a depth map per picture (graphics card), only the unit's part of them (background removed
with the same AI model as part photos) merged into one surface, coloured from the pictures.
"""
import json
import os
import shutil
import subprocess
import time

import numpy as np

import scan3d


def _run(exe, args, log, timeout=3600):
    env = dict(os.environ)
    bindir = os.path.dirname(exe)
    env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
    env["QT_PLUGIN_PATH"] = os.path.join(os.path.dirname(bindir), "plugins")
    env["QT_QPA_PLATFORM"] = "offscreen"
    with open(log, "a", encoding="utf-8", errors="replace") as fh:
        fh.write(f"\n$ colmap {' '.join(args)}\n")
        fh.flush()
        p = subprocess.run([exe] + args, stdout=fh, stderr=subprocess.STDOUT, env=env, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0:
        tail = open(log, encoding="utf-8", errors="replace").read()[-600:]
        raise RuntimeError(f"{args[0]} stopped ({p.returncode}): {tail.strip().splitlines()[-1] if tail.strip() else ''}")


def read_ply(path):
    """Vertices (n,3), colours (n,3 uint8 or None), faces (m,3) from a binary or text PLY file."""
    with open(path, "rb") as fh:
        head = []
        while True:
            ln = fh.readline().decode("ascii", "replace").strip()
            head.append(ln)
            if ln == "end_header":
                break
        data = fh.read()
    fmt = next(l.split()[1] for l in head if l.startswith("format"))
    elems, cur = [], None
    for l in head:
        t = l.split()
        if t[0] == "element":
            cur = [t[1], int(t[2]), []]
            elems.append(cur)
        elif t[0] == "property" and cur is not None:
            cur[2].append(t[1:])
    T = {"float": "f4", "float32": "f4", "double": "f8", "uchar": "u1", "uint8": "u1", "char": "i1", "int": "i4",
         "int32": "i4", "uint": "u4", "uint32": "u4", "short": "i2", "ushort": "u2"}
    V = C = F = None
    if fmt == "ascii":
        lines = data.decode("ascii").split("\n")
        k = 0
        for name, n, props in elems:
            rows = [lines[k + i].split() for i in range(n)]
            k += n
            if name == "vertex":
                names = [p[-1] for p in props]
                arr = np.array(rows, float)
                V = arr[:, [names.index(a) for a in "xyz"]]
                if "red" in names:
                    C = arr[:, [names.index(a) for a in ("red", "green", "blue")]].astype("u1")
            elif name == "face":
                F = np.array([r[1:4] for r in rows], int)
        return V, C, F
    end = "<" if "little" in fmt else ">"
    off = 0
    for name, n, props in elems:
        if any(p[0] == "list" for p in props):  # faces: a count then the corners (triangles expected)
            p = next(p for p in props if p[0] == "list")
            ct, it = end + T[p[1]], end + T[p[2]]
            dt = np.dtype([("n", ct), ("i", it, (3,))])
            arr = np.frombuffer(data, dt, count=n, offset=off)
            off += n * dt.itemsize
            if name == "face":
                F = arr["i"].astype(np.int64)
        else:
            dt = np.dtype([(p[-1], end + T[p[0]]) for p in props])
            arr = np.frombuffer(data, dt, count=n, offset=off)
            off += n * dt.itemsize
            if name == "vertex":
                V = np.stack([arr["x"], arr["y"], arr["z"]], 1).astype(float)
                if "red" in arr.dtype.names:
                    C = np.stack([arr["red"], arr["green"], arr["blue"]], 1).astype("u1")
    return V, C, F


def read_model_txt(d):
    """COLMAP text model: {name: (R, t)} and the (pinhole) camera fx, fy, cx, cy, w, h."""
    cams = {}
    for l in open(os.path.join(d, "cameras.txt"), encoding="utf-8"):
        if l.startswith("#") or not l.strip():
            continue
        t = l.split()
        p = [float(x) for x in t[4:]]
        if t[1] == "PINHOLE":
            cams[int(t[0])] = (p[0], p[1], p[2], p[3], int(t[2]), int(t[3]))
        else:  # SIMPLE_PINHOLE / SIMPLE_RADIAL: f, cx, cy
            cams[int(t[0])] = (p[0], p[0], p[1], p[2], int(t[2]), int(t[3]))
    imgs = {}
    lines = [l for l in open(os.path.join(d, "images.txt"), encoding="utf-8") if not l.startswith("#")]
    for k in range(0, len(lines) - 1, 2):
        t = lines[k].split()
        if len(t) < 10:
            continue
        qw, qx, qy, qz = map(float, t[1:5])
        R = np.array([[1 - 2 * (qy * qy + qz * qz), 2 * (qx * qy - qz * qw), 2 * (qx * qz + qy * qw)],
                      [2 * (qx * qy + qz * qw), 1 - 2 * (qx * qx + qz * qz), 2 * (qy * qz - qx * qw)],
                      [2 * (qx * qz - qy * qw), 2 * (qy * qz + qx * qw), 1 - 2 * (qx * qx + qy * qy)]])
        imgs[t[9]] = (R, np.array(list(map(float, t[5:8]))), cams[int(t[8])])
    return imgs


def build_colmap(folder, lst, mask_fn, exe, progress):
    from PIL import Image, ImageOps
    import cv2
    work = os.path.join(folder, "work")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(os.path.join(work, "images"))
    log = os.path.join(folder, "colmap.log")
    open(log, "w").close()
    t0 = time.time()
    progress(2, "Preparing the pictures")
    names, order = [], []
    for k, x in enumerate(lst):
        with Image.open(os.path.join(folder, "frames", x["name"])) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((1600, 1600))
            n = f"f_{k:03d}.jpg"
            im.save(os.path.join(work, "images", n), "JPEG", quality=94)
            names.append(n)
    db = os.path.join(work, "db.db")
    progress(5, "Finding points (graphics card)")
    _run(exe, ["feature_extractor", "--database_path", db, "--image_path", os.path.join(work, "images"),
               "--ImageReader.single_camera", "1", "--ImageReader.camera_model", "SIMPLE_RADIAL",
               "--FeatureExtraction.use_gpu", "1", "--SiftExtraction.max_num_features", "8192"], log)
    progress(12, "Matching the pictures (graphics card)")
    _run(exe, ["exhaustive_matcher", "--database_path", db, "--FeatureMatching.use_gpu", "1"], log)
    progress(22, "Working out where each picture was taken")
    sp = os.path.join(work, "sparse")
    os.makedirs(sp)
    def count(m):
        _run(exe, ["model_converter", "--input_path", m, "--output_path", m, "--output_type", "TXT"], log)
        return len(read_model_txt(m))
    sizes = {}
    # first the usual settings; when not all pictures fit, again with more forgiving ones
    for k, extra in enumerate([[], ["--Mapper.init_min_num_inliers", "40", "--Mapper.init_min_tri_angle", "6",
                                    "--Mapper.abs_pose_min_num_inliers", "15", "--Mapper.abs_pose_min_inlier_ratio", "0.15"]]):
        out = os.path.join(sp, f"try{k}")
        os.makedirs(out)
        try:
            _run(exe, ["mapper", "--database_path", db, "--image_path", os.path.join(work, "images"), "--output_path", out] + extra, log)
        except RuntimeError:
            continue
        for d in os.listdir(out):
            if os.path.isdir(os.path.join(out, d)):
                sizes[os.path.join(out, d)] = count(os.path.join(out, d))
        if sizes and max(sizes.values()) >= 0.85 * len(names):
            break
    if not sizes:
        raise RuntimeError("the pictures could not be put together")
    best = max(sizes, key=sizes.get)
    placed = sizes[best]
    if placed < max(8, 0.5 * len(names)):
        raise RuntimeError(f"only {placed} of {len(names)} pictures could be placed")
    progress(32, "Getting the pictures ready for depth")
    dense = os.path.join(work, "dense")
    _run(exe, ["image_undistorter", "--image_path", os.path.join(work, "images"), "--input_path", best,
               "--output_path", dense, "--max_image_size", "1200",
               "--num_patch_match_src_images", "10"], log)
    progress(36, "Finding the unit in each picture")
    dimg = os.path.join(dense, "images")
    dmask = os.path.join(dense, "masks")
    os.makedirs(dmask, exist_ok=True)
    masks = {}
    dn = sorted(os.listdir(dimg))
    for k, n in enumerate(dn):
        rgb = np.asarray(Image.open(os.path.join(dimg, n)).convert("RGB"))
        m = mask_fn(rgb) > 0.5
        masks[n] = m
        cv2.imwrite(os.path.join(dmask, n + ".png"), cv2.dilate(m.astype("uint8") * 255, np.ones((7, 7), "uint8")))
        progress(36 + 10 * (k + 1) / len(dn), "Finding the unit in each picture")
    progress(47, "Measuring depth in every picture (graphics card)")
    _run(exe, ["patch_match_stereo", "--workspace_path", dense, "--PatchMatchStereo.max_image_size", "800", "--PatchMatchStereo.num_iterations", "4",
               "--PatchMatchStereo.geom_consistency", "true", "--PatchMatchStereo.gpu_index", "0"], log, timeout=7200)
    progress(78, "Putting the depth together")
    fused = os.path.join(dense, "fused.ply")
    _run(exe, ["stereo_fusion", "--workspace_path", dense, "--input_type", "geometric", "--output_path", fused,
               "--StereoFusion.mask_path", dmask, "--StereoFusion.min_num_pixels", "4"], log)
    progress(84, "Making the 3D surface")
    meshed = os.path.join(dense, "meshed.ply")
    _run(exe, ["poisson_mesher", "--input_path", fused, "--output_path", meshed, "--PoissonMeshing.depth", "10",
               "--PoissonMeshing.trim", "2"], log)  # plain surfaces (no depth there) are closed over
    V, C, F = read_ply(meshed)
    if V is None or F is None or not len(F):
        raise RuntimeError("no surface came out")
    # only the unit: points that fall outside its outline in most pictures are cut away (the table, loose bits)
    _run(exe, ["model_converter", "--input_path", os.path.join(dense, "sparse"), "--output_path", os.path.join(dense, "sparse"),
               "--output_type", "TXT"], log)
    model = read_model_txt(os.path.join(dense, "sparse"))
    out_v, seen = np.zeros(len(V), int), np.zeros(len(V), int)
    for n, (R, t, (fx, fy, cx, cy, w, h)) in model.items():
        if n not in masks:
            continue
        Pc = V @ R.T + t
        z = Pc[:, 2]
        u = np.round(fx * Pc[:, 0] / np.maximum(z, 1e-6) + cx).astype(int)
        v = np.round(fy * Pc[:, 1] / np.maximum(z, 1e-6) + cy).astype(int)
        inb = (z > 0) & (u >= 0) & (u < w) & (v >= 0) & (v < h)
        mk = cv2.dilate(masks[n].astype("uint8"), np.ones((9, 9), "uint8")).astype(bool)
        seen += inb
        o = np.zeros(len(V), bool)
        o[inb] = ~mk[v[inb], u[inb]]
        out_v += o
    keepv = (seen >= 3) & (out_v <= 0.15 * seen)
    F = F[keepv[F].all(1)]
    # the biggest piece only
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    if len(F):
        e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]]])
        _, lab = connected_components(coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), shape=(len(V), len(V))), directed=False)
        big = np.bincount(lab[F[:, 0]]).argmax()
        F = F[lab[F[:, 0]] == big]
    if len(F) < 200:
        raise RuntimeError("the surface of the unit could not be found")
    used = np.unique(F)
    remap = np.full(len(V), -1)
    remap[used] = np.arange(len(used))
    V, C, F = V[used], (C[used] if C is not None else np.full((len(used), 3), 160, "u1")), remap[F]
    # not too heavy for a phone: about 200 000 triangles at most
    if len(F) > 200000:
        progress(88, "Simplifying the surface")
        tmp = os.path.join(dense, "cut.ply")
        _write_ply(tmp, V, C, F)
        simp = os.path.join(dense, "simple.ply")
        _run(exe, ["mesh_simplifier", "--input_path", tmp, "--output_path", simp,
                   "--MeshSimplification.target_face_ratio", f"{200000 / len(F):.4f}"], log)
        V2, C2, F2 = read_ply(simp)
        if V2 is not None and F2 is not None and len(F2) > 1000:
            if C2 is None:  # colours from the nearest point of the full surface
                from scipy.spatial import cKDTree
                C2 = C[cKDTree(V).query(V2)[1]]
            V, C, F = V2, C2, F2
    # the unit's own frame: up from how the phone was held, front = where the first picture was taken
    cams = [np.concatenate([scan3d._rvec(R), t]) for n, (R, t, _) in sorted(model.items())]
    ctr, B, _ = scan3d.frame_of(cams, V)
    Vl = (V - ctr) @ B.T
    Nn = _normals(Vl, F)
    scan3d.finish(Vl, Nn, C, F, folder, progress)
    if not os.environ.get("SEAKUDA_KEEP_WORK"):
        shutil.rmtree(work, ignore_errors=True)
    progress(100, "Done")
    return {"pictures": len(names), "placed": placed, "faces": int(len(F)), "seconds": round(time.time() - t0)}


def _normals(V, F):
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    N = np.zeros_like(V)
    for k in range(3):
        np.add.at(N, F[:, k], fn)
    return N / (np.linalg.norm(N, axis=1)[:, None] + 1e-12)


def _write_ply(path, V, C, F):
    with open(path, "wb") as fh:
        fh.write((f"ply\nformat binary_little_endian 1.0\nelement vertex {len(V)}\nproperty float x\nproperty float y\n"
                  f"property float z\nproperty uchar red\nproperty uchar green\nproperty uchar blue\nelement face {len(F)}\n"
                  "property list uchar int vertex_indices\nend_header\n").encode())
        v = np.zeros(len(V), dtype=[("p", "<f4", 3), ("c", "u1", 3)])
        v["p"], v["c"] = V, C
        fh.write(v.tobytes())
        f = np.zeros(len(F), dtype=[("n", "u1"), ("i", "<i4", 3)])
        f["n"], f["i"] = 3, F
        fh.write(f.tobytes())
