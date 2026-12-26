"""Paired titles: one key word set huge, the rest of the line small and tight against it.

What the lettering of good travel reels has in common (measured on nine reels of one filmmaking couple, see
docs/look-and-motion.md#paired-fonts): two typefaces with clear contrast (a display face for the one word that
carries the line, a plain sans for the rest), the small words a quarter to a third of the big one's size and
almost touching it, stacked words resized to the same width, one colour for the whole reel, a hard shadow, and no
animation: words appear and go on a single frame, on the beat.

The pairs are text presets (typo.PRESETS) whose texts have `layout: paired`:
  magazine  a narrow, tall serif in capitals + a semibold sans
  classy    a formal script + a light, spaced-out sans in capitals
  playful   a soft, fat serif + a grotesque
"""
from __future__ import annotations

import re

import numpy as np

from .config import CANVAS, PAIRED_PRESETS

SMALL = 0.29          # the small words' font size next to the key word's
SMALL_MIN = 54        # px at 1080 wide: still reads on a phone
KEY_MIN = 110
GAP = 0.13            # space between the lines, of the key word's height
STACK_UNDER = 0.56    # a key of several words is stacked when one line would shrink it under this share of its size

# words that never carry a line
_PLAIN = set("""a an the this that these those my your our his her their its i we you he she it they me us them
and or but so then than as if of in on at to for from by with into onto over under up down out off through about
is are was were be been being am do does did done have has had will would can could should may might must
not no just only very too also when where what which who why how here there now still ever never every each
some any all both one's don't didn't can't won't it's i'm we're you're i've we've let's""".split())


def is_paired(text_cfg: dict | None) -> bool:
    return str((text_cfg or {}).get("preset") or "") in PAIRED_PRESETS


def _bare(w: str) -> str:
    return re.sub(r"^\W+|\W+$", "", w)


def key_span(text: str, key: str | None = None) -> tuple[int, int]:
    """(first, last + 1) of the words that carry the line. `key`: the words somebody chose (the AI that wrote the
    line, or the user), used when they are in the line. Otherwise a place before a comma, a number with what it
    counts, a name, else the longest word that isn't a filler, a later one winning a tie."""
    words = text.split()
    bare = [_bare(w).lower().replace("’", "'") for w in words]
    want = [_bare(w).lower().replace("’", "'") for w in str(key or "").split()]
    if want and all(want):
        for i in range(len(words) - len(want) + 1):
            if bare[i:i + len(want)] == want:
                return i, i + len(want)
    if len(words) <= 1:
        return 0, len(words)
    comma = next((i for i, w in enumerate(words[:-1]) if w.endswith(",")), None)
    if comma is not None and comma <= 2 and all(_bare(w)[:1].isupper() for w in words):
        return 0, comma + 1          # "Big Sur, California"
    if len(words) == 2 and not any(b in _PLAIN or b[:1].isdigit() for b in bare) and words[0][-1:] not in ".!?:":
        return 0, 2                  # "Golden hour": both, stacked
    ends = [i == 0 or words[i - 1][-1:] in ".!?:" for i in range(len(words))]   # a capital here says nothing
    best, span = -1.0, (0, len(words))
    i = 0
    while i < len(words):
        w, j = _bare(words[i]), i + 1
        if not w or bare[i] in _PLAIN:
            i += 1
            continue
        if w[0].isdigit():           # "33 days"
            if j < len(words) and words[i][-1:] not in ".,!?:" and bare[j] not in _PLAIN:
                j += 1
            score = 4.0
        elif w[0].isupper() and not ends[i]:   # a name, all of it
            while j < len(words) and _bare(words[j])[:1].isupper() and words[j - 1][-1:] not in ".,!?:" and j - i < 3:
                j += 1
            score = 3.5
        else:
            score = min(len(w), 10) / 4
        score += 0.4 * i / len(words)
        if score > best:
            best, span = score, (i, j)
        i = j
    return span


