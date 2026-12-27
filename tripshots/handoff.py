"""A reel taken apart for another editor: clips that can still be cut, moved and coloured, words that can still be typed.

`build` turns a plan into a neutral timeline and the media files it needs. Each shot becomes its own clip with the
whole picture (nothing cropped away) and spare footage at both ends; the crop, pan, zoom and beat bumps become
position and scale keyframes; transitions, words, sound effects, ambience and the song stay separate. What no other
editor can rebuild (split screens, drawn scenes, cut-out effects...) is rendered as that slot's finished clip, and
`notes` says so in plain words. capcut.py writes the timeline as a CapCut project; edits.py adds the clips to the
package for Instagram's Edits.
"""
from __future__ import annotations

import copy
import math
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from .config import CANVAS, OUT_FPS
from .util import ReelError, ffmpeg_base, ffprobe, log, run, sound_map, sound_track

HANDLE = 1.0          # spare seconds kept at each end of a clip
MAX_SIDE = 3840       # the largest side of a clip handed over
ROOM = 1.3            # a clip keeps this much more picture than the frame needs, for zooming in later

# what is drawn into a slot from cut-outs, other pictures or effects of our own: that slot goes over as a finished clip
BAKED = {
    "scene": "a drawn scene", "panel": "a split screen", "page": "a page layout", "backdrop": "a backdrop swap",
    "isolate": "a colour pop or spotlight", "clones": "a clone trail", "effect": "a video effect",
    "zoompunch": "a flash zoom", "swarm": "a memory swarm", "pose": "a freeze-frame intro",
    "roll": "a camera roll opening", "mosaic": "a photo wall", "silhouette": "a silhouette flash",
    "colour_in": "a colour bloom",
}


def baked_why(plan: dict, seg: dict) -> str | None:
    """Why a slot can only be handed over as a finished clip, or None when it can stay editable."""
    for key, why in BAKED.items():
        if seg.get(key) and (key != "page" or plan.get("page")):
            return why
    if seg.get("layout") == "popout":
        return "a pop-out photo"
    fz = plan.get("freeze") or {}
    if fz and float(fz.get("dur") or 0) > 0:
        a, b = float(seg["out_start"]), float(seg["out_start"]) + float(seg["dur"])
        if float(fz.get("t", -1)) < b and float(fz.get("t", -1)) + float(fz["dur"]) > a:
            return "a freeze-frame on the beat"
    return None


# ================================================================== where the picture sits
def _place(x0: float, y0: float, k: float) -> np.ndarray:
    """The picture's window at (x0, y0), k frame pixels per picture pixel."""
    return np.array([[k, 0, -x0 * k], [0, k, -y0 * k], [0, 0, 1]], np.float64)


def _about_centre(w: float, h: float, scale: float, angle: float, tx: float = 0.0, ty: float = 0.0) -> np.ndarray:
    m = np.vstack([cv2.getRotationMatrix2D((w / 2, h / 2), angle, scale), [0, 0, 1]])
    m[0, 2] += tx
    m[1, 2] += ty
    return m


def video_window(e: dict, length: float, size: tuple[int, int]):
    """t -> matrix from the source picture to the frame, as render._video_layout crops it."""
    from .framing import PAN_SPEED
    from .motion import ease
    OW, OH = size
    w, h = float(e["src_w"]), float(e["src_h"])
    lay = e.get("layout")
    if lay == "blur_fill":
        k = OW / w
        return lambda t: _place(0, (h - OH / k) / 2, k)
    k = max(OW / w, OH / h)
    sw, sh = w * k, h * k
    excess = max(0.0, sw - OW)
    y = (sh - OH) / 2
    if excess <= 4 and sh - OH > 4 and (e.get("subject") or {}).get("cy") is not None:
        y = max(0.0, min(sh - OH, float(e["subject"]["cy"]) * sh - OH / 2))

    def clip(x):
        return max(0.0, min(excess, x))
    x_at = lambda t: excess / 2  # noqa: E731
    if lay == "pan" and excess > 4:
        a = float(e.get("pan_from", 0.15)) * sw - OW / 2
        b = float(e.get("pan_to", 0.85)) * sw - OW / 2
        half = min(abs(b - a) / 2, float(e.get("pan_speed", PAN_SPEED)) * sw * length / 2)
        a, b = (a + b) / 2 - half, (a + b) / 2 + half
        if e.get("pan_reverse"):
            a, b = b, a
        x0, x1 = clip(a), clip(b)
        x_at = lambda t: x0 + (x1 - x0) * ease(e.get("ease") or "sine", t / max(1e-6, length))  # noqa: E731
    elif lay == "crop" and excess > 4:
        pts = e.get("_track_pts")
        if pts:
            ts, xs = [p[0] for p in pts], [clip(p[1] * sw - OW / 2) for p in pts]
            x_at = lambda t: float(np.interp(t, ts, xs))  # noqa: E731
        else:
            x = clip(float(e.get("subject_x", 0.5)) * sw - OW / 2)
            x_at = lambda t: x  # noqa: E731
    return lambda t: _place(x_at(t) / k, y / k, k)


