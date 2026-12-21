"""Chapter titles for a recap: as the montage reaches a new place, its name on the frame's middle line (spread
across the frame, one big word, or a small stack: typo.build_chapter), held while that place's shots play and cut
off with them, the region small under it. After the year-recap trend ("DAYS   IN   KALPA", "CHANDRASHILA").

The names come from what is known about where each shot was filmed (pipeline._seg_facts: the landmark the AI
recognised, the place from the map, the region), never from a guess: a title only names somewhere the footage was.
Style `text.chapters` {mode on|off, max, layout auto|spread|word|stack, size, word_size, stack_size, sub_size,
sub (region line on|off), places (also the map's names for spots, not only recognised landmarks), hold, y}.
"""
from __future__ import annotations

import re

_ADMIN = re.compile(r"\b(county|district|municipality|township|parish|borough|province|prefecture)\b", re.I)
_ASIDE = re.compile(r"\s*\(.*$|\s+(entrance|welcome)?\s*sign$", re.I)
SIZES = {"spread": 72, "word": 110, "stack": 42}   # px at 1080 on the short side (typo.scaled makes them fit the frame)


def name_of(f: dict, level: str = "landmark") -> str:
    """The short name a chapter is called by at one level: `landmark` (what the AI recognised), `place` (the map's
    name for the spot: often a small one nobody knows, so only when a style asks), `region` (state or country)."""
    keys = {"landmark": ("landmark",), "place": ("landmark", "place"), "region": ("region",)}[level]
    for k in keys:
        # ("Monument Valley (Forrest Gump Point)", "Zion National Park entrance sign": the place itself)
        v = _ASIDE.sub("", str(f.get(k) or "").split(",")[0]).replace("\u2019", "'").strip()
        if v and not _ADMIN.search(v):
            return v
    return ""


def _runs(segs: list[dict], facts: list[dict], level: str) -> list[list]:
    """[name, region, start, end] for each run of neighbouring shots with one name at this level."""
    runs: list = []
    for i, (sg, f) in enumerate(zip(segs, facts)):
        nm = name_of(f, level)
        if i == 0 or sg.get("swarm") or sg.get("panel") or not nm:
            runs.append(None)
            continue
        t0, t1 = float(sg["out_start"]), float(sg["out_start"]) + float(sg["dur"])
        last = runs[-1] if runs else None
        if last and last[0] == nm:
            last[3] = t1
        else:
            reg = str(f.get("region") or "").split(",")[0].strip()
            runs.append([nm, reg if reg and reg.lower() != nm.lower() else "", t0, t1])
    return [r for r in runs if r and r[3] - r[2] >= max(0.8, read_time(r[0]))]


def read_time(text: str) -> float:
    """How long a title needs on screen to be read (QA text_time: 3.5 words a second and half a second)."""
    return 0.5 + len(text.split()) / 3.5


def overlays(plan: dict, facts: list[dict], cfg: dict | None = None) -> list[dict]:
    """The chapter titles for the plan's montage: one per run of neighbouring shots from one place that lasts long
    enough to read it, at most `max`, the first slot of the reel (its opening) and swarm shots left clear."""
    cfg = cfg or {}
    segs = plan.get("segments") or []
    if not segs or len(facts) != len(segs):
        return []
    # a named place where it stays on screen long enough to read; else the region its neighbours share
    named = _runs(segs, facts, "place" if cfg.get("places") else "landmark")
    runs = list(named)
    for r in _runs(segs, facts, "region"):
        if not any(r[2] < k[3] and k[2] < r[3] for k in runs):
            runs.append(r)
    if not runs:
        return []
    want = max(0, int(cfg.get("max", 3)))
    # named places before regions, the longest runs first, then put back in order
    keep = sorted(sorted(runs, key=lambda r: (r not in named, -(r[3] - r[2])))[:want], key=lambda r: r[2])
    out = []
    for name, reg, t0, t1 in keep:
        from .typo import chapter_layout
        lay = chapter_layout(name, cfg)
        size = int(cfg.get({"spread": "size", "word": "word_size", "stack": "stack_size"}[lay], SIZES[lay]))
        style = {"layout": lay, "size": size, "y": float(cfg.get("y", 0.5)),
                 "sub_size": int(cfg.get("sub_size", 17))}
        dur = min(t1 - t0 - 0.04, max(read_time(name), float(cfg.get("hold", 1.6))))
        o = {"type": "label", "chapter": True, "text": name.upper(), "start": round(t0 + 0.02, 3),
             "duration": round(dur, 3), "style": style}
        if reg and str(cfg.get("sub", "on")) != "off":
            o["sub"] = reg.upper()
        out.append(o)
    return out