def split(text: str, key: str | None = None) -> tuple[str, str, str]:
    """(small words before, key words, small words after)."""
    words = text.split()
    a, b = key_span(text, key)
    big = re.sub(r"[.,;:]+$", "", " ".join(words[a:b]))
    pre = words[:a]
    if pre and _bare(pre[0]).lower() in _PLAIN and not re.match(r"I\b", _bare(pre[0])):
        pre[0] = pre[0].lower()      # "The pull of" -> "the pull of": the big word is the start people see
    return " ".join(pre), big, " ".join(words[b:])


def _width(f, text: str, tracking: float) -> float:
    return sum(f.getlength(c) for c in text) + tracking * (len(text) - 1) if tracking else f.getlength(text)


def _stack(words: list[str]) -> list[str]:
    """Several key words on two lines of about the same length."""
    best = min(range(1, len(words)), key=lambda k: abs(len(" ".join(words[:k])) - len(" ".join(words[k:]))))
    return [" ".join(words[:best]), " ".join(words[best:])]


def build(text: str, start: float, duration: float, cfg: dict, frame: np.ndarray | None, beats: list[float],
          subject: dict | None = None, avoid=None, key: str | None = None, parts: tuple | None = None):
    """A typo.TextElement for a paired title. cfg: `font`/`size` (the key word and its largest size), `key_case`
    upper|as_is, `key_weight` (thickens thin letters: share of the size), `small_font`, `small_case` upper|as_is, `small_tracking` (of its size), `color`, `position`, `x`,
    `y`, `anim` (cut: all there at once; build: part by part on the beat). `parts`: (before, key, after) already
    split, e.g. a place and its region."""
    from .typo import (BANDS, SAFE, Sprite, TextElement, _beat_steps, _render_text, _wrap, band_brightness,
                       busy_map_score, choose_band, clear_rows, colour_clash, face_rows, font)
    pre, big, post = parts or split(text, key)
    if cfg.get("key_case", "upper") == "upper":
        big = big.upper()
    if cfg.get("small_case") == "upper":
        pre, post = pre.upper(), post.upper()
    k = CANVAS.text
    max_w = SAFE["right"] - SAFE["left"] - 20
    top_size = max(KEY_MIN * k, float(cfg.get("size", 290)))
    fname, sname = cfg.get("font"), cfg.get("small_font") or "barlow"
    track = float(cfg.get("small_tracking") or 0.0)

    def fit(line: str, width: float, most: float) -> int:
        """The font size that sets the line as wide as `width`, at most `most`."""
        return int(max(40, min(most, width / max(1e-6, font(fname, 200).getlength(line)) * 200)))

    band = choose_band(frame, cfg.get("position", "auto"), subject)
    by0, by1 = BANDS[band]
    room = 0.5 * (SAFE["bottom"] - SAFE["top"])
    if band.startswith("bar"):   # a letterboxed reel: the words stay in the black bar
        room = min(room, by1 - by0)
    while True:
        rows = []   # {text, font, name, size, tracking, part, ink: (left, top, right, bottom)}
        one = fit(big, max_w, top_size)
        lines = [big]
        if len(big.split()) > 1 and one < STACK_UNDER * top_size:
            lines = _stack(big.split())
            wide = min(max_w, max(font(fname, fit(ln, max_w, top_size)).getlength(ln) for ln in lines))
            sizes = [fit(ln, wide, top_size) for ln in lines]   # both as wide as each other
        else:
            sizes = [one]
        small = int(max(SMALL_MIN * k, min(SMALL * max(sizes), 0.42 * min(sizes))))
        sf = font(sname, small)

        if max((len(_wrap(p.split(), sf, max_w / (1 + 1.6 * track), sf.getlength(" "))) for p in (pre, post) if p),
               default=0) > 2:   # a long line around the key: its smallest readable size, so the key still leads
            small = int(SMALL_MIN * k)
            sf = font(sname, small)

        def add_small(txt: str, part: int):
            if not txt:
                return
            # (spaced-out letters take more room than _wrap measures: it gets a narrower line)
            loose = _width(sf, txt, track * small) / max(1.0, sf.getlength(txt))
            for ws in _wrap(txt.split(), sf, max_w / max(1.0, loose), sf.getlength(" ")):
                rows.append({"text": " ".join(ws), "font": sf, "name": sname, "size": small,
                             "tracking": track * small, "part": part, "role": "small"})
        add_small(pre, 0)
        for ln, s in zip(lines, sizes):
            rows.append({"text": ln, "font": font(fname, s), "name": fname, "size": s, "tracking": 0.0, "part": 1,
                         "role": "main"})
        add_small(post, 2)
        gap = max(10.0 * k, GAP * 0.7 * max(sizes))
        y = 0.0
        for n, r in enumerate(rows):   # stacked by their ink, not their line boxes: that is what makes it tight
            l, t, _, b = r["font"].getbbox(r["text"])
            r["w"] = _width(r["font"], r["text"], r["tracking"])
            tight = gap if not n or "main" in (r["role"], rows[n - 1]["role"]) else 0.3 * small
            y += tight if n else 0.0
            r["dy"], r["ink"] = y - t, (y, y + b - t)
            y += b - t
        if y <= room or top_size <= KEY_MIN * k:
            break
        top_size *= 0.88
    block_h = y
    block_w = max(r["w"] for r in rows)
    top = by0 + max(0.0, (by1 - by0 - block_h) / 2)
    if cfg.get("y") is not None:
        top, avoid = float(cfg["y"]) * CANVAS.h - block_h / 2, None

    def inside(v: float) -> float:
        return max(SAFE["top"], min(v, SAFE["bottom"] - block_h))
    top = inside(top)
    if avoid:
        top = clear_rows(top, block_h, avoid)
    for f0, f1 in face_rows(frame):
        top = clear_rows(top, block_h, (f0, f1, SAFE["top"] - 18, SAFE["bottom"] + 18))
    mid = (SAFE["left"] + SAFE["right"]) / 2
    if cfg.get("x") is not None:
        mid = min(max(float(cfg["x"]) * CANVAS.w, SAFE["left"] + block_w / 2), SAFE["right"] - block_w / 2)
    el = TextElement(start, duration, cfg.get("anim", "build"), beats=beats)
    el.exit = max(0.01, float(cfg.get("exit") or 0.01))   # gone on one frame, like it came
    el.box = (mid - block_w / 2, top, mid + block_w / 2, top + block_h)
    fill = tuple(int(c) for c in (cfg.get("color") or (255, 255, 255))[:3])
    if colour_clash(frame, el.box, fill):
        fill = (255, 255, 255)
    el.fill_lum = (0.299 * fill[0] + 0.587 * fill[1] + 0.114 * fill[2]) / 255.0
    if el.fill_lum > 0.6:
        bright = band_brightness(frame, el.box)
        el.scrim = 0.34 if bright > 0.62 else (0.2 if bright > 0.45 else 0.0)
        if frame is not None and busy_map_score(frame, max(0, int(top)), min(frame.shape[0], int(top + block_h) + 1)) > 0.55:
            el.scrim = max(el.scrim, 0.3)
    order = sorted({r["part"] for r in rows})
    steps = [0.0] * len(order)
    if el.anim == "build":
        # all of it up early enough to be read: the last part within a third of the line's time
        steps = [min(s, duration / 3) for s in _beat_steps(start, len(order), beats, duration)]
        if cfg.get("fast_in"):
            steps = [min(s, 0.25 * n) for n, s in enumerate(steps)]
    when = dict(zip(order, steps))
    look = cfg.get("look")
    for li, r in enumerate(rows):
        x, yy = mid - r["w"] / 2, top + r["dy"]
        el.lines.append({"text": r["text"], "x": x, "y": yy, "font": r["name"], "size": r["size"],
                         "tracking": r["tracking"], "h": r["ink"][1] - r["ink"][0], "role": r["role"]})
        img, pad = _render_text(r["text"], r["font"], fill=fill, tracking=r["tracking"], look=look,
                                shadow=0.0 if look == "neon" else 0.75, hard=not look,
                                bold=round(r["size"] * float(cfg.get("key_weight") or 0)) if r["role"] == "main" else 0)
        el.sprites.append(Sprite(img, x - pad, yy - pad, when[r["part"]], li, anim="build"))
    return el
