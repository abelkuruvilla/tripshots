"""The year as a tunnel of pictures (style `year-tunnel`): one unbroken shot. The camera floats close to the floor of
a round tunnel tiled with the footage's pictures, which stream towards it at a steady speed; someone stands in front
of it with their back to us, a black cut-out; over their head the year stands half-way through turning into the next
one (202 with a 6 above a 7), and a small counter runs through its days.

It is one slot of the plan: a segment with `panel: "scene"` (titleseq.py draws it like its other scenes), `scene`
{kind: "tunnel", dur, year, next, days, seed, figure} and `clips`: the pictures of the wall and, when `figure` is set
(an index into clips), last the shot the person is cut from.

The camera never moves, so where each pixel looks on the wall is worked out once (_Wall); a frame only slides the
pictures along it. Measured off the reference: 16 pictures round, 4:3, 2.37 rows a second, all of it constant.
"""
from __future__ import annotations

import calendar
import math
import re
from pathlib import Path

import cv2
import numpy as np

from .util import ReelError, log, short_hash

# the tunnel, its radius being 1; screen measures are shares of the frame's height
ROUND = 16            # pictures round the tunnel
LOW = 0.81            # how far under the tunnel's middle the camera is
TURN = -2.0           # degrees: where the seam nearest the top is
ROW = math.tau / ROUND * 0.75      # a row's length along the tunnel: 4:3 pictures
FOCAL, VANISH = 0.583, 0.771       # focal length; how far down the tunnel's end is
SPEED = 2.37          # rows a second
FAR = 34.0            # nothing is drawn beyond this (it is a few pixels, behind the person)
GAP = 0.008           # half the dark line between two pictures, as a share of a picture
BACK = (17, 17, 15)
TILE = (480, 360)     # pixels a picture is kept at
MIN_PICS, MAX_PICS = 24, 365
FILL = 2.0            # seconds until the last picture has appeared
LEVELS = 6            # half-size copies of the pictures, for the far end
TAPS = 5              # samples a pixel takes along the way the wall is squeezed
HOLD = 1.0            # the last day is held this long
HEAD = 0.523          # where the top of the person's head is
FIG_MIN = 330         # pixels: a smaller figure would be a blob at this size


