"""The memory swarm: a cloud of the trip's pictures floating in depth round a person, drifting towards the camera
and rushing past it at the end, like a year of memories flying by (after the year-recap trend).

Segment `swarm` {cards: [thumb paths], count, seed, speed, depth, face [x, y], exit}: render.py builds the field
once per shot (field), then draws it on every frame (draw). The cards are flat pictures in 3D: each has a place
(x, y, z), a slow turn and tilt, and the camera moves forward through them, so they grow, spread outwards and
dim with distance. Cards further away than the person (`depth`) pass behind them: the person is cut out
(render.People) and put back over those. The cards in front keep out of the person's face most of the time.
"""
from __future__ import annotations

import math
from pathlib import Path

import cv2
import numpy as np

FOCAL = 0.9          # focal length as a share of the frame's width
NEAR, FAR = 1.0, 6.5  # cards fade out before they reach the lens (the nearest is about a fifth of the frame wide)
CARD_W = 0.26        # a card's width in scene units (at depth 1 it is about a quarter of the frame)
SPEED = 1.1          # scene units per second the camera moves forward
EXIT = 0.18          # the last share of the shot in which the cards rush past the camera
DEPTH = 1.7          # the person's distance: farther cards pass behind them
MAX_SIDE = 560       # pixels: the largest a card's picture is kept at


def load_cards(paths: list[str], max_side: int = MAX_SIDE) -> list[list[np.ndarray]]:
    """Each picture as a small pyramid (full, half, quarter, eighth) of RGB arrays, so a far card is drawn from a
    small copy and doesn't shimmer. Pictures that can't be read are left out."""
    out = []
    for p in paths:
        im = cv2.imread(str(p)) if p and Path(str(p)).exists() else None
        if im is None:
            continue
        im = cv2.cvtColor(im, cv2.COLOR_BGR2RGB)
        h, w = im.shape[:2]
        ar = w / max(1, h)
        if ar > 1.8 or ar < 0.55:   # very long panoramas or strips: cut to a print-like shape
            tw, th = (int(h * 1.6), h) if ar > 1.8 else (w, int(w / 0.75))
            y, x = (h - th) // 2, (w - tw) // 2
            im = im[max(0, y):max(0, y) + th, max(0, x):max(0, x) + tw]
            h, w = im.shape[:2]
        s = min(1.0, max_side / max(h, w))
        if s < 1.0:
            im = cv2.resize(im, (max(2, int(w * s)), max(2, int(h * s))), interpolation=cv2.INTER_AREA)
        pyr = [np.ascontiguousarray(im)]
        while min(pyr[-1].shape[:2]) > 24 and len(pyr) < 5:
            pyr.append(cv2.pyrDown(pyr[-1]))
        out.append(pyr)
    return out


def field(n_pics: int, count: int, dur: float, seed: int = 0, speed: float = SPEED,
          face: tuple[float, float] | None = (0.5, 0.4), aspect: float = 16 / 9, exit: bool = True,
          depth: float = DEPTH) -> list[dict]:
    """The cards' places: count cards spread through the depth the camera will travel in dur seconds, so the
    cloud stays full from the first frame to the last. face (0..1 in the frame) is kept clear by most of the cards
    that come in front of the person."""
    if n_pics <= 0 or count <= 0:
        return []
    rng = np.random.default_rng(seed)
    travel = speed * dur * (1.0 + (1.6 if exit else 0.0) * EXIT)
    half_h = 0.5 / aspect   # the frame's half height in the same units as its half width (0.5)
    cards = []
    for k in range(count):
        z0 = NEAR + 0.1 + rng.random() * (FAR - NEAR + travel)
        # on screen at a typical depth: spread over the whole frame, a little wider than it
        sx, sy = (rng.random() - 0.5) * 1.5, (rng.random() - 0.5) * 2.4 * half_h
        x, y = sx * 2.2 / FOCAL, sy * 2.2 / FOCAL
        if face is not None and rng.random() < 0.75:
            # a card that will pass the person's depth over their face slides out to the side of it (nearer
            # cards spread further out from the middle, so clear there is clear in front too)
            fx, fy = (face[0] - 0.5) * depth / FOCAL, (face[1] - 0.5) * depth / (FOCAL * aspect)
            rx, ry = 0.17 * depth / FOCAL, 0.2 * depth / (FOCAL * aspect)   # the face and a margin, on screen
            dx, dy = x - fx, y - fy
            r = math.hypot(dx / rx, dy / ry)
            if r < 1.0:
                a = math.atan2(dy, dx) if r > 1e-3 else rng.random() * math.tau
                x, y = fx + math.cos(a) * rx * 1.05, fy + math.sin(a) * ry * 1.05
        cards.append({"pic": int(rng.integers(n_pics)), "x": x, "y": y, "z0": z0,
                      "yaw": float(rng.uniform(-0.55, 0.55)), "roll": float(rng.uniform(-0.12, 0.12)),
                      "spin": float(rng.uniform(-0.12, 0.12)), "size": float(rng.uniform(0.75, 1.25))})
    return cards


