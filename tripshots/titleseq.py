"""A year as a title sequence, in three acts (style `year-title`, after the recap title sequences made in Blender):

* flip: the trip's photos flick past like the pages of a comic, under a colour that changes as they go;
* lineup: the person cut out of one picture per place, stepping in one after another in front of a deep colour, each
  with the place and month typed out, while the camera backs away;
* letters: the year as a block of metal with hollow digits (letters3d.py), clips playing on their inner walls; the
  camera starts inside one, flies out, the block turns to metal and a second word swings in beside it.

Each act is one slot of the plan: a segment with `panel: "scene"` (so everything that edits single shots leaves it
alone), `scene` {kind, dur, ...its timings in seconds, words and colours} and `clips` (the shots it shows, coloured by
the grade like any others). render.py draws a scene once into its slot's cached clip (render_scene).

A fourth scene, the tunnel (tunnel.py, style `year-tunnel`: `title_sequence.scene: tunnel`), fills a reel by itself.
"""
from __future__ import annotations

import math
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from .util import log

KINDS = ("flip", "lineup", "letters")
FLIP_STEP = 0.17      # seconds each picture of the flip gets (nearest part of a beat)
ENTER = 0.75          # seconds between two people of the line-up (nearest number of beats)
MIN_PEOPLE, MAX_PEOPLE = 4, 9
BODY = 3.3            # face heights of body needed under a face
LAST = 1.75           # seconds the last person is held (their label is read, then the camera goes in on them)
COLORS = {"wash": ["#e0342c", "#d9802a", "#4f8f3a", "#2f7fb0"], "back": "#571a6b", "back2": "#7a2f5a",
          "ghost": "#c2185b", "accent": "#35d39a", "gold": "#ffc648"}


def rgb(c) -> np.ndarray:
    if isinstance(c, str):
        c = c.lstrip("#")
        return np.array([int(c[k:k + 2], 16) for k in (0, 2, 4)], np.float32)
    return np.asarray(c, np.float32)


def smooth(x: float, a: float = 0.0, b: float = 1.0) -> float:
    k = max(0.0, min(1.0, (x - a) / max(1e-6, b - a)))
    return k * k * (3 - 2 * k)


def _colors(sc: dict) -> dict:
    return {**COLORS, **(sc.get("colors") or {})}


# ================================================================ act 1: the flip
def flip_times(dur: float, step: float) -> list[float]:
    """When each picture lands: the first is held twice as long, so the eye gets in."""
    out, t = [0.0], 2 * step
    while t < dur - 0.6 * step:
        out.append(round(t, 4))
        t += step
    return out


def _wash(im: np.ndarray, colors: list, u: float) -> np.ndarray:
    """The picture under the act's colour at u (0..1): deep at first, gone by the end."""
    k = 0.72 * (1 - smooth(u, 0.45, 0.95))
    x = u * 1.15 * (len(colors) - 1)
    i = min(len(colors) - 2, int(x))
    col = rgb(colors[i]) * (1 - (f := min(1.0, x - i))) + rgb(colors[i + 1]) * f
    g = im.astype(np.float32)
    g = np.clip((g - 118) * 1.16 + 112, 0, 255)          # a printed page: more contrast
    lum = (g @ np.array([0.3, 0.59, 0.11], np.float32))[..., None]
    toned = lum * col / 175 + np.maximum(lum - 165, 0) * 0.5
    return np.clip(g * (1 - k) + toned * k, 0, 255)


