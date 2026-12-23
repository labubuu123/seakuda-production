"""Places outside photos on the 3D shape, in a program of its own: the website stays fast, and the memory (also of the
graphics chip) is free again when there is nothing to do. app.py starts it and talks to it: one line of JSON per photo,
up to three jobs side by side; an answer carries the number of its job.
The product is cut out on the graphics chip when data/gpu holds onnxruntime-directml, otherwise on the processor."""
import base64
import contextlib
import ctypes
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
GPU = os.path.join(HERE, "data", "gpu")
use_gpu = "--cpu" not in sys.argv and os.path.isdir(GPU)
if use_gpu:
    sys.path.insert(0, GPU)
talk = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)  # only answers go to the website, not messages of libraries
os.dup2(2, 1)
sys.path.insert(0, HERE)
os.environ["OPENBLAS_NUM_THREADS"] = "1"  # photo3d spreads the work over the cores itself

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402

import photo3d  # noqa: E402

MODEL = os.path.expanduser("~/.rembg/models/isnet-general-use/isnet-general-use.onnx")
_net = None
# one picture at a time on the graphics chip; one answer at a time; one photo at a time gets all the cores (two at once are
# not faster together), while the graphics chip already cuts out the next one
chip, speak, cores = threading.RLock(), threading.Lock(), threading.Lock()
side_jobs, cutters, lanes = ThreadPoolExecutor(2), ThreadPoolExecutor(2), ThreadPoolExecutor(3)


def net():
    global _net, use_gpu
    if _net is None:
        o = ort.SessionOptions()
        o.log_severity_level = 3
        with contextlib.suppress(Exception):
            if use_gpu and "DmlExecutionProvider" in ort.get_available_providers():
                o.enable_mem_pattern = False
                s = ort.InferenceSession(MODEL, o, providers=[("DmlExecutionProvider", {"device_id": 0}), "CPUExecutionProvider"])
                s.run(None, {s.get_inputs()[0].name: np.zeros((1, 3, 1024, 1024), np.float32)})
                _net = s
                return _net
        use_gpu = False
        if not os.path.exists(MODEL):  # first time on a new PC: rembg fetches the file
            from rembg import new_session
            new_session("isnet-general-use")
        o = ort.SessionOptions()
        o.log_severity_level = 3
        _net = ort.InferenceSession(MODEL, o, providers=["CPUExecutionProvider"])
    return _net


def cut(im, full=False):
    """The product cut out of the photo, as a black and white picture; full = worked out at full size, for a clean edge."""
    global _net, use_gpu
    h, w = im.shape[:2]
    a = cv2.cvtColor(cv2.resize(im, (1024, 1024), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB).astype(np.float32)
    a = (a / max(a.max(), 1e-6) - .5).transpose(2, 0, 1)[None]
    with chip:
        try:
            r = net().run(None, {net().get_inputs()[0].name: a})[0][0, 0]
        except Exception:
            if not use_gpu:
                raise
            _net, use_gpu = None, False  # the graphics chip is full or gone: the processor does it
            r = net().run(None, {net().get_inputs()[0].name: a})[0][0, 0]
    r = ((r - r.min()) / max(1e-6, r.max() - r.min()) * 255).astype(np.uint8)
    k = 1 if full else min(1, 1024 / max(h, w))
    r = cv2.resize(r, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    r = cv2.morphologyEx(r, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3)))
    r = np.where(cv2.GaussianBlur(r, (0, 0), 2) < 127, 0, 255).astype(np.uint8)
    return cv2.resize(r, (w, h))


def tell(a):
    with speak:
        talk.write(json.dumps(a) + "\n")
        talk.flush()


def picture(path):
    return cv2.imdecode(np.fromfile(path, np.uint8), 1)


class Known(dict):
    """Photos of other units, per side; the files are read only when that side is looked at."""
    def get(self, side, other=()):
        return [(picture(p), v) for p, v in dict.get(self, side, ()) if os.path.isfile(p)]


def extras(im, small):
    """Barcodes in the photo, and its smaller copies."""
    for path, (size, q) in small.items():
        with contextlib.suppress(Exception):
            if not os.path.exists(path):
                k = min(1, size / max(im.shape[:2]))
                cv2.imencode(".jpg", cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(path)
    try:
        import zxingcpp
        return sorted({t for r in zxingcpp.read_barcodes(im) for t in re.split(r"[\s,;]+", r.text) if t})
    except Exception:
        return []


def job(q):
    t, n = time.time(), q.get("id")
    try:
        if q["do"] == "warm":  # someone opened the photo page: be ready before the first photo arrives
            with chip:
                net()
            m = photo3d.load(q["path"])
            v = photo3d.look(m, .3, .3, float(np.linalg.norm(m["h"])) * 3, 500)
            photo3d.lines(m, v, 320, 320)
            photo3d.shadow(m, v, 64, 64)
            for s in photo3d.SIDES[q["code"]]:
                photo3d.drawn_refs(q["path"], q["code"], s)
            a = {}
        elif q["do"] == "cut":  # a part photo, for the parts list
            im = cv2.imdecode(np.frombuffer(base64.b64decode(q["png"]), np.uint8), 1)
            a = dict(png=base64.b64encode(cv2.imencode(".png", cut(im, True))[1]).decode())
        else:
            im = picture(q["file"])
            extra = side_jobs.submit(extras, im, q.get("small") or {})
            mask = cutters.submit(lambda: cut(photo3d.smaller(im)))
            with cores:
                pose, how, sure, side = photo3d.place(q["path"], q["code"], q["side"], im, q["f"], Known(q["known"]), lambda _: mask.result(), q["move"],
                                                    lambda v, s: tell(dict(id=n, early=v, side=s)))
            a = dict(pose=pose if sure else None, how=how or "none", side=side, texts=extra.result())
    except Exception as e:
        a = dict(error=f"{type(e).__name__}: {e}")
    tell(dict(a, id=n, gpu=use_gpu, took=round(time.time() - t, 2)))


def main():
    with contextlib.suppress(Exception):  # full speed: Windows slows background programs down to save power
        k = ctypes.WinDLL("kernel32")
        k.GetCurrentProcess.restype = ctypes.c_void_p
        me = ctypes.c_void_p(k.GetCurrentProcess())
        k.SetPriorityClass(me, 0x20)
        k.SetProcessInformation(me, 4, (ctypes.c_ulong * 3)(1, 1, 0), 12)
    for line in sys.stdin:
        lanes.submit(job, json.loads(line))
    os._exit(0)  # the website is gone


if __name__ == "__main__":
    main()
