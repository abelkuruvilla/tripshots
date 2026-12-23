"""A year in hollow 3D digits: a block of metal with the digits sunk into it as deep wells, the trip's clips playing on
the wells' curved walls and mirrored in their floors, and a camera that starts inside one digit and flies out until
the whole title stands in front of it (after the year-recap title sequences made in Blender).

A small ray caster in NumPy and OpenCV, so nothing has to be installed. All surfaces are flat pieces: the walls (each
curve cut into short facets), the block's face with the digits as holes, its sides, the floors, and a second word in
solid letters. For every pixel the nearest surface is found (a depth buffer), then each surface's picture is looked up
once. Units: the digits are 1 high; x right, y down, z into the block (its face lies at z = 0).
"""
from __future__ import annotations

import functools
import math

import cv2
import numpy as np

DEPTH = 0.42        # how deep the wells are
MARGIN = 0.13       # metal round the digits
PANEL = 0.62        # the longest stretch of wall one clip covers
RASTER = 900        # pixels per unit the letter shapes are traced at
SS = 1.5            # drawn this much larger, then scaled down (smooth edges)
NEAR = 0.02
FAR = 1e6


# ---------------------------------------------------------------- shapes
def _glyph(ch: str, font: str) -> tuple[np.ndarray, float]:
    """One character as a filled mask (RASTER pixels per cap height, padded by 20) and its width in units."""
    from PIL import Image, ImageDraw
    from .typo import font as load_font
    size = 1000
    box = load_font(font, size).getbbox("0")
    f = load_font(font, int(round(size * RASTER / max(1, box[3] - box[1]))))
    x0, y0, x1, y1 = f.getbbox(ch)
    im = Image.new("L", (x1 - x0 + 40, y1 - y0 + 40), 0)
    ImageDraw.Draw(im).text((20 - x0, 20 - y0), ch, font=f, fill=255)
    return np.asarray(im), (x1 - x0) / RASTER


def outlines(text: str, font: str = "anton", gap: float = 0.06, solid: str = "0") -> tuple[list[dict], float]:
    """The text's letters as polygons: [{ch, x0, x1, loops: [(points (n, 2), is_hole)]}] and the total width.
    solid: characters whose inside counter is filled (a hollow 0 reads better as one open well)."""
    out, x = [], 0.0
    for ch in text:
        if ch == " ":
            x += 0.28
            continue
        m, w = _glyph(ch, font)
        cs, hier = cv2.findContours((m > 127).astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        loops = []
        for c, h in zip(cs, hier[0]):
            hole = h[3] >= 0
            if (hole and ch in solid) or cv2.contourArea(c) < 200:
                continue
            p = cv2.approxPolyDP(c, 1.1, True)[:, 0].astype(np.float64)
            area = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
            if (area > 0) == hole:   # round the well clockwise on screen, round an island the other way
                p = p[::-1]
            loops.append(((p - 20) / RASTER + [x, 0.0], hole))
        out.append({"ch": ch, "x0": x, "x1": x + w, "loops": loops})
        x += w + gap
    return out, max(0.0, x - gap)


def _split(pts: np.ndarray, longest: float, start_top: bool) -> list[np.ndarray]:
    """A closed loop cut into stretches for one picture each: at the sharp corners, and where a stretch is too long.
    Tiny stretches join the next one, so a picture bends round a small corner instead of ending there."""
    n = len(pts)
    e = np.roll(pts, -1, 0) - pts
    ang = np.arctan2(e[:, 1], e[:, 0])
    turn = np.abs((ang - np.roll(ang, 1) + math.pi) % (2 * math.pi) - math.pi)
    corners = [i for i in range(n) if turn[i] > 0.6]
    if not corners:
        # a smooth ring (the 0): the first picture sits in the middle of its top
        total = float(np.linalg.norm(e, axis=1).sum())
        k = max(3, int(round(total / longest)))
        ring = _resample(pts, 0.02)
        if start_top:
            cx = (pts[:, 0].min() + pts[:, 0].max()) / 2
            top = int(np.argmin(ring[:, 1] * 4 + np.abs(ring[:, 0] - cx)))
            ring = np.roll(ring, -(top - len(ring) // (2 * k)), 0)
        cut = [round(j * len(ring) / k) for j in range(k + 1)]
        ring = np.vstack([ring, ring[:1]])
        return [_simplify(ring[a:b + 1]) for a, b in zip(cut, cut[1:])]
    parts = []
    for a, b in zip(corners, corners[1:] + [corners[0] + n]):
        parts.append(pts[[i % n for i in range(a, b + 1)]])
    joined: list[np.ndarray] = []
    for p in parts:
        if joined and (_len(p) < 0.16 or _len(joined[-1]) < 0.16) and _len(p) + _len(joined[-1]) <= longest:
            joined[-1] = np.vstack([joined[-1], p[1:]])
        else:
            joined.append(p)
    out = []
    for p in joined:
        k = max(1, int(math.ceil(_len(p) / longest - 0.15)))
        if k == 1:
            out.append(p)
            continue
        r = _resample(np.vstack([p]), 0.02, closed=False)
        cut = [round(j * (len(r) - 1) / k) for j in range(k + 1)]
        out += [_simplify(r[a:b + 1]) for a, b in zip(cut, cut[1:])]
    return out


def _len(p: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(p, axis=0), axis=1).sum())


def _resample(p: np.ndarray, step: float, closed: bool = True) -> np.ndarray:
    q = np.vstack([p, p[:1]]) if closed else p
    s = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(q, axis=0), axis=1))])
    n = max(4, int(round(s[-1] / step)))
    t = np.linspace(0, s[-1], n, endpoint=not closed)
    return np.stack([np.interp(t, s, q[:, 0]), np.interp(t, s, q[:, 1])], 1)