def _swing(pic: np.ndarray, q: float, side: int, w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    """The next page on its way in at q (0..1): turned round a corner outside the frame and smeared by its speed."""
    acc = np.zeros((h, w, 3), np.float32)
    alpha = np.zeros((h, w), np.float32)
    one = np.ones((h // 4, w // 4), np.float32)
    n = 7
    for k in range(n):
        p = min(1.0, max(0.0, q + (k / (n - 1) - 0.5) * 0.3))
        rest = (1 - p) ** 1.6
        m = cv2.getRotationMatrix2D((w * (0.5 - 0.75 * side), h * 1.35), side * 44 * rest, 1 + 0.22 * rest)
        m[0, 2] += side * 0.10 * w * rest
        acc += cv2.warpAffine(pic, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        ms = m.copy()
        ms[:, 2] /= 4
        alpha += cv2.resize(cv2.warpAffine(one, ms, (w // 4, h // 4)), (w, h), interpolation=cv2.INTER_LINEAR)
    a = np.clip(alpha / n, 0, 1)
    return acc / n, a


class Flip:
    def __init__(self, sc: dict, clips: list[dict], size, color: dict, work: Path):
        from concurrent.futures import ThreadPoolExecutor

        from .render import _source_frame
        self.sc, (self.w, self.h) = sc, size
        plain = {**color, "vignette": False, "grade": {**(color.get("grade") or {}), "vignette": False, "grain": 0}}
        with ThreadPoolExecutor(6) as ex:
            got = list(ex.map(lambda c: _source_frame(c, 0.0, plain, size), clips))
        self.pics = [p for p in got if p is not None] or [np.zeros((self.h, self.w, 3), np.uint8)]
        self.at = flip_times(float(sc["dur"]), float(sc.get("step", FLIP_STEP)))
        yy, xx = np.mgrid[0:self.h, 0:self.w].astype(np.float32)
        r = ((xx / self.w - 0.5) ** 2 + (yy / self.h - 0.5) ** 2) / 0.5
        self.vig = (1 - 0.42 * r)[..., None]

    def draw(self, t: float) -> np.ndarray:
        step = float(self.sc.get("step", FLIP_STEP))
        dur = float(self.sc["dur"])
        i = max(k for k, a in enumerate(self.at) if a <= max(0.0, t) + 1e-6)
        since = max(0.0, t) - self.at[i]
        pic = self.pics[i % len(self.pics)]
        z = 1.03 + 0.10 * since                             # each page drifts a little closer
        m = cv2.getRotationMatrix2D((self.w / 2, self.h / 2), 0, z)
        im = cv2.warpAffine(pic, m, (self.w, self.h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        im = im.astype(np.float32)
        come = 0.5 * step                                    # the next page swings in over the last half
        if i + 1 < len(self.at) and self.at[i + 1] - t < come:
            q = 1 - (self.at[i + 1] - t) / come
            new, a = _swing(self.pics[(i + 1) % len(self.pics)], q, 1 if i % 2 else -1, self.w, self.h)
            im = im * (1 - a[..., None]) + new
        im = _wash(im, _colors(self.sc)["wash"], t / dur) * self.vig
        im *= 1.18 - 0.18 * smooth(t, 0.8, 2.0)               # (a dark first second is swiped past)
        return np.clip(im, 0, 255).astype(np.uint8)


# ================================================================ act 2: the line-up
def cutout(c: dict) -> dict | None:
    """The person of one line-up shot, cut out of the full picture: {rgb, a, face (cx, cy, h in the crop)}, or None when
    the cut-out isn't a clear figure with that face."""
    im, key = _picture(c)
    if im is None:
        return None
    from .popout import subject_mask
    h, w = im.shape[:2]
    m = subject_mask(im, key)
    fx, fy, fw, fh = c["face"]
    cx, cy = (fx + fw / 2) * w, (fy + fh / 2) * h
    n, lab, st, _ = cv2.connectedComponentsWithStats((m > 0.5).astype(np.uint8))
    k = lab[min(h - 1, int(cy)), min(w - 1, int(cx))]
    if k == 0:
        return None
    x, y, bw, bh = (int(v) for v in st[k, :4])
    face_h = fh * h
    face_area = m[int(fy * h):int((fy + fh) * h) + 1, int(fx * w):int((fx + fw) * w) + 1]
    # (a selfie that ends at the chest would hang in the air)
    if face_area.mean() < 0.8 or y + bh - cy < BODY * face_h or bw > 9 * face_h or y > fy * h + 0.1 * face_h:
        return None
    if _light(im[int(cy - 0.25 * face_h):int(cy + 0.25 * face_h) + 1, int(cx - 0.25 * face_h):int(cx + 0.25 * face_h) + 1]) < 0.12:
        return None                                            # a face lost in shade is nobody in a line-up
    mine = (lab == k).astype(np.uint8)
    # thin bits (a railing, a spike of rock over the hair) and what hangs on by them are the background
    ks = max(3, int(0.34 * face_h) | 1)
    body = cv2.morphologyEx(mine, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ks, ks)))
    _, parts = cv2.connectedComponents(body)
    own = parts[min(h - 1, int(cy)), min(w - 1, int(cx))]
    if own == 0:
        return None
    body = (parts == own).astype(np.uint8)
    # something as high as the face and away from it is a sign or another person, not a shoulder
    side = body[:int(cy)].copy()
    side[:, max(0, int(cx - 1.5 * face_h)):int(cx + 1.5 * face_h)] = 0
    if side.sum() > 0.3 * face_h ** 2:
        return None
    near = cv2.dilate(body, np.ones((max(3, int(0.16 * face_h) | 1),) * 2, np.uint8)) & cv2.dilate(mine, np.ones((9, 9), np.uint8))
    top = int(max(0, cy - 0.35 * face_h))
    near[:top] &= cv2.dilate(body, np.ones((max(3, int(0.05 * face_h) | 1),) * 2, np.uint8))[:top]
    ys, xs = np.nonzero(body)
    x, y, bw, bh = int(xs.min()), int(ys.min()), int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1
    if y + bh - cy < BODY * face_h:
        return None
    m = np.clip((m - 0.28) / 0.62, 0, 1) * near
    # room round the figure; no more than the body to the hips (the rest stands in the dark anyway)
    y1 = min(h, y + bh, int(cy + 6.2 * face_h))
    pad = int(0.25 * face_h)
    x0, x1, y0 = max(0, x - pad), min(w, x + bw + pad), max(0, y - pad)
    a, crop = m[y0:y1, x0:x1].copy(), im[y0:y1, x0:x1]
    # where the picture itself ends, the figure fades instead of being cut by a straight line
    fade = max(4, int(0.8 * face_h))
    ch, cw = a.shape
    ramp = np.linspace(0, 1, fade, dtype=np.float32) ** 1.5
    a[-min(ch, fade):] *= ramp[::-1][-min(ch, fade):, None]
    if x0 == 0 and x <= 2:
        a[:, :min(cw, fade)] *= ramp[None, :min(cw, fade)]
    if x1 == w and x + bw >= w - 2:
        a[:, -min(cw, fade):] *= ramp[::-1][None, -min(cw, fade):]
    if c.get("lut") and Path(str(c["lut"])).exists():
        from .grade import apply_cube
        crop = apply_cube(np.ascontiguousarray(crop), Path(c["lut"]))
    crop = _lift(crop, cx - x0, cy - y0, face_h)
    return {"rgb": np.ascontiguousarray(crop), "a": a, "face": (cx - x0, cy - y0, face_h)}


def _light(part: np.ndarray) -> float:
    return float(np.median(part @ np.array([0.3, 0.59, 0.11]))) / 255


def _lift(rgb_: np.ndarray, cx: float, cy: float, fh: float) -> np.ndarray:
    """A face in shade, brought up to where it reads against the dark (a curve: the highlights stay)."""
    r = 0.3 * fh
    part = rgb_[int(max(0, cy - r)):int(cy + r) + 1, int(max(0, cx - r)):int(cx + r) + 1]
    if not part.size:
        return rgb_
    y = _light(part)
    if not 0.01 < y < 0.36:
        return rgb_
    g = max(0.62, math.log(0.36) / math.log(y))
    return cv2.LUT(np.ascontiguousarray(rgb_), np.clip((np.arange(256) / 255.0) ** g * 255, 0, 255).astype(np.uint8))


def _picture(c: dict) -> tuple[np.ndarray | None, str]:
    """The shot's whole picture at full size (RGB) and a key for its cut-out."""
    from .util import short_hash
    if c.get("kind") == "photo":
        from .popout import load_photo
        for p in (c.get("still"), c.get("src")):
            if p and Path(p).exists():
                try:
                    return load_photo(Path(p))
                except Exception:
                    continue
        return None, ""
    import subprocess

    from .camlog import chain as log_chain
    from .fx import hdr_chain
    from .util import ffmpeg_base
    vf = hdr_chain({"hdr": c.get("hdr"), "transfer": c.get("transfer")}) + log_chain(c) + [
        "scale='min(2600,iw)':-2", "format=rgb24"]
    p = subprocess.run(ffmpeg_base() + ["-ss", f"{float(c.get('in', 0)):.3f}", "-i", str(c["src"]), "-frames:v", "1",
                                        "-vf", ",".join(vf), "-f", "image2pipe", "-vcodec", "bmp", "-"],
                       capture_output=True, timeout=60)
    im = cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_COLOR) if p.stdout else None
    if im is None:
        return None, ""
    return cv2.cvtColor(im, cv2.COLOR_BGR2RGB), short_hash(f"{c['src']}|{float(c.get('in', 0)):.3f}|{im.shape}", 16)


def _paint_map(h: int, w: int, face, seed: int) -> np.ndarray:
    """In what order a figure is painted in (0 first .. 1 last): from the face outwards, in brush strokes."""
    rng = np.random.default_rng(seed)
    sh, sw = 90, max(20, int(90 * w / h))
    n = rng.random((sh, sw)).astype(np.float32)
    k = np.zeros((25, 25), np.float32)
    ang = math.radians(rng.uniform(15, 40) * rng.choice([-1, 1]))
    cv2.line(k, (int(12 - 12 * math.cos(ang)), int(12 - 12 * math.sin(ang))),
             (int(12 + 12 * math.cos(ang)), int(12 + 12 * math.sin(ang))), 1, 2)
    n = cv2.filter2D(n, -1, k / k.sum(), borderType=cv2.BORDER_REFLECT)
    n = (n - n.min()) / max(1e-6, float(np.ptp(n)))
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    d = np.hypot((xx / sw - face[0] / w) * w, (yy / sh - face[1] / h) * h)
    d /= max(1.0, float(d.max()))
    return cv2.resize(0.6 * d + 0.4 * n, (w, h), interpolation=cv2.INTER_CUBIC)


class Lineup:
    # where each new person comes in, left and right in turn (share of the frame's width from its middle)
    SIDES = (-0.13, 0.10, -0.25, 0.17, -0.30, 0.25, -0.31, 0.28)

    def __init__(self, sc: dict, clips: list[dict], size, color: dict, work: Path):
        self.sc, (self.w, self.h) = sc, size
        self.unit = min(self.w, self.h)
        self.col = _colors(sc)
        self.wide = self.w > self.h
        people = [p for p in sc.get("people") or [] if p.get("clip", 0) < len(clips)]
        self.people = []
        for n, p in enumerate(people):
            c = cutout(clips[p["clip"]])
            if c is None:
                continue
            last = n == len(people) - 1
            size_px = (0.150 if self.wide else 0.185) * self.unit * (1.06 if last else 1.0)     # the face's height
            k = size_px / c["face"][2]
            k = min(k, (0.62 if self.wide else 1.05) * self.w / c["rgb"].shape[1])
            cw, ch = max(2, int(c["rgb"].shape[1] * k)), max(2, int(c["rgb"].shape[0] * k))
            inter = cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC
            pic, a = cv2.resize(c["rgb"], (cw, ch), interpolation=inter), cv2.resize(c["a"], (cw, ch), interpolation=cv2.INTER_AREA)
            face = (c["face"][0] * k, c["face"][1] * k, c["face"][2] * k)
            x = 0.0 if last else self.SIDES[n % len(self.SIDES)] * (1.0 if self.wide else 0.9)
            self.people.append({**p, "pic": pic, "a": a, "face": face, "x": x, "map": _paint_map(ch, cw, face, 11 + n),
                                "top": self._top(a, face)})
        rng = np.random.default_rng(5)
        self.dust = [(rng.uniform(-1.6, 1.6), rng.uniform(-1.0, 1.0), rng.uniform(0.7, 4.0), rng.uniform(0.5, 1.0))
                     for _ in range(70)]
        self.back = self._back()
        self.ghost = self._ghost()

    @staticmethod
    def _top(a: np.ndarray, face) -> float:
        """How far the figure (hair, hat) reaches above the face's middle, in pixels."""
        x0, x1 = int(max(0, face[0] - face[2] * 0.6)), int(face[0] + face[2] * 0.6) + 1
        ys = np.flatnonzero((a[:, x0:x1] > 0.5).any(1))
        return float(face[1] - ys[0]) if len(ys) else face[2]

    def _back(self) -> np.ndarray:
        yy, xx = np.mgrid[0:self.h, 0:self.w].astype(np.float32)
        x, y = xx / self.w, yy / self.h
        a, b = rgb(self.col["back"]), rgb(self.col["back2"])
        k = np.clip(x * 1.25 - 0.45 - 0.35 * y, 0, 1)[..., None]
        im = a * (1 - k) + b * k
        r = np.hypot((x - 0.42) * 1.1, (y - 0.48) * 1.25)
        return im * np.clip(1.18 - 1.25 * r ** 1.6, 0.06, 1.2)[..., None]

    def _ghost(self) -> np.ndarray | None:
        text = str(self.sc.get("year") or "")
        if not text:
            return None
        from PIL import Image, ImageDraw

        from .typo import font
        f = font("anton", int(0.46 * self.unit * (1.0 if self.wide else 0.85)))
        im = Image.new("L", (self.w, self.h), 0)
        d = ImageDraw.Draw(im)
        b = d.textbbox((0, 0), text, font=f)
        d.text((self.w / 2 - (b[0] + b[2]) / 2, self.h * 0.30 - (b[1] + b[3]) / 2), text, font=f, fill=255)
        return np.asarray(im).astype(np.float32) / 255

    def _label(self, im: np.ndarray, p: dict, t: float, cx: float, top: float, leave: float) -> None:
        """The place and the month, typed out over the person's head."""
        from PIL import Image, ImageDraw

        from .typo import font
        lines = [(str(p.get("name") or "").upper(), 0.034), (str(p.get("when") or ""), 0.0245)]
        lines = [(s, k) for s, k in lines if s]
        n = int(max(0.0, t - p["t"] - 0.18) * 34)
        if not lines or n <= 0 or leave <= 0.01:
            return
        sizes = [int(k * self.unit) for _, k in lines]
        fonts = [font("spacemono-bold", s) for s in sizes]
        widths = [f.getlength(s) for (s, _), f in zip(lines, fonts)]
        W = int(max(widths)) + 24
        H = int(sum(1.42 * s for s in sizes)) + 16
        layer = Image.new("L", (W, H), 0)
        d = ImageDraw.Draw(layer)
        y = 4
        for (s, _), f, sz, lw in zip(lines, fonts, sizes, widths):
            d.text(((W - lw) / 2, y), s[:n], font=f, fill=255)
            n -= len(s)
            y += int(1.42 * sz)
            if n <= 0:
                break
        a = np.asarray(layer).astype(np.float32) / 255 * leave
        x0 = int(max(0.03 * self.w, min(self.w * 0.97 - W, cx - W / 2)))
        y0 = int(max(0.045 * self.h, top - H - 0.018 * self.unit))
        roi = im[y0:y0 + H, x0:x0 + W]
        a = a[:roi.shape[0], :roi.shape[1]]
        sh = cv2.GaussianBlur(a, (0, 0), 4)[..., None] * 0.75
        roi *= 1 - sh
        roi[:] = roi * (1 - a[..., None]) + 250 * a[..., None]

    def draw(self, t: float) -> np.ndarray:
        dur = float(self.sc["dur"])
        w, h = self.w, self.h
        ease = 0.9
        # how many people have stepped in, as a smooth count: the camera backs away one step for each
        came = sum(smooth(t, p["t"] - 0.15, p["t"] + ease) for p in self.people)
        push = smooth(t, dur - 0.55, dur + 0.35)              # at the end it goes in on the last one
        im = self.back.copy()
        cy = h * (0.40 if self.wide else 0.50)
        if self.ghost is not None:
            z = 1.12 - 0.022 * came + 0.25 * push
            m = cv2.getRotationMatrix2D((w / 2, h * 0.3), 0, z)
            g = cv2.warpAffine(self.ghost, m, (w, h)) * 0.34
            im = im * (1 - g[..., None]) + rgb(self.col["ghost"]) * g[..., None]
        self._dust(im, came, push, front=False)
        places = []
        for n, p in enumerate(self.people):
            if t < p["t"] - 0.02:
                break
            q = smooth(t, p["t"], p["t"] + 0.5)
            behind = max(0.0, came - (n + 1))
            s = 1.0 / (1.0 + 0.155 * behind)
            zoom = (1 + 0.62 * push) if n == len(self.people) - 1 else (1 + 0.30 * push)
            sx = w / 2 + p["x"] * w * s * (1 + 0.9 * push)
            sy = cy - (0.055 if self.wide else 0.09) * h * (1 - s) / 0.55 + push * 0.05 * h
            s *= zoom * (1 + 0.05 * (1 - q))
            places.append((sx, sy - p["top"] * s, s))
            self._person(im, p, q, sx, sy, s, behind)
        self._dust(im, came, push, front=True)
        # the figures stand in the dark
        ramp = np.clip((np.arange(h, dtype=np.float32) / h - (0.66 if self.wide else 0.70)) / (0.26 if self.wide else 0.20), 0, 1) ** 1.2
        dark = rgb(self.col["back"]) * 0.12
        im = im * (1 - ramp[:, None, None]) + dark * ramp[:, None, None]
        for n, ((sx, top, s), p) in enumerate(zip(places, self.people)):
            k = n + (2 if self.wide else 1)                    # two labels at once, one in an upright frame
            nxt = self.people[k]["t"] if k < len(self.people) else dur + 9
            self._label(im, p, t, sx, top, 1 - smooth(t, nxt - 0.12, nxt + 0.12) - smooth(t, dur - 0.3, dur))
        lk = 1 - smooth(t, -0.1, 0.5)                          # the flash of the cut leaks away to one side
        if lk > 0:
            x = np.linspace(0, 1, w, dtype=np.float32)[None, :, None]
            im += np.array([255, 205, 185], np.float32) * lk * np.clip(0.35 + x - (1 - lk), 0, 1)
        g = np.random.default_rng(int(max(0, t) * 1000)).normal(0, 1.7, (h // 2, w // 2)).astype(np.float32)
        im += cv2.resize(g, (w, h), interpolation=cv2.INTER_LINEAR)[..., None]     # (grain, or the dark bands)
        return np.clip(im, 0, 255).astype(np.uint8)

    def _person(self, im, p, q, sx, sy, s, behind) -> None:
        w, h = self.w, self.h
        fx, fy, _ = p["face"]
        ph, pw = p["a"].shape
        side = -1 if p["x"] < 0 else 1
        m = np.array([[s, 0, sx - fx * s + side * 0.05 * w * (1 - q) ** 2], [0, s, sy - fy * s]], np.float32)
        x0, y0 = max(0, int(m[0, 2]) - 2), max(0, int(m[1, 2]) - 2)
        x1, y1 = min(w, int(m[0, 2] + pw * s) + 3), min(h, int(m[1, 2] + ph * s) + 3)
        if x1 - x0 < 4 or y1 - y0 < 4:
            return
        m[0, 2] -= x0
        m[1, 2] -= y0
        a = p["a"]
        if q < 1:
            a = a * np.clip((q * 1.35 - p["map"]) / 0.10, 0, 1)
        pre = (p["pic"].astype(np.float32) * a[..., None], a)
        size = (x1 - x0, y1 - y0)
        inter = cv2.INTER_AREA if s < 0.6 else cv2.INTER_LINEAR
        col = cv2.warpAffine(pre[0], m, size, flags=inter)
        al = cv2.warpAffine(pre[1], m, size, flags=inter)
        soft = (1 - q) * 0.012 * w + min(2.2, 0.35 * behind)
        if soft > 0.4:
            k = (int(soft * 3) | 1, int(soft * (1.2 if q < 1 else 3)) | 1)
            col, al = cv2.GaussianBlur(col, k, 0), cv2.GaussianBlur(al, k, 0)
        far = min(0.62, 0.105 * behind)                        # older ones sink into the colour behind them
        tone = rgb(self.col["back"]) * 1.15
        a3 = al[..., None]
        col = col * (1 - far) * 0.97 + tone * a3 * far
        roi = im[y0:y1, x0:x1]
        shadow = cv2.GaussianBlur(al, (0, 0), 0.02 * self.unit)[..., None] * 0.35
        roi *= 1 - shadow * (1 - a3)
        roi[:] = roi * (1 - a3) + col

    def _dust(self, im, came, push, front: bool) -> None:
        w, h = self.w, self.h
        for x, y, z, b in self.dust:
            zz = z + 0.10 * came - 0.5 * push
            if (z < 1.1) != front or zz < 0.3 or (front and abs(x) < 0.75):   # (never on a face)
                continue
            px, py = w / 2 + x * w * 0.5 / zz * 1.6, h * 0.45 + y * h * 0.5 / zz * 1.7
            r = max(1.2, 0.0042 * self.unit / zz * 1.5)
            if not (4 < px < w - 4 and 4 < py < h - 4):
                continue
            R = int(r * 3) + 2
            xi, yi = int(px), int(py)
            ya, yb, xa, xb = max(0, yi - R), min(h, yi + R + 1), max(0, xi - R), min(w, xi + R + 1)
            yy, xx = np.mgrid[ya:yb, xa:xb]
            d2 = ((xx - px) ** 2 + (yy - py) ** 2) / (r * r)
            g = (np.clip(1.6 - d2, 0, 1) + 0.25 * np.exp(-d2 / 4)) * b * min(1.0, 1.3 / zz + 0.15)
            im[ya:yb, xa:xb] += g[..., None] * np.array([255, 235, 240], np.float32) * 0.85


# ================================================================ act 3: the letters
def _hermite(keys: list[tuple], t: float):
    """A smooth path through (time, vector) keys: no stops between them, at rest at both ends."""
    ts = [k[0] for k in keys]
    if t <= ts[0]:
        return np.asarray(keys[0][1], np.float64)
    if t >= ts[-1]:
        return np.asarray(keys[-1][1], np.float64)
    i = max(k for k in range(len(ts) - 1) if ts[k] <= t)
    p = [np.asarray(k[1], np.float64) for k in keys]

    def tan(j):
        if j in (0, len(ts) - 1):
            return np.zeros_like(p[0])
        a, b = (p[j] - p[j - 1]) / (ts[j] - ts[j - 1]), (p[j + 1] - p[j]) / (ts[j + 1] - ts[j])
        with np.errstate(divide="ignore", invalid="ignore"):
            m = np.where(a * b > 0, 2 * a * b / (a + b), 0.0)      # (monotone: it never swings past a key)
        return np.nan_to_num(m)
    d = ts[i + 1] - ts[i]
    u = (t - ts[i]) / d
    return ((2 * u ** 3 - 3 * u ** 2 + 1) * p[i] + (u ** 3 - 2 * u ** 2 + u) * d * tan(i)
            + (-2 * u ** 3 + 3 * u ** 2) * p[i + 1] + (u ** 3 - u ** 2) * d * tan(i + 1))


def start_letter(year: str) -> int:
    """The digit the camera starts in: the first 0 (one wide, smooth well), else the roomiest."""
    for ch in "0869":
        if ch in year:
            return year.index(ch)
    return min(1, len(year) - 1)


class _Held:
    """One picture standing in for a clip."""

    def __init__(self, pic: np.ndarray):
        self.pic = pic

    def frame(self, k: int) -> np.ndarray:
        return self.pic

    def close(self) -> None:
        pass


def _thumb(c: dict, size) -> np.ndarray:
    w, h = size
    im = cv2.imread(str(c.get("thumb") or ""))
    if im is None:
        return np.full((h, w, 3), 60, np.uint8)
    im = cv2.cvtColor(im, cv2.COLOR_BGR2RGB)
    k = max(w / im.shape[1], h / im.shape[0])
    im = cv2.resize(im, (max(w, int(im.shape[1] * k + 0.5)), max(h, int(im.shape[0] * k + 0.5))), interpolation=cv2.INTER_AREA)
    x = int(max(0, min(im.shape[1] - w, float(c.get("subject_x", 0.5)) * im.shape[1] - w / 2)))
    y = (im.shape[0] - h) // 2
    im = np.ascontiguousarray(im[y:y + h, x:x + w])
    if c.get("lut") and Path(str(c["lut"])).exists():
        from .grade import apply_cube
        im = apply_cube(im, Path(c["lut"]))
    return im


class Letters:
    def __init__(self, sc: dict, clips: list[dict], size, color: dict, work: Path, lead: float = 0.0,
                 quick: bool = False):
        """quick: the walls show the clips' thumbnails (a preview that decodes no footage)."""
        from concurrent.futures import ThreadPoolExecutor

        from . import letters3d as L3
        from .render import OUT_FPS, _SegReader, clip_file
        self.sc, (self.w, self.h), self.fps = sc, size, OUT_FPS
        self.col = _colors(sc)
        self.block = L3.block(str(sc["year"]))
        self.word = L3.word(str(sc["word"]).upper()) if sc.get("word") else None
        plain = {**color, "vignette": False, "grade": {**(color.get("grade") or {}), "vignette": False, "grain": 0}}
        jobs = []
        for it in sc.get("walls") or []:
            if it["clip"] >= len(clips):
                continue
            jobs.append((it, clips[it["clip"]]))

        def one(job):
            it, c = job
            t0, t1 = float(it["t0"]) - (lead + 0.1 if it["t0"] <= 0 else 0), float(it["t1"])
            if quick:
                return {**it, "t0": t0, "t1": t1, "rd": _Held(_thumb(c, tuple(it["size"])))}
            try:
                f, n = clip_file({**c, "dur": t1 - t0}, t1 - t0, tuple(it["size"]), work, plain, zoom=1.08)
            except Exception as e:
                log(f"a clip of the year's walls left out ({str(e)[:80]})")
                return None
            return {**it, "t0": t0, "t1": t1, "rd": _SegReader(f, n, tuple(it["size"]))}
        with ThreadPoolExecutor(3) as ex:
            self.items = [x for x in ex.map(one, jobs) if x]
        self.backdrop = None if quick else self._backdrop(clips, plain)
        self._path()

    def _backdrop(self, clips, color):
        from .render import _source_frame
        i = self.sc.get("backdrop")
        if i is None or i >= len(clips):
            return None
        im = _source_frame({**clips[i], "dur": 1.0}, 0.0, color, (self.w // 2, self.h // 2))
        if im is None:
            return None
        g = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_RGB2GRAY), (0, 0), self.w / 380).astype(np.float32) / 255
        return g[..., None] * (rgb(self.col["accent"]) * 0.30 + 6)

    def _path(self) -> None:
        """Where the camera is, looks and leans over the act. The last view is worked out from the title's size, so
        it fits upright frames too (there the second word stands under the year)."""
        m = self.sc["marks"]
        b, D = self.block, 0.42
        lt = b.letters[start_letter(str(self.sc["year"]))]
        cx = (lt["x0"] + lt["x1"]) / 2
        wide = self.w > self.h
        x0, y0, x1, y1 = b.box
        self.place = None
        X0, Y0, X1, Y1 = x0, y0, x1, y1
        if self.word is not None:
            ww = self.word.box[2] - 0.01
            if wide:
                self.place = {"x": x1 + 0.10, "y": 0.0, "scale": 1.0}
                X1 = self.place["x"] + ww
            else:
                k = (x1 - x0) / ww
                self.place = {"x": x0, "y": y1 + 0.10 + 0.13 * k, "scale": k}
                Y1 = self.place["y"] + 1.13 * k
        mx, my = (X0 + X1) / 2, (Y0 + Y1) / 2
        if self.sc.get("handle"):
            my += 0.06
        short = min(self.w, self.h)
        need = max((X1 - X0) / (0.70 if wide else 0.80) / (self.w / short), (Y1 - Y0) / 0.62 / (self.h / short))
        fov = 36.0
        dist = need / 2 / math.tan(math.radians(fov) / 2)
        out, glow, word, lock, dur = (float(m[k]) for k in ("out", "glow", "word", "lock", "end"))
        ex = 1.0 if wide else 1.55                             # upright frames see less to the sides: stand further back
        bx = (x0 + x1) / 2
        # (time, eye, target, up, fov, roll)
        # (an upright frame starts nearer the wall, so the wall still fills it)
        K = [(0.0, (cx, 0.30 if wide else 0.17, 0.25 if wide else 0.215), (cx, 0.0, 0.225 if wide else 0.215), (0, 0, -1), 58, 0.0),
             (0.55 * out, (cx, 0.58 if wide else 0.44, 0.215), (cx, 0.05, 0.215), (0, 0, -1), 62, 0.0),
             (out, (cx, 0.90, 0.06), (cx, 0.30, 0.20), (0, -0.05, -1), 66, 0.0),
             (out + 0.10 * (glow - out), (cx + 0.02, 1.12, -0.34 * ex), (cx + 0.10, 0.42, 0.12), (0, -0.12, -1), 60, 0.07),
             (out + 0.38 * (glow - out), (cx + 0.05, 1.62, -1.10 * ex), (cx + 0.34, 0.50, 0.08), (0, -0.30, -1), 50, 0.17),
             (glow, (bx + 0.05, 1.75, -2.35 * ex), (bx + 0.02, 0.52, 0.06), (0, -0.7, -0.75), 44, 0.11),
             (word, (bx + 0.12 * (mx - bx), 1.30, -0.62 * dist), (bx + 0.35 * (mx - bx), 0.50, 0.0), (0, -1, -0.3), 40, 0.05),
             (lock, (mx - 0.10, my + 0.12, -dist * 0.965), (mx, my, 0.0), (0, -1, 0), fov, 0.0),
             (dur, (mx, my, -dist * 1.03), (mx, my, 0.0), (0, -1, 0), fov, 0.0)]
        self.keys = [(k[0], np.concatenate([k[1], k[2], k[3], [k[4], k[5]]])) for k in K]
        self.final = (mx, my, dist, fov, Y1)

    def camera(self, t: float):
        from .letters3d import Camera
        v = _hermite(self.keys, t)
        return Camera(v[0:3], v[3:6], roll=float(v[10]), fov=float(v[9]), up=v[6:9])

    def pictures(self, t: float) -> tuple[dict, dict]:
        """The frame each wall and floor shows now (the clips are read forwards, one frame at a time)."""
        pics, floors = {}, {}
        for it in self.items:
            if not it["t0"] <= t < it["t1"]:
                continue
            fr = it["rd"].frame(int(round((t - it["t0"]) * self.fps)))
            if it.get("floor") is not None:
                floors[int(it["floor"])] = (fr, smooth(t, float(it.get("show", it["t0"])), float(it.get("show", it["t0"])) + 0.9))
            else:
                pics[int(it["panel"])] = fr
        for it in self.items:                                  # (one whose clip is over is let go)
            if t >= it["t1"]:
                it["rd"].close()
        return pics, floors

    def draw(self, t: float, got: tuple[dict, dict]) -> np.ndarray:
        from . import letters3d as L3
        m = self.sc["marks"]
        out, glow, word, lock = (float(m[k]) for k in ("out", "glow", "word", "lock"))
        accent, gold = rgb(self.col["accent"]) / 255, rgb(self.col["gold"]) / 255
        dark, silver = np.array([0.155, 0.155, 0.175]), np.array([0.72, 0.725, 0.73])
        g = smooth(t, glow - 0.3, glow + 1.1)
        s = smooth(t, lock - 0.55, lock + 0.15)
        metal = dark * (1 - g) + accent * 0.62 * g
        metal = metal * (1 - s) + silver * s
        n = len(self.block.letters)
        z = start_letter(str(self.sc["year"]))
        tint = smooth(t, glow - 0.1, glow + 0.8)
        look = {"metal": metal, "rim": 0.45 + 0.25 * g - 0.3 * s, "brushed": 0.35 + 0.35 * max(g, s),
                "bloom": 0.55 * g * (1 - 0.6 * s) + 0.10, "lit": 1 - smooth(t, lock - 0.7, lock + 0.25),
                "tints": {z: (gold, 0.9 * tint), n - 1: (accent * 1.1, 0.92 * tint)},
                "shine": 0.35 * g + 0.65 * s, "sweep": -0.4 + 1.8 * smooth(t, lock - 0.15, lock + 0.9)}
        place = None
        if self.word is not None and t > word - 0.05:
            q = max(0.0, min(1.0, (t - word) / max(0.3, 0.8 * (lock - word))))
            e = 1 - (1 - q) ** 3
            c = 1.0 if self.w > self.h else self.place["scale"]
            turn = L3._rot(-math.radians(88) * (1 - e))        # it swings up from edge-on
            mid = np.array([0.0, 0.5, 0.0]) * c
            move = np.array([self.place["x"] + 0.5 * (1 - e), self.place["y"], 0.0]) + mid - turn @ mid
            place = {"move": move, "turn": turn, "scale": self.place["scale"]}
            hot = smooth(t, word + 0.2, word + 0.7) * (1 - s)
            look["metal2"] = np.array([0.24, 0.27, 0.27]) * (1 - hot) * (1 - s) + accent * 0.8 * hot + silver * s
        back = np.zeros((self.h // 2, self.w // 2, 3), np.float32)
        if g > 0:
            yy, xx = np.mgrid[0:self.h // 2, 0:self.w // 2].astype(np.float32)
            r = np.hypot((xx / (self.w // 2) - 0.45), (yy / (self.h // 2) - 0.45) * self.h / self.w)
            back += (rgb(self.col["accent"]) * 0.26) * (np.exp(-(r / 0.33) ** 2) * g * (1 - 0.75 * s))[..., None]
        if self.backdrop is not None:
            k = smooth(t, glow + 0.4, lock)
            if k > 0:
                back += self.backdrop[:back.shape[0], :back.shape[1]] * k
        im = L3.render(self.camera(t), (self.w, self.h), self.block, got[0], got[1], look,
                       self.word if place else None, place, back).astype(np.float32)
        if self.sc.get("handle") and t > lock - 0.1:
            self._handle(im, smooth(t, lock, lock + 0.4))
        rng = np.random.default_rng(int(max(0, t) * 1000) + 7)
        im += cv2.resize(rng.normal(0, 1.5, (self.h // 2, self.w // 2)).astype(np.float32), (self.w, self.h))[..., None]
        end = float(m["end"])
        if self.sc.get("fade", True):
            im *= 1 - smooth(t, end - 0.35, end)
        return np.clip(im, 0, 255).astype(np.uint8)

    def _handle(self, im: np.ndarray, k: float) -> None:
        from PIL import Image, ImageDraw

        from .typo import font
        text = "@" + str(self.sc["handle"]).lstrip("@")
        f = font("montserrat-bold", int(0.027 * min(self.w, self.h)))
        lay = Image.new("L", (int(f.getlength(text)) + 8, int(f.size * 1.5)), 0)
        ImageDraw.Draw(lay).text((4, 0), text, font=f, fill=255)
        a = np.asarray(lay).astype(np.float32)[..., None] / 255 * k * 0.9
        mx, my, dist, fov, y1 = self.final
        px = 0.5 * min(self.w, self.h) / math.tan(math.radians(fov) / 2) / dist
        y = int(min(self.h * 0.93, self.h / 2 + (y1 - my) * px + 0.05 * self.h))
        x = (self.w - a.shape[1]) // 2
        roi = im[y:y + a.shape[0], x:x + a.shape[1]]
        roi[:] = roi * (1 - a[:roi.shape[0]]) + 245 * a[:roi.shape[0]]

    def close(self) -> None:
        for it in self.items:
            it["rd"].close()


# ================================================================ drawing a slot
def frames(e: dict, times: list[float], size, color: dict, work: Path, lead: float = 0.0, workers: int = 4,
           quick: bool = False):
    """The scene of segment e at each of the times (seconds into the slot, rising), as RGB frames in order. A slot
    whose length was changed plays its scene faster or slower."""
    from collections import deque
    from concurrent.futures import ThreadPoolExecutor
    sc = e["scene"]
    pace = float(sc["dur"]) / max(0.1, float(e.get("dur") or sc["dur"]))
    clips = e.get("clips") or []
    if sc["kind"] == "letters":
        act = Letters(sc, clips, size, color, work, lead, quick)
        work_of = lambda t: (act.draw, (t, act.pictures(t)))          # noqa: E731  (clips are read in order here)
    else:
        if sc["kind"] == "tunnel":
            from .tunnel import Tunnel
            act = Tunnel(sc, clips, size, color, work, quick)
        else:
            act = {"flip": Flip, "lineup": Lineup}[sc["kind"]](sc, clips, size, color, work)
        work_of = lambda t: (act.draw, (t,))                          # noqa: E731
    try:
        with ThreadPoolExecutor(workers) as ex:
            q: deque = deque()
            for t in times:
                fn, args = work_of(t * pace)
                q.append(ex.submit(fn, *args))
                if len(q) >= workers + 2:
                    yield q.popleft().result()
            while q:
                yield q.popleft().result()
    finally:
        if hasattr(act, "close"):
            act.close()


def preview(plan: dict, seg: dict, times: list[float], size: tuple[int, int]) -> list[np.ndarray]:
    """The scene at a few moments (seconds into the slot, rising), quickly: for the storyboard and the editor."""
    color = {**(plan.get("color") or {}), "grade": plan.get("grade")}
    return list(frames(seg, times, size, color, Path(plan.get("work") or "."), quick=True))


def edit(seg: dict, ed: dict, shots: dict | None = None, style: dict | None = None) -> str:
    """One change to a scene's words or people (planedit `scene`). Returns what was done; ValueError when it can't be."""
    sc = seg.get("scene") or {}
    if sc.get("kind") == "tunnel":
        from . import tunnel
        return tunnel.edit(seg, ed, shots, style)
    done = []
    if any(k in ed for k in ("name", "when", "remove", "person")):
        who = sc.get("people") or []
        n = int(ed.get("person") or 0)
        if not 1 <= n <= len(who):
            raise ValueError(f"person must be 1 to {len(who)} (in the order they step in)" if who
                             else "only the line-up has people")
        if ed.get("remove"):
            if len(who) <= 2:
                raise ValueError("a line-up needs two people or more")
            times = [p["t"] for p in who]
            gone = who.pop(n - 1)
            for p, t in zip(who, times):                       # those after them step in earlier
                p["t"] = t
            done.append(f"took {gone.get('name') or 'person ' + str(n)} out of the line-up")
        else:
            for k in ("name", "when"):
                if k in ed:
                    who[n - 1][k] = str(ed[k] or "").strip()[:28]
            done.append(f"person {n}: " + ", ".join(x for x in (who[n - 1].get("name"), who[n - 1].get("when")) if x))
    if "year" in ed:
        y = str(ed["year"]).strip()
        if sc.get("kind") == "letters":
            if len(y) != len(str(sc["year"])) or not y.isdigit():
                raise ValueError("year must be digits, as many as now")
            from . import letters3d as L3
            a, b = L3.block(str(sc["year"])), L3.block(y)
            old = [w for w in sc["walls"] if "panel" in w]
            rest = [w for w in sc["walls"] if "panel" not in w]
            sc["walls"] = rest + [{**w, "panel": i} for i in range(len(b.panels)) for w in old
                                  if w["panel"] == i % len(a.panels)]
        elif sc.get("kind") != "lineup":
            raise ValueError("the flip shows no year")
        sc["year"] = y
        done.append(f"year {y}")
    for k in ("word", "handle"):
        if k in ed:
            if sc.get("kind") != "letters":
                raise ValueError(f"{k}: only the 3D year has one")
            sc[k] = str(ed[k] or "").strip().lstrip("@" if k == "handle" else "")[:16 if k == "word" else 40]
            done.append(f"{k} {sc[k] or 'off'}")
    if ed.get("colors"):
        bad = set(ed["colors"]) - set(COLORS)
        if bad:
            raise ValueError(f"unknown colour {', '.join(sorted(bad))} ({', '.join(COLORS)})")
        for v in ed["colors"].values():
            for c in v if isinstance(v, list) else [v]:
                if not (isinstance(c, str) and len(c) == 7 and c[0] == "#" and all(x in "0123456789abcdefABCDEF" for x in c[1:])):
                    raise ValueError("colours are written #rrggbb")
        if "wash" in ed["colors"] and (not isinstance(ed["colors"]["wash"], list) or len(ed["colors"]["wash"]) < 2):
            raise ValueError("wash is a list of two or more colours")
        sc["colors"] = {**(sc.get("colors") or {}), **ed["colors"]}
        done.append("colours " + ", ".join(ed["colors"]))
    if not done:
        raise ValueError("nothing to change: person with name/when/remove, year, word, handle or colors")
    return "; ".join(done)


# ================================================================ planning
def slots(grid: dict, style: dict) -> list[dict]:
    """The three acts on the music: each starts on a beat, the letters on a drop or a climax when there is one near."""
    total = float(grid["duration"])
    beats = [b for b in grid["beats"] if 0 < b < total]

    def near(t, lo, hi):
        ok = [b for b in beats if lo <= b <= hi]
        return min(ok, key=lambda b: abs(b - t)) if ok else t
    a = near(0.125 * total, 2.2, 0.2 * total)
    hits = [d for d in list(grid.get("drops") or []) + [p["t"] for p in grid.get("peaks") or []]
            if 0.30 * total <= d <= 0.46 * total]
    b = near(hits[0], a + 3, 0.5 * total) if hits else near(0.41 * total, a + 3, 0.5 * total)
    cut = [0.0] + [round(round(x * 30) / 30, 4) for x in (a, b)] + [total]
    return [{"out_start": x, "dur": round(y - x, 4), "level": lv, "act": k}
            for x, y, lv, k in zip(cut, cut[1:], ("intense", "medium", "intense"), KINDS)]


def year_of(shots: list[dict]) -> str | None:
    ys = [str(s.get("created") or "")[:4] for s in shots]
    ys = [y for y in ys if y.isdigit() and y[:2] in ("19", "20")]
    return max(set(ys), key=ys.count) if ys else None


def _snap(t: float, beats: list[float]) -> float:
    return min(beats, key=lambda b: abs(b - t)) if beats and min(abs(b - t) for b in beats) < 0.45 else t


def marks(dur: float, beats: list[float]) -> dict:
    """When things happen in the letters act (seconds into it), on the beat: the camera leaves the digit, the block
    starts to glow, the second word swings in, everything locks to metal."""
    got = {k: round(_snap(v * dur, beats), 3) for k, v in
           (("out", 0.25), ("glow", 0.54), ("word", 0.66), ("lock", 0.81))}
    return {**got, "end": round(dur, 3)}


def _entry(shot: dict, dur: float, style: dict, size) -> dict:
    from .planner import _shot_fields
    e, _ = _shot_fields(shot, dur, "medium", style, 0, size=size)
    e.update({"t0": 0.0, "t1": round(dur, 3)})
    return e


def _pool(shots: list[dict], style: dict) -> list[dict]:
    """The footage's good shots, one per moment, best first; what earlier reels showed steps back."""
    from .diversity import baked_text, scene_groups
    from .history import mark_down
    from .planner import _quality, _stable_rand, misfit, taste_scores
    thr = float(style["shots"].get("min_score", 6)) - 1
    ok = [s for s in shots if (s.get("ai") or {}).get("usable", True) and _quality(s) >= thr and not baked_text(s)]
    ok = ok or [s for s in shots if (s.get("ai") or {}).get("usable", True)]
    taste = taste_scores(ok, style) if ok else {}
    v = int(style["shots"].get("variant", 0) or 0)
    val = {s["id"]: _quality(s) + taste.get(s["id"], -misfit(s)) - 2.0 * mark_down(style, s)
           + (1.4 * _stable_rand("title", v, s["id"]) if v else 0.0) for s in ok}
    ok.sort(key=lambda s: -val[s["id"]])
    group = scene_groups(ok) if ok else {}
    seen, src, out = set(), Counter(), []
    for s in ok:
        g = group.get(s["id"], s["id"])
        dup = (s.get("ai") or {}).get("duplicate_of")
        if g in seen or dup in seen or src[s["src"]] >= 2:
            continue
        seen |= {g, s["id"]}
        src[s["src"]] += 1
        out.append(s)
    return out


def _the_person(faces: dict[str, list[dict]]):
    """How much each face is the one the year is about: the person named "me" (or the only one named), else the face
    that turns up in the most files."""
    from . import people
    named = [p["name"] for p in people.list_people()]
    who = "me" if people.known("me") else named[0] if len(named) == 1 else None
    if who:
        names, G = people._gallery()
        mine = G[[k for k, n in enumerate(names) if n == people.canonical(who)]] if G is not None else None
        if mine is not None and len(mine):
            return lambda f: float((mine @ np.array(f["emb"], np.float32)).max()) - people.MATCH
    groups: list[dict] = []
    for path, fs in faces.items():
        for f in fs:
            e = np.array(f["emb"], np.float32)
            best = max(groups, key=lambda g: float(g["c"] @ e), default=None)
            if best is not None and float(best["c"] @ e) > people.CLUSTER:
                c = best["c"] * best["n"] + e
                best["c"], best["n"] = c / (np.linalg.norm(c) + 1e-9), best["n"] + 1
                best["files"].add(path)
            else:
                groups.append({"c": e, "n": 1, "files": {path}})
    if not groups:
        return None
    top = max(groups, key=lambda g: len(g["files"]))
    return lambda f: float(top["c"] @ np.array(f["emb"], np.float32)) - people.CLUSTER


def _count(s: dict) -> int | None:
    """How many people the AI saw in a shot; None when it never looked (faces are looked for here then)."""
    p = (s.get("ai") or {}).get("people")
    return int(p.get("count") or 0) if isinstance(p, dict) else None


def _names(shots: list[dict], no_place: bool) -> dict[str, list[str]]:
    """{shot id: what its place may be called, best first}: the landmark when the AI's own words agree, the region."""
    if no_place:
        return {}
    from .chapters import name_of
    from .pipeline import _seg_facts
    from .placegroups import sure
    by = {s["id"]: s for s in shots}
    facts = _seg_facts({"segments": [{"shot_id": s["id"]} for s in shots]}, by, shots)
    out = {}
    for s, f in zip(shots, facts):
        got = [name_of(f, "landmark"), name_of(f, "region")]
        if got[0] and not sure(s, got[0]):
            got[0] = ""
        out[s["id"]] = [g for g in got if g and len(g) <= 24]
    return out


def cast_people(pool: list[dict], n: int, style: dict, names: dict[str, list[str]]) -> list[dict]:
    """The line-up: pictures of one person with their face to the camera, one per place, in filming order. Each is cut
    out here once, so a bad cut-out never reaches the reel."""
    from . import people
    from .popout import have_cutout
    if not have_cutout():
        log("line-up: cutting people out needs rembg (re-run ./install.sh), so that act is left out")
        return []
    cand = [s for s in pool if _count(s) in (1, 2, None)]
    cand.sort(key=lambda s: (_count(s) != 1, -_face_guess(s)))
    cand = cand[:160]
    recs = [{"path": s["src"], "kind": s["kind"], "sig": s.get("sig"), "still": s.get("still"),
             "duration": s.get("clip_dur") or s.get("t1") or s.get("dur")} for s in cand]
    if not recs:
        return []
    try:
        faces = people.index(list({r["path"]: r for r in recs}.values()))
    except Exception as e:
        log(f"line-up: faces can't be looked for ({str(e)[:80]})")
        return []
    like = _the_person(faces)
    if like is None:
        return []
    rows = []
    for s in cand:
        fs = faces.get(s["src"]) or []
        if s["kind"] == "video":
            fs = [f for f in fs if s["t0"] - 0.05 <= float(f.get("t", -1)) <= s["t1"] + 0.05]
        fs = [f for f in fs if like(f) >= 0]
        if not fs:
            continue
        f = max(fs, key=lambda f: f["px"])
        px = f["box"][3] * float(s.get("h") or 1080)
        if px < 95 or f["box"][1] < 0.02 or f["box"][3] > 0.42:
            continue
        v = (float((s.get("ai") or {}).get("score", 5)) + 1.6 * min(1.0, px / 260) + 2.0 * min(0.25, like(f))
             + (0.8 if _count(s) == 1 else 0) + (0.6 if s["kind"] == "photo" else 0))
        rows.append((v, s, f))
    rows.sort(key=lambda r: -r[0])
    got, used, days, tried = [], set(), Counter(), 0
    for strict in (True, False):                               # first a new name each time, then a new day will do
        for v, s, f in rows:
            if len(got) >= n or tried >= 5 * n:
                break
            if any(g["shot"]["id"] == s["id"] for g in got):
                continue
            name = next((x for x in names.get(s["id"], []) if x not in used), "")
            day = str(s.get("created") or "")[:10]
            if (strict and (not name or days[day])) or (not strict and days[day] >= 2):   # (a day is an outfit)
                continue
            c = _entry(s, 1.0, style, (1080, 1080))
            if s["kind"] == "video":
                c["in"] = float(f["t"])
            c["face"] = f["box"]
            tried += 1
            if cutout(c) is None:
                continue
            got.append({"shot": s, "clip": c, "name": name, "when": _month(s)})
            days[day] += 1
            if name:
                used.add(name)
    got.sort(key=lambda g: str(g["shot"].get("created") or ""))
    if len({g["when"] for g in got}) < 3:                      # all in a month or two: the day says more
        for g in got:
            g["when"] = _month(g["shot"], day=True)
    return got


def _face_guess(s: dict) -> float:
    a = s.get("ai") or {}
    return float(a.get("score", 5)) + {"close": 1.5, "medium": 1.2}.get(a.get("shot_size"), 0) \
        + (0.6 if "camera" in str(a.get("face") or "") else 0)


def _month(s: dict, day: bool = False) -> str:
    try:
        d = datetime.fromisoformat(str(s["created"])[:19])
        return f"{d:%B} {d.day}, {d.year}" if day else f"{d:%B %Y}"
    except (KeyError, ValueError):
        return ""


def _spread(pool: list[dict], n: int, skip: set) -> list[dict]:
    """n shots from all over the trip: the best of each part of it, in filming order."""
    left = [s for s in pool if s["id"] not in skip]
    left = left[:max(n * 4, 40)]
    left.sort(key=lambda s: str(s.get("created") or ""))
    if len(left) <= n:
        return left
    rank = {s["id"]: k for k, s in enumerate(pool)}
    cut = [round(k * len(left) / n) for k in range(n + 1)]
    return [min(left[a:b], key=lambda s: rank[s["id"]]) for a, b in zip(cut, cut[1:]) if b > a]


def unbroken(style: dict) -> bool:
    """Is the whole reel one scene (the tunnel) instead of the three acts?"""
    cfg = style.get("title_sequence")
    return isinstance(cfg, dict) and cfg.get("scene") == "tunnel"


def build(shots: list[dict], grid: dict, style: dict, canvas, no_place: bool = False) -> list[dict]:
    """The plan's segments: one per act. Without enough pictures of one person the line-up is left out and the flip
    and the letters share its time."""
    cfg = style.get("title_sequence") if isinstance(style.get("title_sequence"), dict) else {}
    if unbroken(style):
        from . import tunnel
        return tunnel.build(shots, grid, style)
    acts = slots(grid, style)
    beat = float(grid["beat_len"])
    beats = [float(b) for b in grid["beats"]]
    pool = _pool(shots, style)
    if len(pool) < 8:
        from .util import ReelError
        raise ReelError(f"a title sequence needs at least 8 different good shots, and there are {len(pool)}: "
                        "add footage, or use another style")
    year = str(cfg.get("year") or year_of(pool) or datetime.now().year)
    colors = cfg.get("colors") or {}
    every = max(1, round(ENTER / beat)) * beat
    room = acts[1]["dur"] - 0.35 - LAST
    n = max(MIN_PEOPLE, min(MAX_PEOPLE, int(cfg.get("people", 9)), int(room / every) + 1))
    names = _names([s for s in pool if _count(s) != 0][:400], no_place)
    who = cast_people(pool, n, style, names)
    used = {g["shot"]["id"] for g in who}
    if len(who) < MIN_PEOPLE:
        log(f"line-up left out: {len(who)} clear cut-outs of one person in different places (it needs {MIN_PEOPLE})")
        a, b, c = acts
        mid = min(beats, key=lambda x: abs(x - 1.5 * a["dur"]))
        acts = [{**a, "dur": round(mid, 4)}, {**c, "out_start": round(mid, 4),
                                              "dur": round(c["out_start"] + c["dur"] - mid, 4)}]
        who, used = [], set()
    out = []
    for act in acts:
        t0, dur = float(act["out_start"]), float(act["dur"])
        rel = [round(b - t0, 4) for b in beats if t0 - 0.01 <= b <= t0 + dur + 0.01]
        if act["act"] == "flip":
            div = max(1, round(beat / FLIP_STEP))
            step = beat / div
            k = len(flip_times(dur, step))
            pics = _spread([s for s in pool if _count(s)] or pool, k, used)
            if len(pics) < k:
                pics += _spread(pool, k - len(pics), used | {s["id"] for s in pics})
            used |= {s["id"] for s in pics}
            clips = [_entry(s, step, style, tuple(canvas)) for s in pics]
            sc = {"kind": "flip", "dur": dur, "step": round(step, 4)}
        elif act["act"] == "lineup":
            m = len(who)
            gap = min(every, (dur - 0.35 - LAST) / max(1, m - 1))
            clips = [g["clip"] for g in who]
            sc = {"kind": "lineup", "dur": dur, "year": year, "people": [
                {"clip": i, "t": round(max(0.3, _snap(0.35 + i * gap, rel) if i else 0.35), 3), "name": g["name"], "when": g["when"]}
                for i, g in enumerate(who)]}
        else:
            clips, sc = _letters(pool, used, year, dur, rel, style, cfg, tuple(canvas))
        if colors:
            sc["colors"] = colors
        first = clips[0]
        out.append({"panel": "scene", "kind": "panel", "layout": "panel", "scene": sc, "clips": clips,
                    "out_start": t0, "dur": dur, "level": act["level"], "shot_id": first["shot_id"],
                    "src": first["src"], "thumb": first.get("thumb"), "people": bool(first.get("people")),
                    "note": {"flip": f"{len(clips)} photos flick past", "lineup": f"{len(clips)} people line up",
                             "letters": f"{year} in 3D, {len(clips)} clips"}[act["act"]],
                    "subject_out": {"y0": 0.35, "y1": 0.65}, "static": False, "score": max(c["score"] for c in clips),
                    "trans_out": None, "trans_dur": 0.0, "trans_params": {}, "idx": len(out), "drop": False})
    for a, b in zip(out, out[1:]):                             # white into the line-up, a curtain of light to the letters
        a["trans_out"], a["trans_dur"] = ("flash", 0.2667) if b["scene"]["kind"] == "lineup" else ("curtain", 1.0667)
    log(f"title sequence {year}: " + " | ".join(f"{s['note']} {s['dur']:.1f}s" for s in out))
    if who:
        log("line-up: " + " | ".join(f"{g['name'] or '?'} ({g['when']})" for g in who))
    return out


def _letters(pool, used, year, dur, beats, style, cfg, canvas=(1920, 1080)) -> tuple[list[dict], dict]:
    """The letters act: which clip plays on which wall, and when a wall changes to another one."""
    from . import letters3d as L3
    from .planner import _stable_rand
    b = L3.block(year)
    mk = marks(dur, beats)
    z = start_letter(year)
    n = len(b.panels)
    first_wall = next(i for i, p in enumerate(b.panels) if p["letter"] == z)
    want = 2 * n + len(b.letters)
    left = [s for s in pool if s["id"] not in used] or list(pool)
    vids = [s for s in left if s["kind"] == "video"]
    seq = vids[:int(want * 0.8)] + [s for s in left if s["kind"] == "photo"]
    seq = seq[:want]
    seq += [s for s in pool if s["id"] in used][:max(0, want - len(seq))]

    def hero(s):   # the wall the act opens on: a person in a wide view, long enough for the way out
        long = s["kind"] == "video" and s["t1"] - s["t0"] >= mk["out"] * 0.8
        b = (s.get("ai") or {}).get("subject_box") or [0, 0, 1, 1]
        whole = b[3] - b[1] < 0.65 and b[3] < 0.97 and 0.25 < (b[0] + b[2]) / 2 < 0.75
        return (long, whole and _count(s) in (1, 2), whole, -seq.index(s))
    lead = max(seq, key=hero)
    seq.remove(lead)
    seq = [lead] + seq
    clips, walls, k = [], [], 0

    def add(s, t0, t1, size, **where):
        w, h = (max(64, int(round(v / 2)) * 2) for v in size)
        clips.append(_entry(s, t1 - t0, style, (w, h)))
        walls.append({"clip": len(clips) - 1, "t0": round(t0, 3), "t1": round(t1, 3), "size": [w, h], **where})

    def nxt():
        nonlocal k
        k += 1
        return seq[k % len(seq)]
    end = mk["lock"] + 0.3
    late = [x for x in beats if mk["out"] + 0.8 <= x <= mk["word"]] or [0.5 * (mk["out"] + mk["word"])]
    order = [first_wall] + [i for i in range(n) if i != first_wall and b.panels[i]["letter"] == z] + [
        i for i in range(n) if b.panels[i]["letter"] != z]
    for i in order:
        p = b.panels[i]
        inside = p["letter"] == z
        swap = late[int(_stable_rand("wall", year, i) * len(late)) % len(late)]
        a = 0.0 if inside else max(0.0, mk["out"] - 0.5)
        hpx = (900 if canvas[0] > canvas[1] else 1400) if i == first_wall else 720 if inside else 400
        add(lead if i == first_wall else nxt(), a, swap, (hpx * p["aspect"], hpx), panel=i)
        add(nxt(), swap, end, (360 * p["aspect"], 360), panel=i)
    for li, lt in enumerate(b.letters):
        a = 0.45 * mk["out"] if li == z else max(0.0, mk["out"] - 0.5)
        h = 760 if li == z else 420
        add(nxt(), a, end, (h * (lt["x1"] - lt["x0"]), h), floor=li)
        walls[-1]["show"] = round(0.72 * mk["out"] if li == z else a, 3)
    sc = {"kind": "letters", "dur": dur, "year": year, "word": str(cfg.get("word", "RECAP")), "marks": mk, "walls": walls,
          "backdrop": 0}
    if cfg.get("handle"):
        sc["handle"] = str(cfg["handle"])
    return clips, sc


def words_on(seg: dict) -> list[str]:
    """Every word a scene puts on screen (for the plan's readers and the text checks)."""
    sc = seg.get("scene") or {}
    out = [w for p in sc.get("people") or [] for w in (p.get("name"), p.get("when")) if w]
    return out + [w for w in (sc.get("year"), sc.get("word"), sc.get("handle")) if w and sc.get("kind") == "letters"
                  ] + [w for w in (sc.get("year"), sc.get("next")) if w and sc.get("kind") == "tunnel"]
