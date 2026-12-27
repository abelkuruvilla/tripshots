"""Plays a CapCut project the way its file says CapCut will: clips placed by scale and position keyframes, layer by
layer. For the tests: what it draws must match TripShots' own render."""
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np


def _at(seg, prop, t, still):
    for k in seg["common_keyframes"]:
        if k["property_type"] == prop:
            ks = k["keyframe_list"]
            return float(np.interp(t, [f["time_offset"] for f in ks], [f["values"][0] for f in ks]))
    return still


def _frame(m, t):
    if m["type"] == "photo":
        im = cv2.imread(m["path"], cv2.IMREAD_UNCHANGED)
        return im if im.shape[2] == 4 else cv2.cvtColor(im, cv2.COLOR_BGR2BGRA)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", m["path"], "-frames:v", "1", "-f",
                          "rawvideo", "-pix_fmt", "bgra", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(m["height"], m["width"], 4)


def load(folder):
    f = next(p for p in (Path(folder) / "draft_info.json", Path(folder) / "draft_content.json") if p.exists())
    return json.loads(f.read_text())


def frame(draft, t):
    """The picture (RGB) at t seconds, without texts and transitions."""
    W, H = draft["canvas_config"]["width"], draft["canvas_config"]["height"]
    mats = {m["id"]: m for m in draft["materials"]["videos"]}
    out = np.zeros((H, W, 3), np.float32)
    us = t * 1e6
    for tr in draft["tracks"]:
        if tr["type"] != "video":
            continue
        for s in tr["segments"]:
            a, d = s["target_timerange"]["start"], s["target_timerange"]["duration"]
            if not a <= us + 1 < a + d:
                continue
            m = mats[s["material_id"]]
            u = us - a
            im = _frame(m, (s["source_timerange"]["start"] + u * s["speed"]) / 1e6)
            h, w = im.shape[:2]
            k = min(W / w, H / h) * _at(s, "UNIFORM_SCALE", u, s["clip"]["scale"]["x"])
            x = _at(s, "KFTypePositionX", u, s["clip"]["transform"]["x"])
            y = _at(s, "KFTypePositionY", u, s["clip"]["transform"]["y"])
            r = _at(s, "KFTypeRotation", u, s["clip"]["rotation"])
            M = cv2.getRotationMatrix2D((w / 2 - 0.5, h / 2 - 0.5), -r, k)
            M[:, 2] += [W / 2 * (1 + x) - w / 2, H / 2 * (1 - y) - h / 2]
            lay = cv2.warpAffine(im, M, (W, H), flags=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR).astype(np.float32)
            al = lay[..., 3:] / 255
            out = out * (1 - al) + lay[..., :3] * al
    return cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_BGR2RGB)