def _framed(e: dict, length: float, size: tuple[int, int]) -> dict:
    """The clip's framing as the render places it (people kept whole, a moving subject followed)."""
    from . import compose
    speed = float(e.get("speed", 1.0) or 1.0)
    e = compose.apply(e, length * speed, size)
    if e.get("track") and e.get("layout") == "crop" and not e.get("_framed"):
        from .framing import track_x
        try:
            e = {**e, "_track_pts": track_x(e["src"], e["in"], length * speed, {**e, "speed": speed},
                                            float(e.get("subject_x", 0.5)))}
        except Exception:
            pass
    return e


def moves(plan: dict, e: dict, media: tuple[int, int], n: int) -> list[dict]:
    """Where a shot's picture sits on each of its n frames: {t, x, y (its centre, frame pixels), k (frame pixels per
    media pixel), rot (degrees clockwise)}. The crop, pan or Ken Burns, then the keyframes, then the beat motion."""
    from .motion import keyframe_at, shot_motion
    from .render import photo_windows
    W, H = CANVAS.size
    band = int((plan.get("frame") or {}).get("band") or 0)
    band = band if 0 < band < H else H
    size, top = (W, band), (H - band) / 2
    length = n / OUT_FPS
    if e["kind"] == "video":
        sw, sh = float(e["src_w"]), float(e["src_h"])
        at = video_window(e, length, size)
        base = [at(i / OUT_FPS) for i in range(n)]
    else:
        sw, sh = media
        wins, rots, _ = photo_windows(e, sw, sh, n, length, float(plan.get("photo_zoom", 1.12)), size)
        base = []
        for (x0, y0, x1, y1), rot in zip(wins, rots):
            m = _place(x0, y0, size[0] / (x1 - x0))
            if rot:
                r = math.radians(rot)
                cover = abs(math.cos(r)) + abs(math.sin(r)) * max(size[0] / size[1], size[1] / size[0])
                m = _about_centre(*size, cover, rot) @ m
            base.append(m)
    beats = [float(b) for b in plan.get("beats") or []]
    mcfg = plan.get("motion") or {}
    out = []
    for i, m in enumerate(base):
        m = np.array([[1, 0, 0], [0, 1, top], [0, 0, 1.0]]) @ m
        if e.get("keys"):
            z, x, y = keyframe_at(e["keys"], i / OUT_FPS)
            z = max(1.0, z)
            lim = 0.5 - 0.5 / z
            x, y = max(-lim, min(lim, x - 0.5)), max(-lim, min(lim, y - 0.5))
            m = _about_centre(W, H, z, 0.0, -x * W * z, -y * H * z) @ m
        sc, ang, tx, ty = shot_motion(float(e["out_start"]) + i / OUT_FPS, e, beats, mcfg)
        m = _about_centre(W, H, sc, ang, tx, ty) @ m
        cx, cy, _ = m @ np.array([sw / 2, sh / 2, 1.0])
        out.append({"t": i / OUT_FPS, "x": float(cx), "y": float(cy),
                    "k": float(math.hypot(m[0, 0], m[1, 0])) * sw / media[0],
                    "rot": float(math.degrees(math.atan2(m[1, 0], m[0, 0])))})
    return out