def _travel(t: float, dur: float, speed: float, exit: bool) -> float:
    """How far the camera has moved forward at t: steady, then (exit) faster and faster so every card flies past."""
    d = speed * t
    if exit and dur > 0:
        q = max(0.0, (t / dur - (1 - EXIT)) / EXIT)
        d += speed * dur * EXIT * 1.6 * q ** 3 * 2.2
    return d


def _corners(c: dict, pic_ar: float, t: float, z: float) -> np.ndarray | None:
    """The card's four corners in 3D (x right, y down, z away), turned by its yaw and roll."""
    w = CARD_W * c["size"]
    h = w / pic_ar
    loc = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0], [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], np.float64)
    yaw = c["yaw"] + c["spin"] * t
    cy, sy = math.cos(yaw), math.sin(yaw)
    cr, sr = math.cos(c["roll"]), math.sin(c["roll"])
    rz = np.array([[cr, -sr, 0], [sr, cr, 0], [0, 0, 1]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    p = loc @ rz.T @ ry.T + np.array([c["x"], c["y"], z])
    if p[:, 2].min() < 0.06:
        return None
    return p


def draw(frame: np.ndarray, cards: list[dict], pics: list[list[np.ndarray]], t: float, dur: float,
         mask: np.ndarray | None = None, speed: float = SPEED, depth: float = DEPTH, exit: bool = True,
         person: np.ndarray | None = None) -> np.ndarray:
    """The swarm on one frame at t seconds into its shot. mask: the person (0..1, the frame's size, or None);
    person: the picture they're cut from (the shot itself, before anything else was drawn on it)."""
    if not cards or not pics:
        return frame
    h, w = frame.shape[:2]
    f = FOCAL * w
    d = _travel(t, dur, speed, exit)
    live = []
    for c in cards:
        z = c["z0"] - d
        if NEAR - 0.45 < z < FAR:
            live.append((z, c))
    if not live:
        return frame
    live.sort(key=lambda zc: -zc[0])   # far first
    out = frame.astype(np.float32)
    put_back = mask is not None and person is not None
    if put_back:
        m3 = np.clip(mask, 0, 1).astype(np.float32)[..., None]
        src = person.astype(np.float32)
    back_done = not put_back
    for z, c in live:
        if not back_done and z < depth:
            out = out * (1 - m3) + src * m3   # the person in front of every card behind them
            back_done = True
        pyr = pics[c["pic"] % len(pics)]
        ph, pw = pyr[0].shape[:2]
        p3 = _corners(c, pw / ph, t, z)
        if p3 is None:
            continue
        pts = np.stack([w / 2 + f * p3[:, 0] / p3[:, 2], h / 2 + f * p3[:, 1] / p3[:, 2]], 1).astype(np.float32)
        x0, y0 = np.floor(pts.min(0)).astype(int)
        x1, y1 = np.ceil(pts.max(0)).astype(int)
        if x1 <= 0 or y1 <= 0 or x0 >= w or y0 >= h or x1 - x0 < 3 or y1 - y0 < 3:
            continue
        if (x1 - x0) * (y1 - y0) > 9 * w * h:
            continue   # all but on the lens
        span = max(x1 - x0, y1 - y0)
        lvl = 0
        while lvl + 1 < len(pyr) and max(pyr[lvl + 1].shape[:2]) >= 1.3 * span:
            lvl += 1
        pic = pyr[lvl]
        sh, sw = pic.shape[:2]
        bx0, by0, bx1, by1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        dst = pts - np.array([bx0, by0], np.float32)
        src_pts = np.array([[0, 0], [sw - 1, 0], [sw - 1, sh - 1], [0, sh - 1]], np.float32)
        M = cv2.getPerspectiveTransform(src_pts, dst)
        size = (bx1 - bx0, by1 - by0)
        card = cv2.warpPerspective(pic, M, size, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        a = cv2.warpPerspective(np.ones((sh, sw), np.float32), M, size, flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_CONSTANT)
        # fade in from the distance and out as it reaches the lens; far cards sit dim in the dark
        fade = min(1.0, (FAR - z) / 1.2) * min(1.0, max(0.0, (z - NEAR + 0.45) / 0.55))
        light = 1.0 - 0.45 * min(1.0, max(0.0, (z - 1.0) / (FAR - 1.0)))
        a = a * fade
        roi = out[by0:by1, bx0:bx1]
        # a soft shadow down and to the right, so the cards float off the picture
        off = max(2, int(0.012 * (x1 - x0)))
        sa = cv2.GaussianBlur(a, (0, 0), max(1.0, off)) * 0.45
        sa = np.roll(np.roll(sa, off, 0), off, 1)
        roi *= (1 - sa)[..., None]
        a3 = a[..., None]
        roi[:] = roi * (1 - a3) + card.astype(np.float32) * light * a3
    if not back_done:
        out = out * (1 - m3) + src * m3
    return np.clip(out, 0, 255).astype(np.uint8)


class Swarms:
    """Each shot's swarm (its pictures and card places), made the first time the shot is drawn."""

    def __init__(self):
        self.state: dict = {}

    def draw(self, frame: np.ndarray, i: int, seg: dict, t: float, people=None, n: int = 0) -> np.ndarray:
        """The swarm of shot i on its frame t seconds in. people (render.People): cards behind the person pass
        behind them; None draws every card over the picture (mid-transition, or nobody in the shot)."""
        sw = seg.get("swarm") or {}
        dur = float(seg.get("dur") or 1.0)
        st = self.state.get(i)
        if st is None:
            pics = load_cards(list(sw.get("cards") or []))
            h, w = frame.shape[:2]
            face = sw.get("face")
            cards = field(len(pics), int(sw.get("count", 110)), dur, int(sw.get("seed", 0)),
                          float(sw.get("speed", SPEED)), (float(face[0]), float(face[1])) if face else None,
                          w / h, bool(sw.get("exit", True)), float(sw.get("depth", DEPTH)))
            st = self.state[i] = (pics, cards)
        pics, cards = st
        mask = people.follow(i, frame, n) if people is not None else None
        if mask is not None and mask.shape[:2] != frame.shape[:2]:
            mask = cv2.resize(mask, (frame.shape[1], frame.shape[0]), interpolation=cv2.INTER_LINEAR)
        return draw(frame, cards, pics, t, dur, mask, float(sw.get("speed", SPEED)), float(sw.get("depth", DEPTH)),
                    bool(sw.get("exit", True)), person=frame if mask is not None else None)


# ---------------------------------------------------------------- the stamp
# A small mark held still in one place over the whole reel (the year of a year recap), drawn on every frame
# after the picture and before the titles. Plan `stamp` {text, size (px at 1080 wide), x, y (centre, 0..1),
# color, alpha}.
_STAMPS: dict = {}


def stamp_sprite(cfg: dict, w: int, h: int) -> tuple[np.ndarray, int, int] | None:
    """(RGBA sprite, x, y) of the stamp on a w x h frame, cached."""
    text = str(cfg.get("text") or "").strip()
    if not text:
        return None
    key = (text, w, h, repr(sorted((k, str(v)) for k, v in cfg.items())))
    if key in _STAMPS:
        return _STAMPS[key]
    from PIL import Image, ImageDraw
    from .typo import font as load_font
    size = max(10, int(round(float(cfg.get("size", 30)) * min(w, h) / 1080)))
    font = load_font(str(cfg.get("font") or "montserrat"), size)
    box = ImageDraw.Draw(Image.new("L", (1, 1))).textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    pad = max(2, size // 4)
    im = Image.new("RGBA", (tw + 2 * pad, th + 2 * pad), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    col = cfg.get("color") or "#ffffff"
    col = tuple(int(col.lstrip("#")[k:k + 2], 16) for k in (0, 2, 4)) if isinstance(col, str) else tuple(col[:3])
    d.text((pad - box[0] + 1, pad - box[1] + 1), text, font=font, fill=(0, 0, 0, 110))   # a faint shadow
    d.text((pad - box[0], pad - box[1]), text, font=font, fill=(*col, 255))
    arr = np.asarray(im).copy()
    arr[..., 3] = (arr[..., 3].astype(np.float32) * max(0.0, min(1.0, float(cfg.get("alpha", 0.92))))).astype(np.uint8)
    x = int(round(float(cfg.get("x", 0.5)) * w - arr.shape[1] / 2))
    y = int(round(float(cfg.get("y", 0.5)) * h - arr.shape[0] / 2))
    out = (arr, max(0, min(w - arr.shape[1], x)), max(0, min(h - arr.shape[0], y)))
    if len(_STAMPS) > 16:
        _STAMPS.clear()
    _STAMPS[key] = out
    return out


def draw_stamp(frame: np.ndarray, cfg: dict) -> np.ndarray:
    sp = stamp_sprite(cfg or {}, frame.shape[1], frame.shape[0])
    if sp is None:
        return frame
    arr, x, y = sp
    hh, ww = arr.shape[:2]
    out = frame if frame.flags.writeable else frame.copy()
    a = arr[..., 3:4].astype(np.float32) / 255.0
    roi = out[y:y + hh, x:x + ww].astype(np.float32)
    out[y:y + hh, x:x + ww] = (roi * (1 - a) + arr[..., :3].astype(np.float32) * a).astype(np.uint8)
    return out