# ================================================================ the wall
def _atlas(pics: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """Every picture at every size in one image: (image, x of each size's block, pictures per line)."""
    n, th, tw = pics.shape[:3]
    cols = max(1, math.ceil(math.sqrt(n)))
    rows = math.ceil(n / cols)
    xs, x = [], 0
    for lv in range(LEVELS):
        xs.append(x)
        x += cols * (tw >> lv)
    out = np.empty((rows * th, x, 3), np.uint8)
    out[:] = BACK
    bx, by = max(1, round(GAP * tw)), max(1, round(GAP * tw))
    for k in range(n):
        im = pics[k].copy()
        im[:by], im[-by:], im[:, :bx], im[:, -bx:] = BACK, BACK, BACK, BACK
        for lv in range(LEVELS):
            w, h = tw >> lv, th >> lv
            r, c = divmod(k, cols)
            out[r * h:(r + 1) * h, xs[lv] + c * w:xs[lv] + (c + 1) * w] = im
            if lv + 1 < LEVELS:
                im = cv2.resize(im, (tw >> (lv + 1), th >> (lv + 1)), interpolation=cv2.INTER_AREA)
    return out, np.array(xs, np.float32), cols


def order(n: int, rows: int, seed: int) -> np.ndarray:
    """Which picture hangs where: [row, place round the tunnel]. Pictures come best first; each batch goes round the
    tunnel with its best ones overhead, where they are seen best. All n are used before one comes back, and one that
    does is at least a third of them away."""
    rng = np.random.default_rng(seed)
    groups = [np.arange(k, n, 3) for k in range(3)] if n >= 3 * ROUND else [np.arange(n)]
    seq: list[int] = []
    while len(seq) < rows * ROUND:
        for g in groups:
            seq += rng.permutation(g).tolist()
    out = np.array(seq[:rows * ROUND]).reshape(rows, ROUND)
    angle = (np.arange(ROUND) + 0.5) * 360 / ROUND + TURN
    places = np.argsort(np.abs((angle + 180) % 360 - 180), kind="stable")     # overhead first, the floor last
    hung = np.empty_like(out)
    hung[:, places] = np.sort(out, 1)
    return hung


def arrivals(rows: int, seed: int) -> np.ndarray:
    """When each picture appears (seconds): scattered over the first two seconds, most of them early, and some there
    from the first frame: a reel that opens on a dark screen is swiped away."""
    rng = np.random.default_rng(seed + 1)
    t = -0.3 + (FILL + 0.05) * rng.random((rows, ROUND)) ** 1.6
    for r, c in ((3, 0), (4, 1), (3, ROUND - 2), (5, ROUND - 1), (4, 3), (6, ROUND - 3)):
        if r < rows:
            t[r, c] = -1.0
    return t.astype(np.float32)


class _Wall:
    """Where every pixel of a w x h frame looks on the wall."""

    def __init__(self, w: int, h: int, tile: tuple[int, int]):
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        f = FOCAL * h
        dx, dy = (xx + 0.5 - w / 2) / f, (yy + 0.5 - VANISH * h) / f
        r2 = np.maximum(dx * dx + dy * dy, 1e-7)
        z = (-LOW * dy + np.sqrt((LOW * dy) ** 2 + r2 * (1 - LOW * LOW))) / r2     # the ray meets the tunnel
        a = np.arctan2(z * dx, -(z * dy + LOW))                                    # 0 overhead, +-pi on the floor
        z = np.minimum(z, FAR)
        self.u = np.mod((a - math.radians(TURN)) / math.tau * ROUND, ROUND)
        self.v = z / ROW
        # how the pictures are squeezed at each pixel (in a picture's own pixels per pixel of the frame)
        tw, th = tile

        def slope(m, axis, wrap=None):
            g = np.diff(m, axis=axis, append=np.take(m, [-1], axis))
            return g if wrap is None else (g + wrap / 2) % wrap - wrap / 2
        ux, uy = slope(self.u, 1, ROUND) * tw, slope(self.u, 0, ROUND) * tw
        vx, vy = slope(self.v, 1) * th, slope(self.v, 0) * th
        e, g, k = ux * ux + vx * vx, uy * uy + vy * vy, ux * uy + vx * vy
        root = np.sqrt((e - g) ** 2 / 4 + k * k)
        s1 = np.sqrt((e + g) / 2 + root)                       # the most and the least it is squeezed
        s2 = np.sqrt(np.maximum((e + g) / 2 - root, 0))
        t = 0.5 * np.arctan2(2 * k, e - g)
        self.du = (np.cos(t) * ux + np.sin(t) * uy) / tw       # one frame pixel along the squeezed way
        self.dv = (np.cos(t) * vx + np.sin(t) * vy) / th
        self.lod = np.clip(np.log2(np.maximum(np.maximum(s2, s1 / TAPS), 1e-3)), 0, LEVELS - 1).astype(np.float32)
        floor = np.clip((-np.cos(a) - 0.05) / 0.75, 0, 1)
        light = (1 - 0.36 * floor * floor * (3 - 2 * floor)) / (1 + np.maximum(z - 3, 0) / 14)
        light *= np.clip((FAR - z) / (0.6 * FAR), 0, 1)         # it ends in the dark, not at an edge
        self.light = light[..., None].astype(np.float32)


# ================================================================ the person
def figure(c: dict) -> dict | None:
    """The person of shot c as a dark cut-out: {a (their shape), rgb, head (x, y), arms (how far they reach, in body
    widths)}, or None when there is no whole figure from the head to the hips."""
    from .popout import subject_mask
    from .titleseq import _picture
    im, key = _picture(c)
    if im is None:
        return None
    m = subject_mask(im, key)
    h, w = m.shape
    n, lab, st, _ = cv2.connectedComponentsWithStats((m > 0.5).astype(np.uint8))
    if n < 2:
        return None
    k = 1 + int(np.argmax(st[1:, 4]))
    x, y, bw, bh = (int(v) for v in st[k, :4])
    if bh < FIG_MIN or y <= 2 or x <= 1 or x + bw >= w - 1 or bw > 2.2 * bh:
        return None                                            # too small, or cut off by the picture's own edge
    mine = lab[y:y + bh, x:x + bw] == k
    if mine.mean() > 0.8:
        return None                                            # a slab, not somebody
    rows = np.arange(int(0.45 * bh), int(0.62 * bh))           # the waist: where the body's middle is and how wide it is
    xs = [np.nonzero(mine[r])[0] for r in rows]
    xs = [q for q in xs if len(q)]
    if not xs:
        return None
    mid = float(np.median([q.mean() for q in xs]))
    body = float(np.median([np.ptp(q) + 1 for q in xs]))
    band = mine[:, max(0, int(mid - 0.12 * body)):int(mid + 0.12 * body) + 1].any(1)
    top = int(np.argmax(band))                                 # (hands held up are higher than the head)
    if bh - top < 2.0 * body or bh - top < FIG_MIN:
        return None
    arms = min(mid, bw - mid) / max(1.0, body / 2)
    pad = max(4, int(0.03 * bh))
    x0, x1, y0, y1 = max(0, x - pad), min(w, x + bw + pad), max(0, y - pad), min(h, y + bh + pad)
    near = cv2.dilate(mine.astype(np.uint8), np.ones((9, 9), np.uint8), borderType=cv2.BORDER_CONSTANT)
    keep = np.zeros((h, w), np.uint8)
    keep[y:y + bh, x:x + bw] = near
    a = (np.clip((m - 0.2) / 0.7, 0, 1) * keep)[y0:y1, x0:x1].astype(np.float32)
    return {"a": a, "rgb": np.ascontiguousarray(im[y0:y1, x0:x1]), "head": (mid + x - x0, top + y - y0),
            "arms": round(arms, 2), "tall": bh - top}


def _place_figure(f: dict, w: int, h: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The cut-out at its place in the frame: its shape (0..1), its picture, and the soft dark round it."""
    ah, aw = f["a"].shape
    hx, hy = f["head"]
    reach = 1.02 * (1 - HEAD) * h / max(1, f["tall"])          # no feet hang in the air: the legs leave the frame
    side = 2 * max(hx, aw - hx)
    s = max(reach, min(1.6 * reach, 0.95 * w / side))
    if f["arms"] < 1.9:                                        # arms down: a little closer
        s = 1.2 * reach
    M = np.array([[s, 0, w / 2 - s * hx], [0, s, HEAD * h - s * hy]], np.float32)
    inter = cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC
    a = cv2.warpAffine(f["a"], M, (w, h), flags=inter)
    a = np.clip(cv2.GaussianBlur(a, (0, 0), 0.0009 * h), 0, 1)
    rgb = cv2.warpAffine(f["rgb"], M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    lum = cv2.GaussianBlur(rgb @ np.array([0.3, 0.59, 0.11], np.float32), (0, 0), 0.0016 * h).astype(np.float32)
    inside = lum[a > 0.9]
    lo, hi = np.percentile(inside, (10, 97)) if inside.size else (0, 255)
    tone = 4 + 24 * np.clip((lum - lo) / max(30.0, hi - lo), 0, 1) ** 1.3      # the shirt's folds, just
    shade = cv2.GaussianBlur(a, (0, 0), 0.011 * h) * 0.5
    return a[..., None], np.repeat(tone[..., None], 3, 2).astype(np.float32), shade[..., None]


# ================================================================ the words
def _glyphs(text: str, tall: int, narrow: float = 0.72) -> np.ndarray:
    """Heavy narrow letters, `tall` pixels high, as a mask."""
    from PIL import Image, ImageDraw

    from .typo import font
    f = font("archivo", max(12, tall * 2))
    x0, y0, x1, y1 = f.getbbox(text)
    _, d0, _, d1 = f.getbbox("0")
    lay = Image.new("L", (x1 - x0 + 4, y1 - y0 + 4), 0)
    ImageDraw.Draw(lay).text((2 - x0, 2 - y0), text, font=f, fill=255)
    k = tall / max(1, d1 - d0)
    return np.asarray(lay.resize((max(1, round(lay.width * k * narrow)), max(1, round(lay.height * k))), Image.Resampling.LANCZOS))


def split_year(year: str, after: str) -> tuple[str, str, str]:
    """2026 and 2027: what stays (202), what goes (6), what comes (7)."""
    if not after or after == year:
        return year, "", ""
    k = 0
    while k < min(len(year), len(after)) and year[k] == after[k]:
        k += 1
    return year[:k], year[k:], after[k:]


def _put(lay: np.ndarray, m: np.ndarray, x: float, y: float) -> None:
    x, y = round(x), round(y)
    h, w = lay.shape
    x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x + m.shape[1]), min(h, y + m.shape[0])
    if x1 > x0 and y1 > y0:
        lay[y0:y1, x0:x1] = np.maximum(lay[y0:y1, x0:x1], m[y0 - y:y1 - y, x0 - x:x1 - x])


def _year_layer(year: str, after: str, w: int, h: int) -> tuple[np.ndarray, tuple[float, float]]:
    """The year as a mask over the frame, and where the counter's right end and bottom are."""
    tall = round(0.0825 * h)
    stay, old, new = split_year(year, after)
    lay = np.zeros((h, w), np.uint8)
    a = _glyphs(stay, tall) if stay else np.zeros((tall, 1), np.uint8)
    b, c = (_glyphs(t, tall) if t else None for t in (old, new))
    gap = round(0.010 * h) if b is not None else 0
    wide = a.shape[1] + gap + max([m.shape[1] for m in (b, c) if m is not None], default=0)
    x, y = (w - wide) / 2 + 0.015 * h, 0.4715 * h               # (a little right of the head, as the counter is left)
    _put(lay, a, x, y)
    if b is not None:
        _put(lay, b, x + a.shape[1] + gap, y - 0.0415 * h)
        _put(lay, c, x + a.shape[1] + gap, y + 0.0655 * h)
    return lay, (x + 0.0417 * h, 0.4531 * h)


def day_at(t: float, dur: float, days: int) -> int:
    """The counter: from day 1 at the first frame to the last day, held at the end."""
    q = max(0.0, min(1.0, t / max(0.1, dur - HOLD)))
    return min(days, 1 + int(q * (days - 1) + 1e-6))


# ================================================================ the scene
def _load(clips: list[dict], color: dict, tile: tuple[int, int], work: Path, quick: bool) -> np.ndarray:
    """The pictures as they hang on the wall, coloured like any shot; kept in the reel's work folder."""
    from concurrent.futures import ThreadPoolExecutor

    from .render import RENDER_VERSION, _source_frame
    plain = {**color, "vignette": False, "grade": {**(color.get("grade") or {}), "vignette": False, "grain": 0}}
    key = short_hash(repr([sorted((k, str(v)) for k, v in c.items() if k not in ("score", "note")) for c in clips])
                     + repr(plain) + f"{tile}{quick}{RENDER_VERSION}", 16)
    keep = work / "tunnel" / f"{key}.npy"
    if keep.exists():
        try:
            return np.load(keep)
        except (OSError, ValueError):
            pass                                               # a half-written file: made again

    def one(c: dict) -> np.ndarray | None:
        if quick and c.get("thumb") and Path(str(c["thumb"])).exists():
            c = {**c, "kind": "photo", "still": c["thumb"]} if not c.get("log") else c
        try:
            return _source_frame(c, 0.0, plain, tile)
        except (OSError, ReelError):
            return None
    with ThreadPoolExecutor(8) as ex:
        got = [p for p in ex.map(one, clips) if p is not None and p.shape[:2] == (tile[1], tile[0])]
    if not got:
        raise ReelError("none of the tunnel's pictures can be read (is the drive with the footage connected?)")
    if len(got) < len(clips):
        log(f"  {len(clips) - len(got)} of the tunnel's pictures can't be read and are left out")
        return np.stack(got)
    out = np.stack(got)
    try:
        keep.parent.mkdir(parents=True, exist_ok=True)
        tmp = keep.with_suffix(".part.npy")
        np.save(tmp, out)
        tmp.replace(keep)
    except OSError as e:
        log(f"  the tunnel's pictures aren't kept for next time ({str(e)[:60]})")
    return out


class Tunnel:
    def __init__(self, sc: dict, clips: list[dict], size, color: dict, work: Path, quick: bool = False):
        self.sc, (self.w, self.h) = sc, size
        self.dur = float(sc["dur"])
        who = sc.get("figure")
        wall = [c for i, c in enumerate(clips) if i != who]
        k = 4 if quick else 1 if min(size) >= 900 else 2
        self.tile = (TILE[0] // k, TILE[1] // k)
        self.wall = _Wall(self.w, self.h, self.tile)
        self.atlas, self.block, self.per_line = _atlas(_load(wall, color, self.tile, work, quick))
        rows = int(FAR / ROW + SPEED * self.dur) + 4
        seed = int(sc.get("seed", 0))
        self.hung = order(len(wall) if wall else 1, rows, seed) % self._count(wall)
        self.born = arrivals(rows, seed)
        lay, self.count_at = _year_layer(str(sc["year"]), str(sc.get("next") or ""), self.w, self.h)
        self.year = lay.astype(np.float32)[..., None] / 255
        self.year_shade = 1 - 0.45 * cv2.GaussianBlur(self.year, (0, 0), 0.006 * self.h)[..., None]
        fig = figure(clips[who]) if who is not None else None
        self.person = _place_figure(fig, self.w, self.h) if fig else None

    def _count(self, wall: list[dict]) -> int:
        """How many pictures were read (fewer than asked for when some are gone)."""
        lines = self.atlas.shape[0] // self.tile[1]
        return max(1, min(len(wall), lines * self.per_line))

    def _pictures(self, t: float) -> np.ndarray:
        W = self.wall
        v = W.v + SPEED * t
        row, col = v.astype(np.int32), np.minimum(W.u.astype(np.int32), ROUND - 1)
        row = np.minimum(row, len(self.hung) - 1)
        fu, fv = W.u - col, v - row
        pic = self.hung[row, col]
        line, place = np.divmod(pic, self.per_line)
        tw, th = self.tile
        blur = SPEED / 30 * 0.5                                 # half a frame of the pictures' own movement
        acc = np.zeros((self.h, self.w, 3), np.float32)
        for k in range(TAPS):
            q = (k + 0.5) / TAPS - 0.5
            lv = np.minimum((W.lod + (k + 0.5) / TAPS).astype(np.int32), LEVELS - 1)
            z = np.exp2(-lv.astype(np.float32))
            pu = np.clip(fu + q * W.du, 0, 1) * tw * z
            pv = np.clip(fv + q * W.dv + blur * (((k * 2) % TAPS + 0.5) / TAPS - 0.5), 0, 1) * th * z
            mx = self.block[lv] + place * (tw * z) + np.clip(pu - 0.5, 0, tw * z - 1)
            my = line * (th * z) + np.clip(pv - 0.5, 0, th * z - 1)
            acc += cv2.remap(self.atlas, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR)
        acc /= TAPS
        light = W.light
        if t < FILL + 0.1:
            light = light * np.clip((t - self.born[row, col]) / 0.25, 0, 1)[..., None]
        back = np.array(BACK, np.float32)
        return back + (acc - back) * light

    def draw(self, t: float) -> np.ndarray:
        im = self._pictures(max(0.0, min(self.dur, t)))
        im = im * self.year_shade
        im += (250 - im) * self.year
        if self.sc.get("days"):
            self._counter(im, t)
        if self.person:
            a, rgb, shade = self.person
            im *= 1 - shade
            im += (rgb - im) * a
        return np.clip(im + 0.5, 0, 255).astype(np.uint8)

    def _counter(self, im: np.ndarray, t: float) -> None:
        days = int(self.sc["days"])
        m = _glyphs(f"{day_at(t, self.dur, days)}/{days}", round(0.0158 * self.h))
        pad = round(0.012 * self.h)
        m = cv2.copyMakeBorder(m, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=0).astype(np.float32) / 255
        x, y = round(self.count_at[0]) - m.shape[1] + pad, round(self.count_at[1]) - m.shape[0] + pad
        x, y = max(0, x), max(0, y)
        roi = im[y:y + m.shape[0], x:x + m.shape[1]]
        m = m[:roi.shape[0], :roi.shape[1], None]
        roi *= 1 - 0.6 * cv2.GaussianBlur(m, (0, 0), 0.003 * self.h)[..., None]
        roi += (250 - roi) * m


# ================================================================ planning
_ARMS = re.compile(r"\barms? (?:are |is |held |stretched |thrown |flung )?(?:out|wide|spread|open|raised|up)\b|outstretched"
                   r"|(?:spread|open|stretch|rais|lift)\w* (?:his|her|their|both|out)? ?(?:his |her |their )?arms", re.I)
_BEHIND = re.compile(r"from behind|back to (?:the )?camera|facing away|seen from the back|from the back", re.I)


def _said(s: dict) -> tuple[bool, bool]:
    """What the AI's own words say of a shot's person: (arms held out, seen from behind)."""
    a = s.get("ai") or {}
    t = f"{a.get('caption') or ''} {a.get('description') or ''} {' '.join(map(str, a.get('tags') or []))}"
    return bool(_ARMS.search(t)), bool(_BEHIND.search(t))


def cast_figure(shots: list[dict], style: dict, tries: int = 16) -> dict | None:
    """The shot the person is cut from: one person, whole, best with their arms out and their back to us. Each one
    tried is cut out here, so a bad cut-out never reaches the reel."""
    from .planner import _quality
    from .popout import have_cutout
    from .titleseq import _count
    if not have_cutout():
        log("tunnel: cutting a person out needs rembg (re-run ./install.sh), so nobody stands in it")
        return None
    rows = []
    for s in shots:
        ai = s.get("ai") or {}
        n = _count(s)
        if n is None:                                          # the AI never looked: a face says it is somebody
            n = ((s.get("insight") or {}).get("faces") or {}).get("n")
        if n != 1 or ai.get("shot_size") in ("close", "detail"):
            continue
        out, behind = _said(s)
        box = ai.get("subject_box") or [0, 0, 1, 1]
        tall = max(0.0, box[3] - box[1]) * float(s.get("h") or 1080)
        if tall < FIG_MIN * 0.8:
            continue
        rows.append((4 * out + 2 * behind + 0.15 * _quality(s) + min(1.0, tall / 900), s))
    rows.sort(key=lambda r: -r[0])
    best, src = None, {}
    for v, s in rows:
        if tries <= 0:
            break
        if src.get(s["src"], 0) >= 2:
            continue
        src[s["src"]] = src.get(s["src"], 0) + 1
        tries -= 1
        c = figure_clip(s, style)
        try:
            f = figure(c)
        except (OSError, ReelError) as e:
            log(f"tunnel: {s['id']} can't be cut out ({str(e)[:70]})")
            continue
        if f is None:
            continue
        got = v + 2.5 * min(1.0, max(0.0, f["arms"] - 1) / 2) + min(1.0, f["tall"] / 1100)
        if best is None or got > best[0]:
            best = (got, s, c, f)
    if best is None:
        log("tunnel: no picture shows one whole person clearly enough to cut out, so nobody stands in it")
        return None
    _, s, c, f = best
    log(f"tunnel: the person is cut from {s['id']} ({Path(s['src']).name}, arms {'out' if f['arms'] >= 1.9 else 'down'})")
    return c


def figure_clip(s: dict, style: dict) -> dict:
    from .titleseq import _entry
    return _entry(s, 1.0, style, (1080, 1080))


def _years(cfg: dict, pool: list[dict]) -> tuple[str, str, int]:
    from datetime import datetime

    from .titleseq import year_of
    year = str(cfg.get("year") or year_of(pool) or datetime.now().year)
    after = cfg.get("next", "auto")
    after = "" if after in (False, None, "", "off") else str(after)
    if after == "auto":
        after = str(int(year) + 1) if year.isdigit() else ""
    return year, after, _days(year) if str(cfg.get("counter", "on")).lower() not in ("off", "false") else 0


def _days(year: str) -> int:
    return 366 if year.isdigit() and calendar.isleap(int(year)) else 365


def whole(grid: dict, music: dict | None, target: float) -> dict:
    """The grid at the length asked for, or as long as the song goes on: a reel without cuts needn't end on one."""
    left = float(music["duration"]) - float(grid["music_start"]) if music else target
    dur = int(min(target, left) * 30 + 1e-6) / 30
    beats = grid.get("beats_all") or grid["beats"]
    return {**grid, "duration": round(dur, 4), "beats": [b for b in beats if b <= dur + 0.01]}


def build(shots: list[dict], grid: dict, style: dict) -> list[dict]:
    """The plan's one segment."""
    from .planner import _quality
    from .titleseq import _entry, _pool, _spread
    cfg = style["title_sequence"]
    pool = _pool(shots, style)
    if len(pool) < MIN_PICS:
        raise ReelError(f"the tunnel needs at least {MIN_PICS} different good shots, and there are {len(pool)}: "
                        "add footage, or use another style")
    pics = _spread(pool, max(MIN_PICS, min(MAX_PICS, int(cfg.get("pictures", MAX_PICS)))), set())
    pics.sort(key=lambda s: -_quality(s))
    clips = [_entry(s, 1.0, style, TILE) for s in pics]
    dur = float(grid["duration"])
    year, after, days = _years(cfg, pool)
    sc = {"kind": "tunnel", "dur": dur, "year": year, "next": after, "days": days,
          "seed": int(style["shots"].get("variant", 0) or 0)}
    who = cast_figure(shots, style) if str(cfg.get("person", "auto")).lower() not in ("off", "false", "none") else None
    if who:
        sc["figure"] = len(clips)
        clips.append(who)
    first = who or clips[0]
    log(f"tunnel {year}{' > ' + after if after else ''}: {len(pics)} pictures, {dur:.1f}s")
    return [{"panel": "scene", "kind": "panel", "layout": "panel", "scene": sc, "clips": clips, "out_start": 0.0,
             "dur": dur, "level": "medium", "shot_id": first["shot_id"], "src": first["src"],
             "thumb": first.get("thumb"), "people": bool(who), "note": f"a tunnel of {len(pics)} pictures",
             "subject_out": {"y0": 0.35, "y1": 0.65}, "static": False, "score": max(c["score"] for c in clips),
             "trans_out": None, "trans_dur": 0.0, "trans_params": {}, "idx": 0, "drop": False}]


def edit(seg: dict, ed: dict, shots: dict | None = None, style: dict | None = None) -> str:
    """One change to the tunnel (planedit `scene`): year, next ("" for none), counter, figure (a shot id, or "none").
    Returns what was done; ValueError when it can't be."""
    slot, seg = seg, {**seg, "scene": {**seg["scene"]}}        # (all of it or nothing)
    sc = seg["scene"]
    done = []
    bad = {"person", "name", "when", "remove", "word", "handle", "colors"} & set(ed)
    if bad:
        raise ValueError(f"{', '.join(sorted(bad))}: the tunnel has year, next, counter and figure")
    if "year" in ed:
        y = str(ed["year"]).strip()
        if not (y.isdigit() and len(y) == 4):
            raise ValueError("year must be four digits")
        sc["year"] = y
        if sc.get("next") and "next" not in ed:
            sc["next"] = str(int(y) + 1)
        if sc.get("days"):
            sc["days"] = _days(y)
        done.append(f"year {y}")
    if "next" in ed:
        y = str(ed["next"] or "").strip()
        if y and not (y.isdigit() and len(y) == 4):
            raise ValueError("next must be four digits, or empty for none")
        sc["next"] = y
        done.append(f"next year {y or 'off'}")
    if "counter" in ed:
        on = str(ed["counter"]).lower() not in ("off", "false", "0", "none")
        sc["days"] = _days(str(sc["year"])) if on else 0
        done.append(f"day counter {'on' if on else 'off'}")
    if "figure" in ed:
        done.append(_set_figure(seg, str(ed["figure"] or "none"), shots or {}, style or {}))
    if not done:
        raise ValueError("nothing to change: year, next, counter or figure")
    slot.update(seg)
    return "; ".join(done)


def _set_figure(seg: dict, want: str, shots: dict, style: dict) -> str:
    sc, clip = seg["scene"], None
    if want.lower() not in ("none", "off"):
        if want not in shots:
            raise ValueError(f"no shot {want}")
        clip = figure_clip(shots[want], style)
        if figure(clip) is None:
            raise ValueError(f"{want} doesn't show one whole person clearly enough to cut out")
    old = sc.pop("figure", None)
    seg["clips"] = [c for i, c in enumerate(seg["clips"]) if i != old]
    if clip is None:
        return "nobody stands in the tunnel"
    sc["figure"] = len(seg["clips"])
    seg["clips"] = seg["clips"] + [clip]
    seg.update({k: clip.get(k) for k in ("shot_id", "src", "thumb")})
    return f"the person is cut from {want}"