def _simplify(p: np.ndarray) -> np.ndarray:
    q = cv2.approxPolyDP((p * 1e4).astype(np.int32)[:, None], 14, False)[:, 0] / 1e4
    return q if len(q) >= 2 else p


# ---------------------------------------------------------------- objects
class Solid:
    """One object in its own space: facets [(x0, y0, x1, y1, u0, u1, material)] standing on z 0..high, a face at
    z = 0 cut out by `mask` (1 = metal), and, for a block of wells, the floors behind the holes."""

    def __init__(self):
        self.facets: list[tuple] = []
        self.high = DEPTH
        self.box = (0.0, 0.0, 1.0, 1.0)
        self.face: np.ndarray | None = None      # H x W x 3: metal, rim, brushed grain
        self.wells = False
        self.panels: list[dict] = []             # one per picture: {len, letter, aspect}
        self.letters: list[dict] = []


def _grain(h: int, w: int, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    g = rng.normal(0, 1, (h, max(4, w // 24))).astype(np.float32)
    g = cv2.resize(g, (w, h), interpolation=cv2.INTER_CUBIC) + 0.6 * cv2.resize(
        rng.normal(0, 1, (h, max(4, w // 160))).astype(np.float32), (w, h), interpolation=cv2.INTER_CUBIC)
    return np.clip(0.5 + g * 0.16, 0, 1)


def _face(box, letters, metal_outside: bool, extra=(), px: int = 800) -> np.ndarray:
    x0, y0, x1, y1 = box
    w, h = int(round((x1 - x0) * px)), int(round((y1 - y0) * px))
    m = np.zeros((h, w), np.uint8)
    for lt in letters:
        for pts, hole in lt["loops"]:
            cv2.fillPoly(m, [np.round(((pts - [x0, y0]) * px) * 16).astype(np.int32)], 0 if hole else 255,
                         lineType=cv2.LINE_AA, shift=4)
    for a, b, c, d in extra:
        cv2.rectangle(m, (int((a - x0) * px), int((b - y0) * px)), (int((c - x0) * px), int((d - y0) * px)), 255, -1)
    metal = 255 - m if metal_outside else m
    far = cv2.distanceTransform((metal > 127).astype(np.uint8), cv2.DIST_L2, 5) / px
    rim = np.clip(1.0 - far / 0.013, 0, 1) ** 0.7 if metal_outside else np.clip(1.0 - far / 0.02, 0, 1)
    return np.dstack([metal.astype(np.float32) / 255, rim.astype(np.float32), _grain(h, w)])


@functools.lru_cache(maxsize=4)
def block(text: str, font: str = "anton", panel: float = PANEL) -> Solid:
    """The block with the text sunk into it."""
    letters, width = outlines(text, font)
    s = Solid()
    s.wells, s.letters = True, letters
    s.box = (-MARGIN, -MARGIN, width + MARGIN, 1.0 + MARGIN)
    for li, lt in enumerate(letters):
        for pts, hole in lt["loops"]:
            if hole and abs(_len(np.vstack([pts, pts[:1]]))) < 0.5:
                pieces = [np.vstack([pts, pts[:1]])]
            else:
                pieces = _split(pts, panel, start_top=not hole)
            for p in pieces:
                mat, total, u = len(s.panels), max(1e-6, _len(p)), 0.0
                for a, b in zip(p, p[1:]):
                    d = float(np.linalg.norm(b - a))
                    if d > 1e-6:
                        s.facets.append((*a, *b, u / total, (u + d) / total, mat))
                        u += d
                mid = _resample(p, 0.02, closed=False)
                s.panels.append({"len": total, "letter": li, "aspect": total / DEPTH, "hole": hole,
                                 "at": mid[len(mid) // 2].tolist()})
    s.face = _face(s.box, letters, True)
    return s


@functools.lru_cache(maxsize=4)
def word(text: str, font: str = "anton", bars: bool = True, high: float = 0.16) -> Solid:
    """The second word: solid letters with a bar over and under them."""
    letters, width = outlines(text, font, gap=0.045, solid="")
    s = Solid()
    s.high, s.letters = high, letters
    extra = []
    if bars:
        extra = [(0.0, -MARGIN, width, -MARGIN + 0.035), (0.0, 1.0 + MARGIN - 0.035, width, 1.0 + MARGIN)]
    s.box = (-0.01, -MARGIN - 0.01, width + 0.01, 1.0 + MARGIN + 0.01)
    loops = [pts for lt in letters for pts, _ in lt["loops"]]
    loops += [np.array([(a, b), (c, b), (c, d), (a, d)]) for a, b, c, d in extra]
    for pts in loops:
        q = np.vstack([pts, pts[:1]])[::-1]     # seen from outside: the other way round
        for a, b in zip(q, q[1:]):
            if np.linalg.norm(b - a) > 1e-6:
                s.facets.append((*a, *b, 0.0, 1.0, 0))
    s.face = _face(s.box, letters, False, extra)
    s.bars = extra
    return s


# ---------------------------------------------------------------- the camera
class Camera:
    def __init__(self, eye, target, roll: float = 0.0, fov: float = 60.0, up=(0.0, -1.0, 0.0)):
        """fov: across the frame's longer side is too wide for upright frames, so it is measured on the shorter one."""
        self.eye = np.asarray(eye, np.float64)
        f = np.asarray(target, np.float64) - self.eye
        f /= np.linalg.norm(f) + 1e-12
        r = np.cross(f, np.asarray(up, np.float64))
        r /= np.linalg.norm(r) + 1e-12
        d = np.cross(f, r)
        c, s = math.cos(roll), math.sin(roll)
        self.f, self.r, self.d = f, c * r + s * d, c * d - s * r
        self.fov = fov


def _rot(rx: float, ry: float = 0.0) -> np.ndarray:
    cx, sx, cy, sy = math.cos(rx), math.sin(rx), math.cos(ry), math.sin(ry)
    return (np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]) @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]]))


class Rays:
    """The camera's rays over a frame, in an object's own space."""

    def __init__(self, cam: Camera, w: int, h: int, move=(0.0, 0.0, 0.0), turn: np.ndarray | None = None,
                 scale: float = 1.0):
        self.w, self.h = w, h
        self.focal = 0.5 * min(w, h) / math.tan(math.radians(cam.fov) / 2)
        R = np.eye(3) if turn is None else turn
        inv = R.T / scale
        self.eye = inv @ (cam.eye - np.asarray(move, np.float64))
        self.f, self.r, self.d = inv @ cam.f, inv @ cam.r, inv @ cam.d
        self.R, self.scale = R, scale
        self.basis = np.stack([cam.r, cam.d, cam.f])      # world to camera
        self.world = lambda p: (R @ (np.asarray(p, np.float64) * scale).T).T + np.asarray(move, np.float64)
        self.cam_eye = cam.eye
        self.xs = ((np.arange(w, dtype=np.float32) + 0.5 - w / 2) / self.focal)[None, :]
        self.ys = ((np.arange(h, dtype=np.float32) + 0.5 - h / 2) / self.focal)[:, None]

    def dirs(self, y0: int, y1: int, x0: int, x1: int):
        xs, ys = self.xs[:, x0:x1], self.ys[y0:y1]
        return [np.float32(self.f[k]) + xs * np.float32(self.r[k]) + ys * np.float32(self.d[k]) for k in range(3)]

    def bounds(self, pts) -> tuple[int, int, int, int] | None:
        """The pixel box (y0, y1, x0, x1) a flat polygon covers, cut at the lens."""
        c = (self.world(pts) - self.cam_eye) @ self.basis.T
        out = []
        for a, b in zip(c, np.roll(c, -1, 0)):
            if a[2] > NEAR:
                out.append(a)
            if (a[2] > NEAR) != (b[2] > NEAR):
                k = (NEAR - a[2]) / (b[2] - a[2])
                out.append(a + (b - a) * k)
        if len(out) < 3:
            return None
        q = np.array(out)
        x = self.w / 2 + self.focal * q[:, 0] / q[:, 2]
        y = self.h / 2 + self.focal * q[:, 1] / q[:, 2]
        x0, x1 = max(0, int(math.floor(max(-1e6, x.min())))), min(self.w, int(math.ceil(min(1e6, x.max()))) + 1)
        y0, y1 = max(0, int(math.floor(max(-1e6, y.min())))), min(self.h, int(math.ceil(min(1e6, y.max()))) + 1)
        return (y0, y1, x0, x1) if x1 > x0 and y1 > y0 else None


# ---------------------------------------------------------------- finding surfaces
SKY, FACE, SIDE, FLOOR = -1, -2, -3, -4


def _buffers(w: int, h: int) -> dict:
    return {"t": np.full((h, w), FAR, np.float32), "id": np.full((h, w), SKY, np.int16),
            "u": np.zeros((h, w), np.float32), "v": np.zeros((h, w), np.float32),
            "obj": np.zeros((h, w), np.uint8)}


def cast(s: Solid, rays: Rays, buf: dict, obj: int = 0) -> dict | None:
    """Puts the object's nearest surfaces into the buffers. For a block of wells also returns what its floors show:
    {mask, u, v (across the block), id, wu, wv (the wall each floor pixel mirrors)}."""
    E = rays.eye.astype(np.float32)
    x0, y0, x1, y1 = s.box
    H = np.float32(s.high)
    full = s.wells
    corners = [(x0, y0, 0), (x1, y0, 0), (x1, y1, 0), (x0, y1, 0)]
    fl = None
    if full:
        fl = {"t": np.full_like(buf["t"], FAR), "u": np.zeros_like(buf["t"]), "v": np.zeros_like(buf["t"]),
              "id": np.full(buf["t"].shape, SKY, np.int16), "wt": np.full_like(buf["t"], FAR),
              "wu": np.zeros_like(buf["t"]), "wv": np.zeros_like(buf["t"])}

    def on_face(z: float, box):
        """(t, x, y, how much metal) where the rays meet the plane at z."""
        a, b, c, d = box
        dx, dy, dz = rays.dirs(a, b, c, d)
        with np.errstate(divide="ignore", invalid="ignore"):
            t = (np.float32(z) - E[2]) / dz
        t = np.where(np.isfinite(t) & (t > NEAR), t, FAR).astype(np.float32)
        x, y = E[0] + t * dx, E[1] + t * dy
        fh, fw = s.face.shape[:2]
        mx = (x - np.float32(x0)) / np.float32(x1 - x0) * fw - 0.5
        my = (y - np.float32(y0)) / np.float32(y1 - y0) * fh - 0.5
        return t, x, y, np.clip(mx, -9, fw + 9), np.clip(my, -9, fh + 9)

    if E[2] < 0 and (b := rays.bounds(corners)):          # the face, seen from in front of it
        t, x, y, mx, my = on_face(0.0, b)
        metal = cv2.remap(s.face[..., 0], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        sl = np.s_[b[0]:b[1], b[2]:b[3]]
        hit = (metal > 0.3) & (t < buf["t"][sl])
        for k, v in (("t", t), ("u", mx), ("v", my)):
            np.copyto(buf[k][sl], v, where=hit)
        buf["id"][sl][hit] = FACE
        buf["obj"][sl][hit] = obj
    if full:
        low = [(p[0], p[1], s.high) for p in corners]
        if E[2] < s.high and (b := rays.bounds(low)):      # the floors
            t, x, y, mx, my = on_face(s.high, b)
            metal = cv2.remap(s.face[..., 0], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=1)
            sl = np.s_[b[0]:b[1], b[2]:b[3]]
            hit = (metal <= 0.5) & (t < FAR)
            for k, v in (("t", t), ("u", x), ("v", y)):
                np.copyto(fl[k][sl], v, where=hit)
    walls = list(s.facets)
    if full:
        q = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)][::-1]
        walls += [(*a, *b, 0.0, 1.0, SIDE) for a, b in zip(q, q[1:])]
    for ax, ay, bx, by, u0, u1, mat in walls:
        ex, ey = bx - ax, by - ay
        L = math.hypot(ex, ey)
        nx, ny = -ey / L, ex / L                          # towards the side the wall is seen from
        dist = (E[0] - ax) * nx + (E[1] - ay) * ny
        if dist <= 1e-5:
            continue
        deep = 2 * s.high if full and mat >= 0 else s.high
        b = rays.bounds([(ax, ay, 0), (bx, by, 0), (bx, by, deep), (ax, ay, deep)])
        if b is None:
            continue
        dx, dy, dz = rays.dirs(*b)
        den = np.float32(nx) * dx + np.float32(ny) * dy
        with np.errstate(divide="ignore", invalid="ignore"):
            t = np.float32(-dist) / den
        t = np.where(den < -1e-7, t, FAR).astype(np.float32)
        q = ((E[0] + t * dx - np.float32(ax)) * np.float32(ex) + (E[1] + t * dy - np.float32(ay)) * np.float32(ey)) \
            / np.float32(L * L)
        z = E[2] + t * dz
        sl = np.s_[b[0]:b[1], b[2]:b[3]]
        on = (q >= -1e-4) & (q <= 1.0001) & (t > NEAR) & (t < FAR) & (z >= 0)
        hit = on & (z <= H * np.float32(1.004)) & (t < buf["t"][sl])
        u = np.float32(u0) + q * np.float32(u1 - u0)
        if hit.any():
            np.copyto(buf["t"][sl], t, where=hit)
            np.copyto(buf["u"][sl], u, where=hit)
            np.copyto(buf["v"][sl], z / H, where=hit)
            buf["id"][sl][hit] = mat if full else SIDE
            buf["obj"][sl][hit] = obj
        if deep > s.high:                                  # the same wall, mirrored in the floor
            hit = on & (z > H) & (z <= 2 * H) & (t < fl["wt"][sl]) & (fl["t"][sl] < FAR)
            if hit.any():
                np.copyto(fl["wt"][sl], t, where=hit)
                np.copyto(fl["wu"][sl], u, where=hit)
                np.copyto(fl["wv"][sl], 2 - z / H, where=hit)
                fl["id"][sl][hit] = mat
    if full:
        seen = fl["t"] < buf["t"]
        buf["t"][seen] = fl["t"][seen]
        buf["id"][seen] = FLOOR
        buf["obj"][seen] = obj
        fl["mask"] = seen
    return fl


# ---------------------------------------------------------------- pictures on surfaces
def _box_of(mask: np.ndarray) -> tuple[slice, slice] | None:
    ys = np.flatnonzero(mask.any(1))
    if not len(ys):
        return None
    xs = np.flatnonzero(mask[ys[0]:ys[-1] + 1].any(0))
    return slice(ys[0], ys[-1] + 1), slice(xs[0], xs[-1] + 1)


def paint(out: np.ndarray, ids: np.ndarray, u: np.ndarray, v: np.ndarray, pics: dict, where=None) -> None:
    """Each picture onto the pixels showing it (out: float32 RGB)."""
    for mat in np.unique(ids):
        if mat < 0 or int(mat) not in pics:
            continue
        m = ids == mat
        if where is not None:
            m &= where
        b = _box_of(m)
        if b is None:
            continue
        pic = pics[int(mat)]
        m = m[b]
        uu, vv = u[b], v[b]
        # a far wall is drawn from a smaller copy, or it shimmers
        n = int(m.sum())
        hu, hv = float(np.ptp(uu[m])) if n else 1.0, float(np.ptp(vv[m])) if n else 1.0
        texels = max(1.0, hu * pic.shape[1] * hv * pic.shape[0])
        k = math.sqrt(texels / max(1, n))
        if k > 1.35:
            pic = cv2.resize(pic, (max(8, int(pic.shape[1] / k * 1.15)), max(8, int(pic.shape[0] / k * 1.15))),
                             interpolation=cv2.INTER_AREA)
        ph, pw = pic.shape[:2]
        got = cv2.remap(pic, uu * pw - 0.5, vv * ph - 0.5, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        reg = out[b]
        reg[m] = got[m]


def mix(a, b, k: float) -> np.ndarray:
    return np.asarray(a, np.float32) * (1 - k) + np.asarray(b, np.float32) * k


def render(cam: Camera, size: tuple[int, int], year: Solid, pics: dict, floors: dict, look: dict,
           second: Solid | None = None, place: dict | None = None, backdrop: np.ndarray | None = None) -> np.ndarray:
    """One frame (uint8 RGB). pics {panel: picture}, floors {letter: (picture, how clearly it shows 0..1)}. look:
    metal (RGB 0..1 of the block), metal2 (the second word), glow (RGB added round it), lit (0..1: how much the
    clips still play), tints {letter: (RGB, amount)}, sweep (-0.5..1.5: a light passing over the metal), rim."""
    W, H = size
    w, h = int(round(W * SS)), int(round(H * SS))
    buf = _buffers(w, h)
    rays = Rays(cam, w, h)
    fl = cast(year, rays, buf, 0)
    if second is not None and place is not None:
        cast(second, Rays(cam, w, h, place["move"], place.get("turn"), place.get("scale", 1.0)), buf, 1)
    if backdrop is not None:
        out = cv2.resize(backdrop, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    else:
        out = np.zeros((h, w, 3), np.float32)
    ids = buf["id"]
    lit = float(look.get("lit", 1.0))
    sweep = float(look.get("sweep", -1.0))
    # the floors: the walls mirrored in them, and each letter's own clip fading in
    m = fl["mask"]
    if (b := _box_of(m)) is not None:
        mb = m[b]
        under = np.zeros((*mb.shape, 3), np.float32)
        under[:] = 14
        paint(under, fl["id"][b], fl["wu"][b], fl["wv"][b], pics, mb)
        fall = np.clip(1.0 - 0.75 * (1.0 - fl["wv"][b]), 0, 1)[..., None]      # weaker away from the wall
        under = under * (0.62 * fall) + 10
        for li, lt in enumerate(year.letters):
            pic, k = floors.get(li, (None, 0.0))
            if pic is None or k <= 0.01:
                continue
            gx0, gx1 = lt["x0"], lt["x1"]
            mine = mb & (fl["u"][b] >= gx0 - 0.01) & (fl["u"][b] <= gx1 + 0.01)
            if not mine.any():
                continue
            ph, pw = pic.shape[:2]
            got = cv2.remap(pic, ((fl["u"][b] - gx0) / (gx1 - gx0) * pw).astype(np.float32), (fl["v"][b] * ph).astype(np.float32),
                            cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE).astype(np.float32)
            under[mine] = (under * (1 - 0.8 * k) + got * (0.86 * k))[mine]
        out[b][mb] = under[mb]
    wall = ids >= 0
    paint(out, ids, buf["u"], buf["v"], pics)
    # light in the wells: a bright lip at the top of the walls, darker towards the floor
    if (b := _box_of(wall)) is not None:
        wb = wall[b]
        v = buf["v"][b]
        shade = (1.03 - 0.26 * v * v) + 0.5 * np.clip(1 - v / 0.02, 0, 1)
        out[b][wb] = (out[b] * shade[..., None])[wb]
    if look.get("tints") or lit < 1:
        well = wall | m
        letter_of = np.array([p["letter"] for p in year.panels] + [0], np.int16)
        for li, lt in enumerate(year.letters):
            tint, k = (look.get("tints") or {}).get(li, (None, 0.0))
            if (tint is None or k <= 0) and lit >= 1:
                continue
            mine = (wall & (letter_of[np.clip(ids, 0, len(year.panels))] == li)) | (
                m & (fl["u"] >= lt["x0"] - 0.01) & (fl["u"] <= lt["x1"] + 0.01))
            if not mine.any():
                continue
            px = out[mine]
            if tint is not None and k > 0:
                g = px @ np.array([0.3, 0.59, 0.11], np.float32)
                g = np.clip((g - 24) * 1.25, 0, 255)[:, None]
                px = px * (1 - k) + (g * np.asarray(tint, np.float32) + 0.16 * np.maximum(g - 150, 0)) * k
            if lit < 1:
                px = px * (0.13 + 0.87 * lit)
            out[mine] = px
        del well
    # metal: the face (brushed, lit from above, a light passing over it), the lips round the holes, the sides
    for obj, s in ((0, year), (1, second)):
        if s is None:
            continue
        base = np.asarray(look["metal"] if obj == 0 else look.get("metal2", look["metal"]), np.float32) * 255
        f = (ids == FACE) & (buf["obj"] == obj)
        if (b := _box_of(f)) is not None:
            fb = f[b]
            mx, my = buf["u"][b], buf["v"][b]
            tex = cv2.remap(s.face, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            fh, fw = s.face.shape[:2]
            px, py = mx / fw, my / fh
            light = 0.86 + 0.34 * (tex[..., 2] - 0.5) * 2 * float(look.get("brushed", 0.5)) + 0.22 * (0.5 - py)
            # what polished metal mirrors: two broad soft bands across it
            light += float(look.get("shine", 0.0)) * (0.30 * np.sin(6.0 * px + 2.2 * py + 0.6) - 0.10 * np.cos(13.0 * px - 3.0 * py))
            if -0.5 < sweep < 1.5:
                light += 0.9 * np.exp(-((px + 0.25 * py - sweep) / 0.13) ** 2) * float(look.get("sweep_gain", 1.0))
            col = base[None, None] * light[..., None]
            rim = tex[..., 1:2] * float(look.get("rim", 0.5))
            col = col * (1 - rim) + (base * 0.5 + 118) * rim
            out[b][fb] = col[fb]
        f = (ids == SIDE) & (buf["obj"] == obj)
        if (b := _box_of(f)) is not None:
            fb = f[b]
            v = buf["v"][b]
            col = (base * 0.42)[None, None] * (1.15 - 0.55 * v)[..., None] + 30 * np.clip(1 - v / 0.03, 0, 1)[..., None]
            out[b][fb] = col[fb]
    small = cv2.resize(out, (W, H), interpolation=cv2.INTER_AREA)
    bloom = float(look.get("bloom", 0.0))
    if bloom > 0:
        q = cv2.resize(np.maximum(small - 150, 0), (W // 8, H // 8), interpolation=cv2.INTER_AREA)
        q = cv2.GaussianBlur(q, (0, 0), W / 8 * 0.02) + 0.6 * cv2.GaussianBlur(q, (0, 0), W / 8 * 0.06)
        small += cv2.resize(q, (W, H), interpolation=cv2.INTER_LINEAR) * bloom
    return np.clip(small, 0, 255).astype(np.uint8)