def simplify(frames: list[dict], tol: float = 4.0) -> list[dict]:
    """The fewest keyframes that keep the picture within about `tol` pixels of every frame's place (straight lines
    in between), so the move can be edited by hand. One entry = the picture doesn't move."""
    if not frames:
        return []
    k0 = max(1e-9, frames[0]["k"])
    v = np.array([[f["x"], f["y"], f["k"] / k0 * CANVAS.w / 2, f["rot"] * 10] for f in frames])
    if float(np.abs(v - v[0]).max()) <= tol / 2:
        return [frames[0]]
    keep = {0, len(frames) - 1}
    todo = [(0, len(frames) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        u = np.linspace(0, 1, b - a + 1)[1:-1, None]
        off = np.abs(v[a + 1:b] - (v[a] + (v[b] - v[a]) * u)).max(axis=1)
        i = int(off.argmax())
        if off[i] > tol:
            i += a + 1
            keep.add(i)
            todo += [(a, i), (i, b)]
    return [frames[i] for i in sorted(keep)]


# ================================================================== the media
def _media_size(sw: float, sh: float, frame: tuple[int, int]) -> tuple[int, int]:
    k = min(1.0, max(frame[0] / sw, frame[1] / sh) * ROOM, MAX_SIDE / max(sw, sh))
    return max(2, int(round(sw * k / 2)) * 2), max(2, int(round(sh * k / 2)) * 2)


def _colour(plan: dict, graded: bool) -> dict:
    """The colour settings for handed-over media: no grain or vignette (they belong to the finished frame, and would
    move with the picture)."""
    if not graded:
        return {}
    g = {k: v for k, v in (plan.get("grade") or {}).items() if k not in ("grain", "vignette")}
    c = {k: v for k, v in (plan.get("color") or {}).items() if k not in ("grain", "vignette")}
    return {**c, "grade": g}


def _painted(e: dict) -> list[dict]:
    """The shot's secondary grading that belongs to its picture. Darker edges belong to the frame (see _shade)."""
    return [x for x in e.get("layers") or [] if x.get("region") != "edges" and x.get("on") is not False]


def _shade(plan: dict, e: dict, out: Path) -> bool:
    """The darker edges of a shot (its `edges` layer, the look's vignette) as black that lets the picture through."""
    from . import nodes
    W, H = CANVAS.size
    flat = np.full((H, W, 3), 128, np.uint8)
    im = flat
    edges = [x for x in e.get("layers") or [] if x.get("region") == "edges" and x.get("on") is not False]
    if edges:
        im = np.asarray(nodes.apply(flat, edges, nodes.Masks({**e, "layers": edges}, (W, H)), still=True))
    if (plan.get("grade") or {}).get("vignette") or (plan.get("color") or {}).get("vignette"):
        out.with_suffix(".in.png").unlink(missing_ok=True)
        Image.fromarray(np.ascontiguousarray(im)).save(out.with_suffix(".in.png"))
        run(ffmpeg_base() + ["-i", str(out.with_suffix(".in.png")), "-vf", "vignette=angle=PI/5", "-frames:v", "1",
                             str(out)])
        out.with_suffix(".in.png").unlink()
        im = np.asarray(Image.open(out).convert("RGB"))
    a = np.clip(1 - im.astype(np.float32).mean(axis=2) / 128, 0, 1)
    if float(a.max()) < 0.02:
        out.unlink(missing_ok=True)
        return False
    Image.fromarray(np.dstack([np.zeros_like(im), (a * 255).round().astype(np.uint8)]), "RGBA").save(out)
    return True


def _shades(plan: dict, folder: Path) -> list[dict]:
    """The darker edges over each run of shots that share them."""
    W, H = CANVAS.size
    out, made = [], {}
    for s in plan["segments"]:
        if baked_why(plan, s):
            continue  # already in its picture
        key = repr([x for x in s.get("layers") or [] if x.get("region") == "edges"])
        if key not in made:
            f = folder / f"dark-edges-{len(made) + 1}.png"
            made[key] = f if _shade(plan, s, f) else None
        if made[key] is None:
            continue
        a, d = float(s["out_start"]), float(s["dur"])
        if out and out[-1]["file"] == made[key] and abs(out[-1]["start"] + out[-1]["dur"] - a) < 0.01:
            out[-1]["dur"] += d
        else:
            out.append({"name": "dark edges", "file": made[key], "kind": "photo", "start": a, "dur": d, "w": W, "h": H,
                        "x": W / 2, "y": H / 2, "k": 1.0})
    return out


def _source_seconds(src: str) -> float:
    try:
        return float((ffprobe(src).get("format") or {}).get("duration") or 0)
    except (ReelError, ValueError):
        return 0.0


def _with_sound(clip: Path, src: str, start: float, length: float) -> bool:
    """Put the source's own sound under a clip (it arrives turned down). False when it has none."""
    try:
        track = sound_track(src)
    except ReelError:
        track = None
    if track is None:
        return False
    tmp = clip.with_name(clip.stem + ".snd.mp4")
    try:
        run(ffmpeg_base() + ["-i", str(clip), "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", src,
                             "-map", "0:v", "-map", f"1:{track}", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                             "-ac", "2", "-movflags", "+faststart", str(tmp)])
    except ReelError:
        tmp.unlink(missing_ok=True)
        return False
    tmp.replace(clip)
    return True


def _paint_layers(clip: Path, seg: dict, size: tuple[int, int], rate: float) -> None:
    """The shot's secondary grading (sky, subject...) painted into its clip."""
    from . import encode, nodes
    layers = _painted(seg)
    masks = nodes.Masks({**seg, "layers": layers}, size)
    w, h = size
    tmp = clip.with_name(clip.stem + ".lay.mp4")
    rd = subprocess.Popen(ffmpeg_base() + ["-i", str(clip), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    wr = subprocess.Popen(ffmpeg_base() + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{rate:g}",
                                           "-i", "-", *encode.args("segment"), "-r", f"{rate:g}", str(tmp)],
                          stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while len(b := rd.stdout.read(w * h * 3)) == w * h * 3:
            fr = nodes.apply(np.frombuffer(b, np.uint8).reshape(h, w, 3), layers, masks)
            wr.stdin.write(np.ascontiguousarray(fr).tobytes())
        wr.stdin.close()
    except BrokenPipeError:
        pass
    finally:
        rd.stdout.close()
        rd.wait()
    err = wr.stderr.read().decode(errors="ignore")
    if wr.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise ReelError(f"colour layers failed: {err[-300:]}")
    tmp.replace(clip)


def _paint_still(seg: dict, f: Path, size: tuple[int, int]) -> None:
    from . import nodes
    layers = _painted(seg)
    if layers:
        fr = np.ascontiguousarray(np.asarray(Image.open(f).convert("RGB")))
        Image.fromarray(nodes.apply(fr, layers, nodes.Masks({**seg, "layers": layers}, size), still=True)
                        ).save(f, quality=95, subsampling=0)


def _photo(plan: dict, e: dict, out: Path, graded: bool) -> tuple[int, int]:
    from .fx import color_chain, seg_color
    with Image.open(e["still"]) as im:
        im = im.convert("RGB")
        W, H = _media_size(*im.size, CANVAS.size)
        im = im.resize((W, H), Image.Resampling.LANCZOS)
        chain = color_chain(seg_color(_colour(plan, graded), e if graded else {})) if graded else []
        im.save(out, quality=95, subsampling=0)
    if chain:
        tmp = out.with_name(out.stem + ".tmp.jpg")
        run(ffmpeg_base() + ["-i", str(out), "-vf", ",".join(chain), "-frames:v", "1", "-q:v", "2", str(tmp)])
        tmp.replace(out)
    if graded:
        _paint_still(e, out, (W, H))
    return W, H


def _shot(plan: dict, e: dict, n: int, folder: Path, name: str, graded: bool, handle: float) -> dict:
    """One shot as an editable clip: its media file and how it sits on the timeline."""
    from . import retime
    from .render import render_retimed_seg, render_video_seg
    length = n / OUT_FPS
    clip = {"kind": "photo", "in": 0.0, "speed": 1.0, "audio": False, "fill": None}
    if e["kind"] != "video":
        f = folder / f"{name}.jpg"
        size = _photo(plan, e, f, graded)
        clip.update(file=f, w=size[0], h=size[1], media_dur=None)
        clip["keys"] = simplify(moves(plan, e, size, n))
        return clip

    W, H = CANVAS.size
    band = int((plan.get("frame") or {}).get("band") or 0)
    frame = (W, band if 0 < band < H else H)
    size = _media_size(float(e["src_w"]), float(e["src_h"]), frame)
    colour = _colour(plan, graded)
    f = folder / f"{name}.mp4"
    speed = float(e.get("speed", 1.0) or 1.0)
    # the whole picture, placed by the editor: nothing here may crop it or follow anyone
    whole = {**e, "layout": "whole", "track": False, "frame_by": "hand", "smooth": "off"}
    if not graded:
        whole = {k: v for k, v in whole.items() if k not in ("lut", "adjust")}
    rate = float(min(60.0, max(24.0, float(e.get("fps") or OUT_FPS))))
    if e.get("freeze"):   # one frame held: a still
        tmp = folder / f"{name}.tmp.mp4"
        render_video_seg({**whole, "speed": 1.0}, 0.2, colour, tmp, size=size)
        f = folder / f"{name}.jpg"
        run(ffmpeg_base() + ["-i", str(tmp), "-frames:v", "1", "-q:v", "2", str(f)])
        tmp.unlink(missing_ok=True)
        if graded:
            _paint_still(e, f, size)
        clip.update(file=f, media_dur=None)
    elif e.get("ramp"):   # the changing speed is in the clip
        render_retimed_seg({**whole, "smooth": e.get("smooth", "flow")}, length, colour, f, size=size)
        if graded and _painted(e):
            _paint_layers(f, e, size, OUT_FPS)
        clip.update(kind="video", file=f, media_dur=length, note=f"its {retime.describe(e, short=True)} is in the clip")
    else:
        need = length * speed
        start = float(e.get("in", 0.0))
        if e.get("reverse"):   # exactly the window, already backwards
            head = tail = 0.0
        else:
            head = min(handle, start)
            tail = max(0.0, min(handle, _source_seconds(e["src"]) - start - need))
        total = head + need + tail
        render_video_seg({**whole, "speed": 1.0, "in": start - head}, total, colour, f, size=size, rate=rate)
        if graded and _painted(e):
            _paint_layers(f, e, size, rate)
        clip.update(kind="video", file=f, media_dur=total, speed=speed)
        clip["in"] = head
        if e.get("reverse"):
            clip["note"] = "it plays backwards, already in the clip"
        else:
            clip["audio"] = _with_sound(f, e["src"], start - head, total)
    clip.update(w=size[0], h=size[1])
    if e.get("layout") == "blur_fill":
        clip["fill"] = "blur"
    clip["keys"] = simplify(moves(plan, _framed(e, length, frame), size, n))
    return clip


def _finished(plan: dict, e: dict, n: int, folder: Path, name: str, work: Path) -> dict:
    """One slot as TripShots renders it, without words, transitions or sound."""
    from .render import render
    s0 = float(e["out_start"])
    seg = {**copy.deepcopy(e), "out_start": 0.0, "idx": 0, "trans_out": None, "incam_out": None, "black_tail": 0}
    one = {k: v for k, v in plan.items() if k not in ("pips", "stamp", "grid", "loop", "freeze", "fade_out_video")}
    one.update(segments=[seg], overlays=[], music={}, duration=n / OUT_FPS, sound={"sfx": "off", "ambience": "off"},
               beats=[float(b) - s0 for b in plan.get("beats") or []])
    if plan.get("freeze"):
        one["freeze"] = {**plan["freeze"], "t": float(plan["freeze"].get("t", 0)) - s0}
    f = folder / f"{name}.mp4"
    with tempfile.TemporaryDirectory(dir=folder) as d:
        made = render(one, Path(d) / "slot.mp4", work, workers=1)
        run(ffmpeg_base() + ["-i", str(made), "-map", "0:v", "-c:v", "copy", "-an", "-movflags", "+faststart", str(f)])
    return {"kind": "video", "file": f, "w": CANVAS.w, "h": CANVAS.h, "media_dur": n / OUT_FPS, "in": 0.0,
            "speed": 1.0, "audio": False, "fill": None,
            "keys": [{"t": 0.0, "x": CANVAS.w / 2, "y": CANVAS.h / 2, "k": 1.0, "rot": 0.0}]}


# ================================================================== laid over the picture
def _see_through(draw, out: Path) -> bool:
    """What `draw(frame)` adds to any picture, as a transparent PNG the size of the frame."""
    W, H = CANVAS.size
    b = draw(np.zeros((H, W, 3), np.uint8)).astype(np.float32)
    w = draw(np.full((H, W, 3), 255, np.uint8)).astype(np.float32)
    a = np.clip(1 - (w - b).mean(axis=2) / 255, 0, 1)
    if float(a.max()) < 0.02:
        return False
    rgb = np.where(a[..., None] > 0.02, b / np.maximum(a[..., None], 0.02), 0)
    Image.fromarray(np.dstack([np.clip(rgb, 0, 255), a * 255]).astype(np.uint8), "RGBA").save(out)
    return True


def _overlays(plan: dict, folder: Path, work: Path, notes: list[str]) -> list[dict]:
    """Pictures over the reel: pictures in picture, the route map, the grid, the stamp, letterbox bars, black frames."""
    from .render import pip_box, pip_file
    W, H = CANVAS.size
    total = float(plan["duration"])
    out: list[dict] = []

    def whole(name, f, start=0.0, dur=total, kind="photo"):
        out.append({"name": name, "file": f, "kind": kind, "start": start, "dur": dur, "w": W, "h": H,
                    "x": W / 2, "y": H / 2, "k": 1.0})
    if plan.get("grid"):
        from .motion import grid_overlay
        g = plan["grid"]
        if _see_through(lambda fr: grid_overlay(fr, int(g.get("cols", 8)), float(g.get("alpha", 0.3))), folder / "grid.png"):
            whole("grid", folder / "grid.png")
    if plan.get("stamp"):
        from .swarm import draw_stamp
        if _see_through(lambda fr: draw_stamp(fr, plan["stamp"]), folder / "stamp.png"):
            whole("stamp", folder / "stamp.png")
    band = int((plan.get("frame") or {}).get("band") or 0)
    if 0 < band < H:
        im = np.zeros((H, W, 4), np.uint8)
        bar = (H - band) // 2
        im[:bar, :, 3] = im[H - bar:, :, 3] = 255
        Image.fromarray(im, "RGBA").save(folder / "bars.png")
        whole("letterbox bars", folder / "bars.png")
    segs = plan["segments"]
    if any(int(s.get("black_tail") or 0) for s in segs[:-1]):
        Image.new("RGB", (W, H)).save(folder / "black.png")
        for s in segs[:-1]:
            if bt := int(s.get("black_tail") or 0):
                whole("black before the hit", folder / "black.png",
                      float(s["out_start"]) + float(s["dur"]) - bt / OUT_FPS, bt / OUT_FPS)
    colour = {**(plan.get("color") or {}), "grade": plan.get("grade")}
    for i, p in enumerate(plan.get("pips") or [], 1):
        try:
            src, n = pip_file(p, work, colour)
        except ReelError as e:
            notes.append(f"a picture in picture was left out ({str(e)[:80]})")
            continue
        f = folder / f"on-top-{i:02d}.mp4"
        shutil.copy2(src, f)
        x, y, w, h = pip_box(p)
        out.append({"name": f"on top {i}", "file": f, "kind": "video", "start": float(p.get("start", 0)),
                    "dur": n / OUT_FPS, "w": w, "h": h, "x": x + w / 2, "y": y + h / 2, "k": 1.0})
    if any(o.get("type") == "map" for o in plan.get("overlays") or []):
        from .routemap import MapLayer
        for i, it in enumerate(MapLayer(plan).items, 1):
            if not it["files"]:
                continue
            f = folder / f"route-map-{i:02d}.mov"
            w, h = Image.open(it["files"][0]).size
            lst = folder / f"map{i}.txt"
            lst.write_text("".join(f"file '{p}'\nduration {1 / OUT_FPS:.6f}\n" for p in it["files"]))
            # ProRes 4444: the see-through video format editors read
            run(ffmpeg_base() + ["-f", "concat", "-safe", "0", "-i", str(lst), "-r", str(OUT_FPS), "-c:v", "prores_ks",
                                 "-profile:v", "4444", "-pix_fmt", "yuva444p10le", str(f)])
            lst.unlink()
            out.append({"name": f"route map {i}", "file": f, "kind": "video", "start": it["start"],
                        "dur": min(len(it["files"]) / OUT_FPS, total - it["start"]), "w": w, "h": h,
                        "x": it["x"] + w / 2, "y": it["y"] + h / 2, "k": 1.0})
    for o in out:
        o["dur"] = min(o["dur"], total - o["start"])
    return [o for o in out if o["dur"] > 0]


# ================================================================== words
def _ink(el, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int]:
    """The colour of the letters inside a box: the middle of the fully opaque pixels drawn there."""
    got = []
    for sp in el.sprites:
        im = np.asarray(sp.img)
        h, w = im.shape[:2]
        a, b = max(0, int(y0 - sp.y)), min(h, int(y1 - sp.y))
        c, d = max(0, int(x0 - sp.x)), min(w, int(x1 - sp.x))
        if b > a and d > c:
            px = im[a:b, c:d].reshape(-1, 4)
            got.append(px[px[:, 3] > 0.97][:, :3])
    px = np.concatenate(got) if got else np.empty((0, 3))
    if not len(px):
        return 255, 255, 255
    lum = px.mean(axis=1)
    px = px[lum >= np.percentile(lum, 50)]   # a hard shadow is opaque too, and darker than light letters
    return tuple(int(round(float(v) * 255)) for v in np.median(px, axis=0))


def _font_file(name: str | None, folder: Path, done: dict) -> Path | None:
    """The font a line is set in as one file of its own, at its weight (other editors open a variable font at its
    default weight)."""
    from . import typo
    if name in done:
        return done[name]
    key = (name or "montserrat").lower() if (name or "montserrat").lower() in typo.FONTS else name
    weight = typo.FONTS[key][1] if key in typo.FONTS else None
    try:
        src = Path(str(typo.font(name, 40).path))
    except (OSError, AttributeError):
        return None
    folder.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9-]+", "-", key.replace("gf:", "")).strip("-") if key in typo.FONTS or \
        str(key).startswith("gf:") else src.stem
    out = folder / f"{stem}{src.suffix}"
    try:
        from fontTools.ttLib import TTFont
        from fontTools.varLib import instancer
        f = TTFont(str(src))
        if weight and "fvar" in f:
            axes = {a.axisTag: (weight if a.axisTag == "wght" else a.defaultValue) for a in f["fvar"].axes}
            f = instancer.instantiateVariableFont(f, axes)
            f.save(str(out))
        else:
            shutil.copyfile(src, out)
    except Exception:   # an unusual font: hand over the file as it is
        shutil.copyfile(src, out)
    done[name] = out
    return out


def _lines(el, spec: dict) -> list[list[dict]]:
    """A title's laid-out lines, grouped into pieces that can each be one text: lines in one face, size and colour
    stay together."""
    rows = []
    for l in el.lines:
        from . import typo
        fnt = typo.font(l.get("font"), int(l["size"]))
        tr = float(l.get("tracking") or 0)
        w = fnt.getlength(l["text"]) + tr * max(0, len(l["text"]) - 1)
        h = float(l.get("h") or l["size"] * 1.2)
        rows.append({**l, "w": w, "h": h, "tracking": tr, "color": _ink(el, l["x"], l["y"], l["x"] + w, l["y"] + h)})
    groups: list[list[dict]] = []
    for r in rows:
        p = groups[-1][-1] if groups else None
        same = p and all(r.get(k) == p.get(k) for k in ("font", "size", "role")) and \
            max(abs(a - b) for a, b in zip(r["color"], p["color"])) < 24 and abs(r["tracking"] - p["tracking"]) < 0.5 \
            and r["y"] > p["y"] and abs((r["x"] + r["w"] / 2) - (p["x"] + p["w"] / 2)) < 30
        if same:
            groups[-1].append(r)
        else:
            groups.append([r])
    return groups


def _texts(plan: dict, folder: Path, work: Path, as_image: bool, notes: list[str]):
    """(the reel's words as texts with a face, size, colour and place, the TextTrack they were laid out with)."""
    from .edits import _text_png
    from .render import TextTrack, still
    p = copy.deepcopy(plan)
    p["overlays"] = [o for o in p.get("overlays") or [] if o.get("type") != "map"]
    # a title behind the skyline can't be typed over in another editor: it comes to the front
    loc = p.setdefault("text", {}).setdefault("location", {}) if isinstance(p.get("text"), dict) or not p.get("text") \
        else {}
    if any(o["type"] == "location" for o in p["overlays"]) and str(loc.get("behind", "auto")) in ("auto", "on", "True", "true"):
        notes.append("place titles sit in front of the picture (TripShots can set them behind the skyline)")
    loc["behind"] = "off"
    tt = TextTrack(p, [float(b) for b in p.get("beats") or []], native=True, fx=False)
    segs = p["segments"]
    bare = {**p, "overlays": [], "pips": []}
    frames: dict[int, np.ndarray] = {}
    texts, fonts = [], {}
    with tempfile.TemporaryDirectory() as d:
        for spec in tt.specs:
            t = min(float(spec["start"]) + 0.001, float(p["duration"]) - 0.02)
            i = max(k for k, s in enumerate(segs) if float(s["out_start"]) <= t + 1e-6)
            if i not in frames:
                frames[i] = np.asarray(Image.open(still(bare, t, Path(d) / f"{i}.png")).convert("RGB"))
            tt.draw(frames[i], t, segs[i])
    fancy = False
    for k, spec in enumerate(tt.specs):
        el = tt.built.get(k)
        if el is None:
            continue
        start, dur = float(spec["start"]), min(float(spec["duration"]), float(p["duration"]) - float(spec["start"]))
        if dur <= 0:
            continue
        row = {"type": spec["type"], "start": start, "dur": dur, "group": k}
        style = spec.get("style") if isinstance(spec.get("style"), dict) else {}
        fancy = fancy or bool(style.get("look") or style.get("fill") == "picture")
        if as_image or not el.lines:
            folder.mkdir(parents=True, exist_ok=True)
            png = _text_png(el, folder / f"{len(texts) + 1:02d}-{spec['type']}.png")
            if png:
                f, box = png
                texts.append({**row, "text": spec.get("text"), "image": f, "w": round(box["w"] * CANVAS.w),
                              "h": round(box["h"] * CANVAS.h), "x": (box["x"] + box["w"] / 2) * CANVAS.w,
                              "y": (box["y"] + box["h"] / 2) * CANVAS.h})
            continue
        for g in _lines(el, spec):
            x0, x1 = min(l["x"] for l in g), max(l["x"] + l["w"] for l in g)
            y0, y1 = g[0]["y"], g[-1]["y"] + g[-1]["h"]
            texts.append({**row, "text": "\n".join(l["text"] for l in g), "size": float(g[0]["size"]),
                          "font": _font_file(g[0].get("font"), folder.parent / "fonts", fonts),
                          "color": g[0]["color"], "tracking": g[0]["tracking"], "x": (x0 + x1) / 2, "y": (y0 + y1) / 2,
                          "w": x1 - x0, "h": y1 - y0})
    if texts and not as_image:
        notes.append("words appear and leave without their TripShots animation: choose one in the editor")
        if fancy:
            notes.append("special lettering (neon, outline, letters filled with the picture) arrives as plain letters")
    return texts, tt


# ================================================================== sound
def _sounds(plan: dict, folder: Path, tt) -> list[dict]:
    from . import sound
    total = float(plan["duration"])
    out = []
    cfg = plan.get("sound") or {}
    for key, other, name in (("sfx", "ambience", "sound effects"), ("ambience", "sfx", "ambience")):
        if not cfg or str(cfg.get(key, "off")) == "off":
            continue
        try:
            res = sound.design(plan, sound.text_events_from(tt), {other: "off"})
        except Exception as e:  # sound design must never cost the export
            log(f"{name} skipped ({e})")
            continue
        if not (res["cues"] or res["ambience"]):
            continue
        f = folder / f"{name.replace(' ', '-')}.wav"
        sound.write_wav(f, res["stem"][: int(total * sound.SR)])
        out.append({"name": name, "file": f, "start": 0.0, "dur": total, "in": 0.0, "media_dur": total,
                    "gain": 1.0, "fade_in": 0.0, "fade_out": 0.0})
    m = plan.get("music") or {}
    if m.get("path") and Path(m["path"]).exists():   # the whole song, so it can be slid or carried on
        f = folder / "music.m4a"
        run(ffmpeg_base() + ["-i", m["path"], *sound_map(m["path"]), "-vn", "-c:a", "aac", "-b:a", "256k", str(f)])
        length = _source_seconds(str(f))
        start = float(m.get("start", 0))
        dur = min(total, max(0.0, length - start))
        if dur > 0:
            out.append({"name": m.get("label") or Path(m["path"]).stem, "file": f, "start": 0.0, "dur": dur,
                        "in": start, "media_dur": length, "gain": 10 ** (float(m.get("gain_db") or 0) / 20),
                        "fade_in": 0.05, "fade_out": float(m.get("fade_out", 0.8)), "music": True})
    return out


# ================================================================== all of it
def build(plan: dict, work: Path, folder: Path, colour: str = "graded", text_as: str = "text",
          handle: float = HANDLE, workers: int = 2, only_clips: bool = False) -> dict:
    """Write a reel's editable media into `folder` and return its timeline: {w, h, fps, duration, clips, overlays,
    texts, audio, notes}. `colour`: graded (the look is in the clips) | filmed (as filmed, log and HDR made normal).
    Times are seconds, places are frame pixels."""
    from .framing import use_plan
    from .render import _prepare_transitions
    if colour not in ("graded", "filmed"):
        raise ReelError("colour: graded or filmed")
    plan = copy.deepcopy(plan)
    use_plan(plan)
    _prepare_transitions(plan)
    segs = plan["segments"]
    if not segs:
        raise ReelError("plan has no segments")
    for s in segs:
        if not s.get("panel") and not s.get("scene") and not Path(str(s.get("still") or s.get("src") or "")).exists():
            raise ReelError(f"footage not found: {s.get('src')} (is its drive plugged in?)")
    shots = folder / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    edges = [int(round(float(s["out_start"]) * OUT_FPS)) for s in segs]
    edges.append(edges[-1] + int(round(float(segs[-1]["dur"]) * OUT_FPS)))

    def one(i: int) -> dict:
        s, n = segs[i], edges[i + 1] - edges[i]
        name = f"{i + 1:02d}-{re.sub(r'[^A-Za-z0-9_-]+', '-', str(s.get('shot_id') or 'shot'))}"
        why = baked_why(plan, s)
        c = _finished(plan, s, n, shots, name, work) if why else \
            _shot(plan, s, n, shots, name, colour == "graded", handle)
        half = float(s.get("trans_dur") or 0)
        return {**c, "slot": i + 1, "shot_id": s.get("shot_id"), "start": edges[i] / OUT_FPS, "dur": n / OUT_FPS,
                "source": Path(str(s.get("src") or "")).name or None, "baked": why, "what": s.get("note") or "",
                "transition": {"name": s["trans_out"], "dur": half, "params": s.get("trans_params") or {}}
                if s.get("trans_out") and i < len(segs) - 1 else None}
    log(f"preparing {len(segs)} clips...")
    todo_baked = [i for i, s in enumerate(segs) if baked_why(plan, s)]
    clips: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        rest = [i for i in range(len(segs)) if i not in todo_baked]
        for k, (i, c) in enumerate(zip(rest, ex.map(one, rest)), 1):
            clips[i] = c
            if k % 4 == 0 or k == len(rest):
                log(f"  {k}/{len(rest)}")
    for i in todo_baked:   # these use the whole compositor: one at a time
        clips[i] = one(i)
    use_plan(plan)
    rows = [clips[i] for i in range(len(segs))]
    for why in dict.fromkeys(c["baked"] for c in rows if c["baked"]):
        slots = [str(c["slot"]) for c in rows if c["baked"] == why]
        notes.append(f"shot{'s' * (len(slots) > 1)} {', '.join(slots)}: {why}, as a finished clip")
    for c in rows:
        if c.get("note"):
            notes.append(f"shot {c['slot']}: {c['note']}")
    lost = [name for name, on in (
        ("film grain", colour == "graded" and (plan.get("grade") or {}).get("grain")),
        ("the colour split on hits", any(s.get("rgb") for s in segs)),
        ("the beat bulge", (plan.get("motion") or {}).get("pulse")),
        ("depth in photos", any(s.get("parallax") for s in segs)),
        ("the dissolve back to the start", plan.get("loop")),
        ("the fade to black at the end", plan.get("fade_out_video"))) if on]
    if lost:
        notes.append("not carried over: " + ", ".join(lost))
    if (plan.get("frame") or {}).get("rotate"):
        notes.append("this reel is posted on its side: turn it when you export")
    tl = {"w": CANVAS.w, "h": CANVAS.h, "fps": OUT_FPS, "duration": edges[-1] / OUT_FPS, "colour": colour,
          "clips": rows, "overlays": [], "texts": [], "audio": [], "notes": notes}
    if not only_clips:
        tl["overlays"] = (_shades(plan, folder) if colour == "graded" else []) + _overlays(plan, folder, work, notes)
        tl["texts"], tt = _texts(plan, folder / "text", work, text_as == "image", notes)
        tl["audio"] = _sounds(plan, folder, tt)
    return tl
