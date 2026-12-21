"""A montage told place by place: two or three different shots of one place next to each other, then the next place,
in the order they were filmed (style `shots.per_place`, for reels without the story engine: `story.arc: "off"`).

A place is a landmark the AI recognised (its variants "Half Dome", "Half Dome, Yosemite" are one), else a stop of the
trip (diversity.sessions). Shots of one place are different moments of it, never a burst or the same clip twice.
"""
from __future__ import annotations

import statistics

from .util import log

MIN_LEN = 1.1    # seconds a place stays on screen: a two-word title can be read (chapters.read_time)
NEAR_KM = 15.0   # two places closer than this are one part of the trip
STRAY_KM = 60.0  # a shot this far from the landmark's others was named wrong, or shows it from another county


def blocks(durs: list[float], per: int = 3) -> list[int]:
    """How many neighbouring slots each place gets: 2 and `per` in turn, more while they are too short to read a
    title over. Never above `per`, but a single slot left at the end joins the last place."""
    per = max(2, int(per))
    out, i = [], 0
    while i < len(durs):
        n = min(per if len(out) % 2 == 0 else 2, len(durs) - i)
        while n < per and i + n < len(durs) and sum(durs[i:i + n]) < MIN_LEN:
            n += 1
        out.append(n)
        i += n
    if len(out) > 1 and out[-1] == 1:
        out.pop()
        out[-1] += 1
    return out


def sure(s: dict, name: str) -> bool:
    """Whether the AI's own words about the shot name the landmark too. A label its description and tags never
    mention is often a guess from the pictures next to it (another wall of the same valley), and a title set over
    it would be wrong. Older verdicts without a description are taken as they are."""
    a = s.get("ai") or {}
    if not a.get("description"):
        return True
    words = " ".join([str(a["description"]), str(a.get("note") or ""), *map(str, a.get("tags") or [])])
    return name.lower() in words.replace("\u2019", "'").lower()


def places(shots: list[dict]) -> dict[str, dict]:
    """{place key: {name, shots, at}}: the landmarks of the footage, and the stops of the shots without one."""
    from .catalog import haversine
    from .chapters import name_of
    from .diversity import positions, sessions
    pos, stop = positions(shots), sessions(shots)
    out: dict[str, dict] = {}
    for s in shots:
        lm = (s.get("ai") or {}).get("landmark")
        nm = name_of({"landmark": lm}) if lm and str(lm).lower() not in ("none", "null", "unknown") else ""
        if nm and not sure(s, nm):
            continue
        if not nm and s["id"] not in stop:
            continue
        key = "lm:" + nm.lower() if nm else "stop:" + str(stop[s["id"]])
        out.setdefault(key, {"name": nm, "shots": []})["shots"].append(s)
    for p in out.values():
        pts = [pos[s["id"]] for s in p["shots"] if s["id"] in pos]
        p["at"] = [statistics.median(x[0] for x in pts), statistics.median(x[1] for x in pts)] if pts else None
        if p["at"]:
            p["shots"] = [s for s in p["shots"] if s["id"] not in pos or haversine(pos[s["id"]], p["at"]) <= STRAY_KM]
    return out


def _different(shots: list[dict], n: int, value: dict, group: dict) -> list[dict]:
    """The `n` best shots that are different moments from different files."""
    got, seen = [], set()
    for s in sorted(shots, key=lambda s: -value[s["id"]]):
        marks = {("src", s["src"]), ("group", group.get(s["id"], s["id"])), ("view", s["id"])}
        if dup := (s.get("ai") or {}).get("duplicate_of"):   # the AI called it the same picture as another one
            marks.add(("view", dup))
        if not marks & seen:
            got.append(s)
            seen |= marks
        if len(got) == n:
            break
    return got


def cast(shots: list[dict], durs: list[float], style: dict) -> list[dict] | None:
    """One shot per slot, place by place in filming order; None when the footage hasn't enough places with two
    good shots each (the caller casts the usual way)."""
    from .catalog import haversine
    from .diversity import _when, baked_text, scene_groups
    from .history import mark_down
    from .planner import _quality, _stable_rand, colourless, misfit, taste_scores
    sh = style["shots"]
    want = blocks(durs, int(sh.get("per_place", 3)))
    thr = float(sh.get("min_score", 6))
    good = [s for s in shots if (s.get("ai") or {}).get("usable", True) and _quality(s) >= thr]
    if len(want) < 2 or len(good) < len(durs):
        return None
    grey, taste = colourless(good), taste_scores(good, style)
    value = {s["id"]: _quality(s) + taste.get(s["id"], -misfit(s)) - 2.4 * mark_down(style, s)
             - 1.2 * grey.get(s["id"], 0.0) - (3.0 if baked_text(s) else 0.0) for s in good}
    group = scene_groups(good)
    variant = int(sh.get("variant", 0) or 0)
    pool = {}
    for k, p in places(good).items():
        best = _different(p["shots"], max(want), value, group)
        if len(best) >= 2:
            pool[k] = {**p, "best": best, "v": sum(value[s["id"]] for s in best[:2]) / 2 + (1.5 if p["name"] else 0.0)
                       + (1.2 * _stable_rand("place", variant, k) if variant else 0.0)}
    chosen: list[dict] = []
    for n in sorted(want, reverse=True):   # the places with most to show take the longer blocks
        def worth(k):
            p, v = pool[k], pool[k]["v"]
            for c in chosen:
                if p["at"] and c["at"]:
                    km = haversine(p["at"], c["at"])
                    v -= 2.5 if km < NEAR_KM else 0.5 if km < 10 * NEAR_KM else 0.0
            return v
        used = {("src", s["src"]) for c in chosen for s in c["cast"]} | {
            ("group", group.get(s["id"], s["id"])) for c in chosen for s in c["cast"]}
        fits = [k for k in pool if len(pool[k]["best"]) >= n and not any(
            {("src", s["src"]), ("group", group.get(s["id"], s["id"]))} & used for s in pool[k]["best"][:n])]
        if not fits:
            return None
        k = max(fits, key=worth)
        p = pool.pop(k)
        chosen.append({**p, "cast": p["best"][:n]})

    def filmed(s):
        t = _when(s)
        return (t is None, t or 0.0, s["src"], s["t0"])
    for c in chosen:
        c["cast"].sort(key=filmed)
    chosen.sort(key=lambda c: filmed(c["cast"][0]))
    # the block lengths were measured where they stand on the timeline (short slots take three shots): give them out
    # again in the places' final order, unless a place hasn't that many shots or that would repeat one
    deal = [sorted(c["best"][:n], key=filmed) for c, n in zip(chosen, want)]
    flat = [s for d in deal for s in d]
    if (len(flat) == len(durs) and len({s["src"] for s in flat}) == len(flat)
            and len({group.get(s["id"], s["id"]) for s in flat}) == len(flat)
            and [filmed(d[0]) for d in deal] == sorted(filmed(d[0]) for d in deal)):
        for c, d in zip(chosen, deal):
            c["cast"] = d
    log("places: " + " | ".join(f"{c['name'] or 'a stop'} x{len(c['cast'])}" for c in chosen))
    return [s for c in chosen for s in c["cast"]]
