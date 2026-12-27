"""Build an edit decision list (plan.json) from scored shots, music beats and a style."""
from __future__ import annotations

import math
from collections import Counter

import numpy as np

from .config import OUT_FPS, OUT_H, OUT_W
from .framing import crop_fraction, decide_layout, focus_box, subject_for
from .panels import layout_rects, plan_panel_clips
from .music import beats_in_window, choose_window
from .util import ReelError, clamp, log

FRAME = 1.0 / OUT_FPS


def _snap(t: float) -> float:
    return round(round(t * OUT_FPS) / OUT_FPS, 4)


# ----------------------------------------------------------------- cut grid
def cut_grid(music: dict | None, style: dict, target: float) -> dict:
    cuts = style["cuts"]
    lo_th, hi_th = cuts.get("energy_thresholds", [0.35, 0.7])
    bpc = cuts["beats_per_cut"]
    if music:
        start = choose_window(music, target, style["music"].get("window", "auto"))
        avail = music["duration"] - start
        length = min(target + 4, avail)
        beats, energy, first_db = beats_in_window(music, start, length)
        tempo = music["tempo"]
    else:
        start, tempo = 0.0, 100.0
        beats = list(np.arange(0, target + 4, 60 / tempo))
        energy, first_db = [0.5] * len(beats), 0
    beat_len = 60.0 / tempo if tempo > 0 else 0.6
    min_s, max_s = cuts["min_shot_sec"], cuts["max_shot_sec"]

    def beats_for(level: str) -> int:
        n = int(bpc.get(level, 2))
        while n * beat_len < min_s and n < 16:
            n *= 2
        while n * beat_len > max_s and n > 1:
            n //= 2
        return max(1, n)

    if not beats or beats[0] > 0.05:
        beats = [0.0] + beats
        energy = [energy[0] if energy else 0.5] + energy
        first_db += 1
    # start on the first downbeat if it is close, so cuts phrase with bars
    i = first_db if first_db < len(beats) and beats[first_db] < 1.2 else 0
    if style.get("_music_exact"):
        i = 0  # a reel's own sound stays where it is: the edit has to line up when the sound is attached in the app
    offset = beats[i]
    bounds = [beats[i]]
    levels = []
    hook_n = max(1, int(cuts.get("hook_beats", 2)))
    k = 0
    while True:
        e = energy[i] if i < len(energy) else 0.5
        level = "calm" if e < lo_th else ("intense" if e >= hi_th else "medium")
        n = hook_n if k == 0 else beats_for(level)
        if k == 0:
            while n * beat_len < min_s:
                n += 1
        j = i + n
        if j >= len(beats):
            break
        if beats[j] - offset > target + 0.01:
            # finishing: end on the beat closest to target if within duration limits
            break
        bounds.append(beats[j])
        levels.append(level)
        i, k = j, k + 1
    # make sure we reach the min duration (extend with the last cadence)
    dmin = style["duration"]["min"]
    while bounds[-1] - offset < dmin:
        bounds.append(bounds[-1] + beats_for("medium") * beat_len)
        levels.append("medium")
    # round each boundary (not each duration) to the frame grid so error never accumulates
    fb = [int(round((b - offset) * OUT_FPS)) for b in bounds]
    segs = []
    for a, b, lv in zip(fb[:-1], fb[1:], levels):
        if b > a:
            segs.append({"out_start": round(a / OUT_FPS, 4), "dur": round((b - a) / OUT_FPS, 4), "level": lv})
    total = fb[-1] / OUT_FPS
    beats_out = [round(b - offset, 4) for b in beats if -0.01 <= b - offset <= total + 0.01]
    energy_out = [float(e) for b, e in zip(beats, energy) if -0.01 <= b - offset <= total + 0.01]
    # the whole window's beats (not just up to the default cut): the story planner lays out its own length
    beats_all = [round(b - offset, 4) for b in beats if b - offset >= -0.01]
    energy_all = [float(e) for b, e in zip(beats, energy) if b - offset >= -0.01]
    # drops: start of a bar whose energy jumps well above the previous bar
    drops = []
    for j in range(4, len(beats) - 3, 1):
        prev = float(np.mean(energy[max(0, j - 4):j]))
        nxt = float(np.mean(energy[j:j + 4]))
        if nxt - prev > 0.22 and 0.3 < beats[j] - offset < total - 0.5:
            if not drops or beats[j] - offset - drops[-1] > 2.0:
                drops.append(round(beats[j] - offset, 4))
    # which beats have a drum pulse to cut on (music.sections), and the song's climaxes (music.peaks), from here
    from .music import section_at
    msecs = (music or {}).get("sections")
    flow_all = [section_at(msecs, b + start + offset) == "flow" for b in beats_all] if msecs else []
    peaks = [{**pk, "t": round(pk["t"] - start - offset, 4)} for pk in (music or {}).get("peaks") or []
             if pk["t"] - start - offset > 0.3]
    return {"music_start": round(start + offset, 4), "segments": segs, "tempo": tempo,
            "flow_all": flow_all, "peaks": peaks,
            "duration": round(total, 4), "beat_len": beat_len, "beats": beats_out, "drops": drops,
            "energy": energy_out, "beats_all": beats_all, "energy_all": energy_all,
            "thresholds": (lo_th, hi_th),
            "avail": round(music["duration"] - start - offset, 4) if music else None}  # music left from the start


# ------------------------------------------------------------ shot selection
def _quality(s: dict) -> float:
    """The AI's score as a reel shot, less what the extra details show is wrong: words drawn onto the picture (an
    export, a saved reel, a screenshot) and a face looking at the camera with its eyes shut."""
    a = s.get("ai") or {}
    q = float(a.get("score", 5.0))
    from .insight import burned_in
    b = burned_in(s)
    if b >= 0.5:
        q -= 3.0 * b
    f = a.get("face") or {}
    if f.get("looking") and f.get("eyes_open") is False:
        q -= 1.0
    return q


def opening_bonus(s: dict) -> float:
    """How well a shot opens a reel, beyond its score (0..~2): the AI's first-frame strength for a clip, movement in
    its first quarter second, a sharp frontal face, and calm room for the hook (insight.hook_bonus)."""
    from .insight import hook_bonus
    a = s.get("ai") or {}
    v = hook_bonus(s)
    ff = a.get("first_frame")
    if ff is not None and s.get("kind") == "video":
        v += (float(ff) - 6.0) * 0.25          # a weak opening frame (the action is later) costs, a strong one helps
    if (a.get("face") or {}).get("looking"):
        v += 0.3
    return round(v, 3)


def taste_scores(shots: list[dict], style: dict) -> dict[str, float]:
    """Bonus for shots that look like what the style was learned from: the same light and colour (golden backlight
    for a golden, backlit reference), its kind of light and of people (within about ±0.9 x weight: taste decides
    between shots of similar quality, it doesn't put a weak shot ahead of a clearly better one), and a penalty
    for shots that don't fit the frame's shape or the references' kind of footage."""
    t = style.get("taste") or {}
    w = float(t.get("weight", 0) or 0)
    ref = t.get("look")
    from .framing import FRAME
    out: dict[str, float] = {}
    if w <= 0 and FRAME["ar"] <= 1.0:
        return out
    import numpy as np
    from .diversity import look_similarity, thumb_look
    ref_v = np.array(ref, np.float32) if ref else None
    lights = {str(x).lower() for x in t.get("light") or []}
    people = str(t.get("people") or "").lower()
    from .story import has_people
    pref: dict[str, float] = {}
    for s in shots:
        v = 0.0
        if ref_v is not None and w > 0:
            lv = thumb_look(s.get("thumb"))
            if lv is not None and len(lv) == len(ref_v):
                v += w * (6.0 * look_similarity(ref_v, lv) - 2.0)
        a = s.get("ai") or {}
        tod = str(a.get("time_of_day") or "").lower()
        if lights and w > 0:
            words = (tod + " " + " ".join(a.get("tags", [])[:10]) + " " + str(a.get("note", ""))).lower()
            hit = any(l.replace("_", " ") in words or l.split("_")[0] in words for l in lights)
            v += w * (1.0 if hit else -0.5)
        if people and w > 0:
            hp = has_people(s)
            if people in ("silhouette", "back_to_camera", "facing_camera", "crowd"):
                v += w * (0.8 if hp else -0.3)
            elif people == "none":
                v += w * (-0.6 if hp else 0.3)
        pref[s["id"]], v = v, -misfit(s)
        footage = str(t.get("footage") or "").lower()
        if w > 0 and footage == "video" and s.get("kind") == "photo":
            v -= 1.2 * w  # the references are all moving pictures
        elif w > 0 and footage == "photos" and s.get("kind") == "video":
            v -= 0.6 * w
        out[s["id"]] = v
    # likeness is relative: measured against this footage's own middle and spread, then bounded. A look averaged
    # over several references is like none of the shots, and raw it would outweigh how good a shot is.
    vals = list(pref.values())
    if w > 0 and vals:
        mid = float(np.median(vals))
        half = max(1.0, float(np.percentile(vals, 90) - np.percentile(vals, 10)) / 2.0)
        for k, v in pref.items():
            out[k] += 0.9 * w * math.tanh((v - mid) / half)
    return {k: round(v, 3) for k, v in out.items()}


def misfit(s: dict) -> float:
    """What it costs a shot not to fit the frame being made: an upright clip or photo in a wide picture (a
    horizontal reel, a cinematic band) loses most of itself, often the very thing it was taken for."""
    from .framing import FRAME
    return 2.0 if FRAME["ar"] > 1.0 and s.get("w") and s.get("h") and s["w"] < s["h"] else 0.0


def colourless(shots: list[dict]) -> dict[str, float]:
    """How grey a shot is in footage that has plenty of colour, 0..1 (grey sand from above between a red canyon and
    a blue lake is a dip wherever it lands). Measured against this footage's own middle, so a snow trip or a grey
    coast has none: under 0.4 of it counts a little, under 0.15 fully."""
    vals = [float(s["metrics"]["color"]) for s in shots if "color" in (s.get("metrics") or {})]
    if len(vals) < 8:
        return {}
    mid = max(1e-6, float(sorted(vals)[len(vals) // 2]))
    out = {}
    for s in shots:
        c = float((s.get("metrics") or {}).get("color", mid))
        if c < 0.4 * mid:
            out[s["id"]] = round(min(1.0, (0.4 * mid - c) / (0.25 * mid)), 3)
    return out


def select_shots(shots: list[dict], n: int, style: dict, cast: list[dict] | None = None) -> list[dict]:
    """The `n` shots a reel is cut from: the best ones, but spread over clips, subjects, moments and places.
    `cast`: shots that already have a slot (a long opening hold): their places count as shown."""
    sh = style["shots"]
    pool = [s for s in shots if s.get("ai", {}).get("usable", True)]
    if not pool and shots:  # the user picked this footage (e.g. a search): use the best of it anyway
        log(f"the AI judged all {len(shots)} shots unusable; using the best of them anyway (check the storyboard)")
        pool = list(shots)
    if not pool:
        raise ReelError("no usable shots in this footage")
    thr = float(sh.get("min_score", 6))
    good = [s for s in pool if _quality(s) >= thr]
    while len(good) < n and thr > 1:
        thr -= 1
        good = [s for s in pool if _quality(s) >= thr]
    if len(good) < n:
        log(f"only {len(good)} usable shots for {n} cuts; some shots will repeat")
    per_src = int(sh.get("max_per_source", 3))
    taste = taste_scores(good, style)
    from .diversity import scene_groups
    group = scene_groups(good) if not sh.get("allow_similar") else {}
    used_group = Counter()
    # one trip, many places: each further shot of a place has to be clearly better than a new place's best
    from .diversity import baked_text, place_keys
    variety = float(sh.get("place_variety", 1.0))
    place = place_keys(list(shots) + [c for c in cast or [] if all(c["id"] != s["id"] for s in shots)]) if variety > 0 else {}
    used_place = Counter(place.get(c["id"], c["id"]) for c in cast or [])
    chosen, used_src, used_tags = [], Counter(), Counter()
    from .history import mark_down
    shown = {s["id"]: mark_down(style, s) for s in good}  # in an earlier reel of this footage: others first
    named = style.get("_named")  # a reel that names every shot: shots whose place is known come first
    # ...and every region gets about the same number of shots (two of California, two of Utah, not six and one)
    region = (style.get("_places") or {}) if named is not None else {}
    quota = math.ceil(n / max(1, len(set(region.values())))) if region else 0
    used_region = Counter(region.get(c["id"]) for c in cast or [])
    grey = colourless(good)
    cands = sorted(good, key=_quality, reverse=True)
    while len(chosen) < n and cands:
        best, best_v = None, -1e9
        for s in cands:
            if used_src[s["src"]] >= per_src:
                continue
            tags = s.get("ai", {}).get("tags", [])[:4]  # the main subjects (newer verdicts list up to 12)
            v = _quality(s) + taste.get(s["id"], 0.0) - 0.6 * used_src[s["src"]] - 0.25 * sum(used_tags[t] for t in tags)
            # avoid near-duplicate chunks of the same clip
            if any(c["src"] == s["src"] and abs(c["t0"] - s["t0"]) < 6 for c in chosen):
                v -= 2.0
            dup = s.get("ai", {}).get("duplicate_of")
            if dup and any(c["id"] == dup or c.get("ai", {}).get("duplicate_of") == s["id"] for c in chosen):
                v -= 2.5
            # the same moment again (a burst, the photo and the clip of one view): only when footage is thin
            v -= 4.0 * used_group[group.get(s["id"], s["id"])]
            v -= 0.9 * variety * used_place[place.get(s["id"], s["id"])]
            v -= 2.4 * shown[s["id"]]
            if named is not None and s["id"] not in named:
                v -= 2.5
            if quota and used_region[region.get(s["id"])] >= quota:
                v -= 3.0
            if baked_text(s):  # someone's finished edit, titles and all: only when nothing else is left
                v -= 3.0
            v -= 1.2 * grey.get(s["id"], 0.0)  # it has to be clearly better than a shot with colour in it
            if v > best_v:
                best, best_v = s, v
        if best is None:
            per_src += 1  # relax
            continue
        chosen.append(best)
        cands.remove(best)
        used_group[group.get(best["id"], best["id"])] += 1
        used_place[place.get(best["id"], best["id"])] += 1
        used_region[region.get(best["id"])] += 1
        used_src[best["src"]] += 1
        for t in best.get("ai", {}).get("tags", [])[:4]:
            used_tags[t] += 1
    # top up by repeating best shots if footage is thin
    i = 0
    while len(chosen) < n and good:
        chosen.append(sorted(good, key=_quality, reverse=True)[i % len(good)])
        i += 1
    return chosen


def assign(chosen: list[dict], segs: list[dict], style: dict) -> list[dict]:
    """Order chosen shots onto segments."""
    pool = list(chosen)
    order: list[dict | None] = [None] * len(segs)

    def take(pred_key):
        best = max(pool, key=pred_key)
        pool.remove(best)
        return best

    variant = int(style["shots"].get("variant", 0) or 0)

    from .story import first_frame_pull

    def hook_v(s):
        return (_quality(s) + (1.5 if s.get("ai", {}).get("role") == "hook" else 0)
                + (0.5 if s.get("ai", {}).get("mood") == "dynamic" else 0) + opening_bonus(s) + first_frame_pull(s))
    # hook: strongest attention-grabber (variant k opens with the k-th best one)
    hooks = sorted(pool, key=hook_v, reverse=True)
    order[0] = hooks[min(variant, len(hooks) - 1)] if hooks else take(hook_v)
    if order[0] in pool:
        pool.remove(order[0])
    if len(segs) > 2:
        order[-1] = take(lambda s: _quality(s) * 0.5 + (2.0 if s.get("ai", {}).get("role") == "closer" else 0)
                         + (0.8 if s.get("ai", {}).get("mood") == "calm" else 0))
    mid_idx = [i for i, o in enumerate(order) if o is None]
    mode = style["shots"].get("ordering", "energy")
    if mode == "chronological":
        pool.sort(key=lambda s: (s.get("created") or "", s["src"], s["t0"]))
        for i, s in zip(mid_idx, pool):
            order[i] = s
    elif mode == "score":
        pool.sort(key=_quality, reverse=True)
        for i, s in zip(mid_idx, pool):
            order[i] = s
    else:  # energy: dynamic shots to intense sections, calm shots to calm sections
        def dyn(s):
            a = s.get("ai", {})
            jitter = (_stable_rand("var", variant, s["id"]) - 0.5) * 1.6 if variant else 0.0
            return (1.0 if a.get("mood") == "dynamic" else 0.0) + min(1.0, s["metrics"].get("pan", 0) * 40) + jitter
        rank = {"calm": 0, "medium": 1, "intense": 2}
        seg_sorted = sorted(mid_idx, key=lambda i: (rank[segs[i]["level"]], i))
        shot_sorted = sorted(pool, key=dyn)
        for i, s in zip(seg_sorted, shot_sorted):
            order[i] = s
    # avoid the same source twice in a row
    for i in range(1, len(order) - 1):
        if order[i]["src"] == order[i - 1]["src"]:
            for j in range(i + 1, len(order) - 1):
                if order[j]["src"] != order[i - 1]["src"] and order[j]["src"] != order[i]["src"] \
                        and (j + 1 >= len(order) or order[j + 1]["src"] != order[i]["src"]):
                    order[i], order[j] = order[j], order[i]
                    break
    return order


# ------------------------------------------------------------- per-shot cut
def _best_window(shot: dict, need: float) -> float:
    """Pick the in-point inside the shot: around the best instant Gemini saw (when the clip was
    watched), else the sharpest, steadiest frames."""
    w = (shot.get("ai") or {}).get("watch") or {}
    pk = w.get("peak")
    if pk is not None and shot["t0"] <= pk <= shot["t1"]:
        lo, hi = shot["t0"], max(shot["t0"], shot["t1"] - need)
        mo = w.get("moment") or [shot["t0"], shot["t1"]]
        # keep the peak a little past the middle (the eye arrives, then the moment lands), inside its moment
        start = pk - need * 0.45
        start = min(max(start, max(lo, mo[0] - 0.2)), hi)
        return round(max(lo, start), 3)
    s = shot.get("samples") or {}
    ts = s.get("t") or []
    t0, t1 = shot["t0"], shot["t1"]
    room = (t1 - t0) - need
    if room <= 0.05 or len(ts) < 3:
        return t0 + max(0.0, room) / 2
    sharp = np.log1p(np.array(s["sharp"]))
    jit = np.array(s["jitter"])
    q = (sharp - sharp.mean()) / (sharp.std() + 1e-6) - (jit - jit.mean()) / (jit.std() + 1e-6)
    best, best_v = t0, -1e9
    for start in np.arange(t0 + 0.15 * min(room, 1.0), t0 + room + 1e-6, 0.25):
        sel = [k for k, t in enumerate(ts) if start <= t <= start + need]
        if not sel:
            continue
        v = float(q[sel].mean())
        if v > best_v:
            best, best_v = float(start), v
    return best


def layout_for(shot: dict, style: dict) -> str:
    want = style["layout"].get("landscape", "auto")
    if shot["kind"] == "photo":
        return "kenburns" if style["layout"].get("photo_motion", "kenburns") == "kenburns" else "static"
    ar = shot["w"] / max(shot["h"], 1)
    if ar <= 0.75:
        return "fill"
    if want != "auto":
        return want
    if ar > 2.1:
        return "pan"
    return "crop"


def build_plan(shots: list[dict], music: dict | None, style: dict, target: float | None = None,
               music_path: str | None = None) -> dict:
    target = float(target or style["duration"]["target"])
    target = clamp(target, style["duration"]["min"], style["duration"]["max"])
    from .framing import band_height, canvas_for, picture_aspect, set_canvas, set_frame
    fcfg = style.get("frame") or {}
    if style.get("title_sequence") and str(fcfg.get("output") or "").lower() == "vertical":
        fcfg = style["frame"] = {**fcfg, "aspect": "9:16"}   # a drawn sequence fills an upright file, no band
    canvas = set_canvas(canvas_for(fcfg))  # a wide picture gets a horizontal file, not black bars in an upright one
    ar = set_frame(picture_aspect(fcfg))
    letterbox = ar > 1.0
    if letterbox:  # a wide picture: upright full-screen layouts (split screens, pop-out frames) don't fit it
        from .panels import _strips
        kinds = (style.get("panels") or {}).get("kinds") or []
        if band_height(ar) < canvas[1] or not any(_strips(k) for k in kinds):
            style.setdefault("panels", {})["use"] = 0.0  # (strip collages fill a wide file as well as an upright one)
        else:
            style["panels"]["kinds"] = [k for k in kinds if _strips(k)]
        style.setdefault("popout", {})["use"] = 0.0
    grid = cut_grid(music, style, target)
    if style.get("title_sequence"):   # the whole reel is a drawn sequence (titleseq.py), not a montage
        from . import titleseq
        if titleseq.unbroken(style):
            from .tunnel import whole
            grid = whole(grid, music, target)
        return _as_plan(titleseq.build(shots, grid, style, canvas, bool(style.get("_no_place"))), shots, grid, style,
                        music_path, ar, canvas)
    segs = grid["segments"]
    st = style.get("story") or {}
    arc = str(st.get("arc", "on")).lower() not in ("off", "false", "0", "none")
    variant = int(style["shots"].get("variant", 0) or 0)
    fmt = str(st.get("format") or "montage")
    if arc:  # the story engine lays out the reel: roles and a varied rhythm (story.py)
        from . import story
        r = story.rhythm(grid, style, target, words=style.get("_words"), variant=variant)
        segs = r["segments"]
        grid = {**grid, "segments": segs, "duration": r["duration"], "drops": r["drops"],
                "beats": [b for b in (grid.get("beats_all") or grid["beats"]) if b <= r["duration"] + 0.01]}
        log(f"story: {story.describe(segs)}")
    floor = float(style["shots"].get("min_score", 6)) - 2
    allow_similar = bool(style["shots"].get("allow_similar", False))
    good = {s["id"]: s for s in shots if s.get("ai", {}).get("usable", True) and _quality(s) >= floor}
    n_unusable = sum(1 for s in shots if not s.get("ai", {}).get("usable", True))
    n_low = len(shots) - n_unusable - len(good)
    # near-duplicates (burst shots, the same view twice) count once, unless allowed
    distinct = [s for s in good.values() if allow_similar or s.get("ai", {}).get("duplicate_of") not in good]
    n_dup = len(good) - len(distinct)
    avail = len(distinct) or (len(shots) if n_unusable == len(shots) else 0)  # all rejected: select_shots falls back
    wanted = len(segs)
    max_len = float(style["cuts"]["max_shot_sec"]) * 1.6
    if avail < wanted:
        log(f"{len(shots)} candidates -> {avail} distinct usable shots "
            f"({n_dup} near-duplicates, {n_low} scored below {floor:g}, {n_unusable} rejected); "
            f"the style wants {wanted} cuts, so shots are held longer"
            + ("" if allow_similar else ". Use --allow-similar and/or --min-score 4 to use more of your footage"))
    while len(segs) > max(avail, 3):  # thin footage: hold shots longer rather than repeat them
        pairs = [(segs[i]["dur"] + segs[i + 1]["dur"], i) for i in range(1, len(segs) - 1)]
        pairs = [p for p in pairs if p[0] <= max_len]
        if not pairs:
            break
        pairs = [p for p in pairs if segs[p[1]].get("role") not in ("hook", "peak", "ending")
                 and segs[p[1] + 1].get("role") not in ("hook", "peak", "ending")] or pairs
        _, i = min(pairs)
        role = "peak" if "peak" in (segs[i].get("role"), segs[i + 1].get("role")) else segs[i].get("role")
        segs[i] = {"out_start": segs[i]["out_start"], "dur": round(segs[i]["dur"] + segs[i + 1]["dur"], 4),
                   "level": segs[i]["level"], **({"role": role} if role else {})}
        del segs[i + 1]
    segs, beat_len = plan_panels(segs, grid, style, avail)
    normal = [sg for sg in segs if not sg.get("panel")]
    panel_need = sum(panel_shot_count(sg) for sg in segs if sg.get("panel"))
    # a long opening shot (a recipe's hold): it has to be one clip that lasts that long
    hold, spare = None, 0
    if arc and normal and normal[0].get("role") == "hook":
        from . import story
        from .recipes import HOLD_MIN
        if normal[0]["dur"] >= (HOLD_MIN if style.get("_recipe") else 4.0):
            hold = story.hold_candidates(shots, normal[0]["dur"], style,
                                         ((style.get("attention") or {}).get("open") or {}).get("shot"))
            if hold:
                normal[0]["hold"] = True
                style["_spans"] = story.clip_spans([s for s in shots if s.get("ai", {}).get("usable", True)])
                spare = 3  # the hold's own clip can't be used again
                log(f"opening hold {normal[0]['dur']:.1f}s: " + ", ".join(
                    f"{s['id']} {v:.1f}" for s, v in hold[:5]) + " (best first)")
                if callable(style.get("_audition")) and not variant:  # the AI watches the best few and picks
                    hold = style["_audition"](hold, normal[0]["dur"], style["_spans"])
            else:
                log(f"no clip lasts the {normal[0]['dur']:.1f}s opening shot: the best shot is slowed to cover it")
    opener = [hold[min(variant, len(hold) - 1)][0]] if hold else None
    need = len(normal) + panel_need + spare
    by_place = None
    if not arc and style["shots"].get("per_place") and len(normal) > 4 and not panel_need:
        from . import placegroups  # a montage told place by place (slot 1 is the opening's)
        by_place = placegroups.cast(shots, [sg["dur"] for sg in normal[1:]], style)
        if by_place is None:
            log("places: not enough places with two good shots each, so the montage is cast shot by shot")
    if by_place:
        taken = {s["id"] for s in by_place}
        first = select_shots([s for s in shots if s["id"] not in taken] or shots, 6, style, cast=by_place)
        chosen = assign(first, normal[:1], style) + by_place
    else:
        chosen = select_shots(shots, need + (0 if arc else 6), style, cast=opener)
    if not arc and not by_place:  # one landmark per reel here too (the story engine does this while casting)
        from .story import landmark
        seen, kept, rest = set(), [], []
        for s in chosen:
            k = landmark(s)
            (rest if k and k in seen else kept).append(s)
            if k:
                seen.add(k)
        chosen = (kept + rest)[:need]
    # the strongest shots go full-screen; the rest fill panels (they're seen smaller anyway)
    ranked = sorted(chosen, key=_quality, reverse=True)
    full, extra = ranked[:len(normal) + spare], ranked[len(normal) + spare:]
    if arc:
        from . import story
        from .diversity import place_keys, scene_groups
        where = place_keys(shots) if float(style["shots"].get("place_variety", 1.0)) > 0 else None
        order_normal = story.cast(full, normal, style, variant, scene_groups(full), tease=fmt == "reveal",
                                  places=style.get("_places"), fmt=fmt, hold=hold, where=where)
    else:
        order_normal = by_place and chosen or assign(full, normal, style)
    extra = _spread_sources(extra)
    out = []
    kb_dir = 0
    it_normal = iter(order_normal)
    for i, seg in enumerate(segs):
        if seg.get("panel"):
            k = panel_shot_count(seg)
            mine, extra = extra[:k], extra[k:]
            if len(mine) < len(layout_rects(seg["panel"])):  # not enough footage: fall back to one shot
                seg = {kk: v for kk, v in seg.items() if kk not in ("panel", "pmode")}
                shot = mine[0] if mine else full[i % max(1, len(full))]
                e, kb_dir = _entry_for(shot, seg, style, kb_dir)
            else:
                wide = sum(1 for s in mine[:3] if _is_wide(s))
                if seg["panel"] == "columns3" and wide >= 2:
                    # tall thin columns would show a tenth of a landscape clip: stack them as rows instead
                    seg = {**seg, "panel": "split3"}
                    log("split screen: landscape clips, so stacked top to bottom instead of side by side")
                e, kb_dir = _panel_entry(seg, mine, grid, style, kb_dir)
                if seg.get("role"):
                    e["role"] = seg["role"]
        else:
            e, kb_dir = _entry_for(next(it_normal), seg, style, kb_dir)
        e["idx"] = i
        ps = (style.get("layout") or {}).get("pan_speed")
        if ps is not None and e.get("layout") in ("pan", "kenburns"):
            e["pan_speed"] = float(ps)
        if (style.get("motion") or {}).get("silhouette") and e.get("people") and not seg.get("panel"):
            e["silhouette"] = True  # its people flash paper-white for a moment as it lands (render)
        ci = (style.get("motion") or {}).get("colour_in")
        if ci and not seg.get("panel"):
            e["colour_in"] = float(ci)  # arrives in black and white, its colour blooms in (render)
        ez = (style.get("motion") or {}).get("ease")
        if ez and e.get("layout") in ("pan", "kenburns"):
            e["ease"] = ez  # the references' way of moving (learn)
        if seg.get("role"):
            e["role"] = seg["role"]
            if seg["role"] in ("hook", "peak", "ending") and e.get("layout") == "kenburns":
                e["kb"] = "in"  # the moments that matter push in on their subject, no sideways drift
        for k in ("beatless", "breath"):  # no beat to cut on here / the held breath before the climax (story.rhythm)
            if seg.get(k):
                e[k] = seg[k]
        if seg.get("breath") and e.get("layout") == "kenburns":
            e["kb"] = "in"
        e["drop"] = any(abs(e["out_start"] - d) < 0.12 for d in grid["drops"]) or e.get("role") == "peak"
        out.append(e)
    apply_speed(out, {s["id"]: s for s in shots}, grid, style)
    mark_stabilize(out, {s["id"]: s for s in shots}, style)
    style["_tempo"] = grid["tempo"]
    choose_transitions(out, style)
    if (style.get("motion") or {}).get("mosaic"):
        plan_mosaic(out, shots, style)
    if (style.get("motion") or {}).get("backdrop"):
        plan_backdrops(out, shots, style, grid["beat_len"])
    if (style.get("motion") or {}).get("swarm"):
        plan_swarm(out, shots, style)
    if arc and not (style.get("transitions") or {}).get("order"):  # (a style with a transition on every cut keeps them)
        from . import story
        story.restrain_transitions(out)
    if not (style.get("transitions") or {}).get("order"):  # (a reveal on every cut: the camera's whips stay inside)
        use_incam(out, {s["id"]: s for s in shots}, style)
    return _as_plan(out, shots, grid, style, music_path, ar, canvas)


def _as_plan(out: list[dict], shots: list[dict], grid: dict, style: dict, music_path: str | None, ar: float,
             canvas) -> dict:
    """The plan around a reel's segments."""
    from .framing import band_height, picture_aspect
    fcfg = style.get("frame") or {}
    st = style.get("story") or {}
    arc = str(st.get("arc", "on")).lower() not in ("off", "false", "0", "none")
    fmt = str(st.get("format") or "montage")
    return {
        "version": 1, "style": style["name"], "duration": grid["duration"], "tempo": round(grid["tempo"], 1),
        "music": {"path": music_path, "start": grid["music_start"], "fade_out": style["music"].get("fade_out", 0.8)},
        "transition_duration": float(style["transitions"].get("duration", 0.3)),
        "color": style["color"], "text": style["text"], "segments": out, "overlays": [],
        **({"stamp": stamp} if (stamp := plan_stamp(out, shots, style)) else {}),
        **({"direction": style["direction"]} if style.get("direction") else {}),
        **({"attention": style["attention"]} if (style.get("attention") or {}).get("curve") else {}),
        "beats": grid["beats"], "drops": grid["drops"],
        "motion": {**style.get("motion", {}), **({"hook_punch": True} if arc and st.get("hook_punch", True) else {})},
        "loop": bool(style.get("loop", False)) or (arc and bool(st.get("loop", True))),
        **({"story": {"format": fmt, "arc": [s.get("role") for s in out],
                      **({"grammar": style["_grammar"]} if style.get("_grammar") else {})}} if arc else {}),
        **({"grid": {"cols": int(g.get("cols", 8)), "alpha": float(g.get("alpha", 0.3))}}
           if isinstance(g := (style.get("motion") or {}).get("grid"), dict) else {}),
        **({"frame": {"aspect": picture_aspect(fcfg), "ar": round(ar, 4),
                      "canvas": list(canvas),
                      **({"band": band_height(ar)} if band_height(ar) < canvas[1] else {}),
                      **({"rotate": 90} if str(fcfg.get("output") or "").lower() == "sideways" else {})}}
           if ar > 1.0 or tuple(canvas) != (OUT_W, OUT_H) else {}),
    }



def use_incam(segs: list[dict], by_id: dict, style: dict, max_n: int = 3) -> int:
    """In-camera transitions: when the outgoing clip has a whip pan, end the shot in the middle of the
    swing (and start the next one mid-swing if it has one too), as a hard cut. The camera's own motion
    hides the cut: no added effect. Found by watch.py (Gemini, or blur at an in-clip picture change)."""
    if not (style.get("transitions") or {}).get("in_camera", True):
        return 0
    ends = {}
    for s in by_id.values():
        if s["kind"] == "video":
            ends[s["sig"]] = max(ends.get(s["sig"], 0.0), s["t1"])
    n, last = 0, -9.0
    for i, e in enumerate(segs[:-1]):
        sh = by_id.get(e.get("shot_id"))
        if (n >= max_n or not sh or e.get("panel") or e.get("ramp") or e.get("kind") != "video" or e.get("hold")
                or float(e.get("speed", 1)) > 1.01 or e["out_start"] - last < 4.0):
            continue
        need = float(e["dur"]) * float(e.get("speed", 1))
        for w in sh.get("incam") or []:
            if w.get("type") != "whip_pan":
                continue
            mid = (w["start"] + w["end"]) / 2
            if mid - need >= max(0.0, sh["t0"] - 1.0) and mid <= ends.get(sh["sig"], mid):
                e["in"] = round(mid - need, 3)
                e["incam_out"] = {"type": "whip_pan", "at": round(mid, 3), "src": w.get("src", "gemini")}
                e.update({"trans_out": None, "trans_dur": 0.0, "trans_params": {}})
                nxt, nsh = segs[i + 1], by_id.get(segs[i + 1].get("shot_id"))
                if nsh and nxt.get("kind") == "video" and not nxt.get("panel") and not nxt.get("ramp"):
                    for w2 in nsh.get("incam") or []:
                        m2 = (w2["start"] + w2["end"]) / 2
                        if w2.get("type") == "whip_pan" and nsh["t0"] - 0.5 <= m2 <= nsh["t0"] + 1.5 and \
                                m2 + float(nxt["dur"]) * float(nxt.get("speed", 1)) <= ends.get(nsh["sig"], 0):
                            nxt["in"] = round(m2, 3)
                            nxt["incam_in"] = True
                            break
                n += 1
                last = e["out_start"]
                break
    if n:
        log(f"{n} in-camera whip transition(s): cut inside the camera's own swing")
    return n


def _shot_fields(shot: dict, dur: float, level: str, style: dict, kb_dir: int, size=None) -> tuple[dict, int]:
    """Render fields for one shot used for `dur` seconds (full screen, or a panel of `size`)."""
    from .story import has_people
    e = {"shot_id": shot["id"], "kind": shot["kind"], "src": shot["src"], "thumb": shot.get("thumb"),
         "people": has_people(shot),
         "note": shot.get("ai", {}).get("note", ""), "score": _quality(shot)}
    box = subject_for(shot)
    e["subject"], e["subject_x"] = box, box["cx"]
    e["subject_out"] = {"y0": box["y0"], "y1": box["y1"]}
    if shot["kind"] == "video":
        avail = shot["t1"] - shot["t0"]
        speed = 1.0
        if size is None and style["shots"].get("slowmo", True) and (shot.get("fps") or 30) >= 48 \
                and level != "intense" and avail >= dur * 0.5:
            speed = 0.5
        elif avail < dur:
            speed = max(0.6, avail / dur)  # gentle slow-down instead of freezing
        e.update({"in": round(_best_window(shot, dur * speed), 3), "speed": round(speed, 3),
                  "hdr": shot.get("hdr", False), "transfer": shot.get("transfer"),
                  "src_w": shot["w"], "src_h": shot["h"], "fps": shot.get("fps")})
        if size is None:
            lay, extra = decide_layout(shot, box, style["layout"].get("landscape", "auto"))
            fb = focus_box(shot)
            fits = bool(fb) and (fb["x1"] - fb["x0"]) <= crop_fraction(shot["w"], shot["h"]) * 0.95
            if lay == "blur_fill" and style["layout"].get("landscape", "auto") in ("auto", None):
                # the whole wide frame as a strip between two bars is the last thing a full-screen reel shows:
                # hold the person when there is one, else drift slowly across the middle of the view.
                # `wide` remembers it: a reel made mostly of such shots is turned horizontal instead
                if not fits:
                    e["wide"] = True
                lay, extra = "pan", {"pan_from": box["x0"], "pan_to": box["x1"]}
            if lay == "pan" and fits:
                # a pan across a wide view would start or end without the person (or the main subject): frame it
                lay, extra = "crop", {}
                e["subject"], e["subject_x"] = fb, fb["cx"]
            e["layout"] = lay
            e.update(extra)
            e["track"] = lay == "crop" and (shot["metrics"].get("activity", 0) > 0.012
                                             or shot["metrics"].get("pan", 0) > 0.004)
        else:
            e["layout"] = "crop"
        e["static"] = shot["metrics"].get("pan", 0) < 0.003
        e["moving"] = shot["metrics"].get("pan", 0) > 0.004 or shot["metrics"].get("activity", 0) > 0.015
    else:
        st = style.get("story") or {}
        if (size is None and str(st.get("arc", "on")).lower() not in ("off", "false")
                and str(st.get("parallax", "auto")).lower() in ("auto", "on", "true")):
            e["parallax"] = True
            e["depth_key"] = f"{shot.get('sig') or shot['id']}"
        fb = focus_box(shot)
        if fb:  # Ken Burns pushes towards (and drifts around) the person or the main subject
            e["subject"], e["subject_x"], e["focus"] = fb, fb["cx"], True
        modes = ["in", "right", "out", "in_rot", "left", "up"] if size is None else ["in", "out"]
        e.update({"still": shot["still"], "kb": modes[kb_dir % len(modes)], "layout": "kenburns",
                  "src_w": shot["w"], "src_h": shot["h"], "static": False})
        kb_dir += 1
    return e, kb_dir


FAST_MOTIONS = {"walk", "drone", "pan", "handheld", "timelapse", "push"}


def _set_ramp(e: dict, shot: dict, kind: str, hit: float | None = None) -> bool:
    """Give a video segment a speed ramp if the clip has enough footage for it."""
    from . import retime
    trial = {**e, "ramp": kind, "speed": 1.0}
    if kind != "custom":
        trial.pop("ramp_points", None)
    if hit is not None:
        trial["ramp_hit"] = round(hit, 3)
    else:
        trial.pop("ramp_hit", None)
    need = retime.source_seconds(trial) * 1.08 + 0.3
    if shot["t1"] - shot["t0"] < need:
        return False
    e.clear()
    e.update(trial)
    e["in"] = round(_best_window(shot, need), 3)
    return True


def _hit_beat(e: dict, beats: list[float]) -> float | None:
    """The beat a ramp should slam into slow motion on: the first one 25-65 % into the shot."""
    st, d = float(e["out_start"]), float(e["dur"])
    for b in beats:
        if st + 0.25 * d <= b <= st + 0.65 * d:
            return b - st
    return None


def apply_speed(segs: list[dict], by_id: dict, grid: dict, style: dict) -> None:
    """Speed effects for impact (retime.py): ramps on clips with movement (style velocity.use, kinds from
    speed.ramps, the slam on a beat), speed-ups on moving clips in busy sections (speed.fast), and what
    happens around the biggest drop (speed.drop: rush into it, impact out of it). Calm shots stay real time
    or slow motion."""
    sp = style.get("speed") or {}
    smooth = sp.get("smooth", "flow")
    kinds = [k for k in (sp.get("ramps") or ["velocity"]) if k != "impact"]
    use = float((style.get("velocity") or {}).get("use", 0) or 0)
    fast = float(sp.get("fast", 0) or 0)
    fast_max = float(sp.get("fast_max", 2.5) or 2.5)
    beats = [float(b) for b in grid.get("beats") or []]
    n_ramp = n_fast = 0
    for e in segs:
        if e.get("kind") != "video":
            continue
        if smooth != "flow":
            e["smooth"] = smooth
        sh = by_id.get(e.get("shot_id"))
        if not sh or e.get("panel") or e.get("hold") or float(e.get("speed", 1)) < 0.99:
            continue
        motion = (sh.get("ai") or {}).get("motion")
        moving = e.get("moving") or motion in FAST_MOTIONS - {"timelapse"}
        if (use > 0 and kinds and moving and e["level"] != "calm" and e["dur"] >= 0.9
                and _stable_rand("vel", sh["id"], e["out_start"]) < use):
            kind = kinds[int(_stable_rand("rampkind", sh["id"], e["out_start"]) * len(kinds)) % len(kinds)]
            hit = _hit_beat(e, beats) if kind in ("velocity", "slam", "bullet") else None
            if _set_ramp(e, sh, kind, hit):
                e["track"] = False
                n_ramp += 1
                continue
        if (fast > 0 and e["level"] != "calm" and (moving or motion in FAST_MOTIONS)
                and _stable_rand("fast", sh["id"], e["out_start"]) < fast):
            want = min(fast_max, 1.6 if e["level"] == "medium" else 2.2)
            s = min(want, (sh["t1"] - sh["t0"]) / max(0.1, e["dur"]))
            if s >= 1.3:
                e["speed"] = round(s, 2)
                e["in"] = round(_best_window(sh, e["dur"] * s), 3)
                n_fast += 1
    drop = str(sp.get("drop", "off") or "off")
    if drop != "off" and grid.get("drops"):
        d = float(grid["drops"][0])
        for i, e in enumerate(segs):
            sh = by_id.get(e.get("shot_id"))
            if not sh or e.get("kind") != "video" or e.get("panel") or e.get("hold"):
                continue
            end = float(e["out_start"]) + float(e["dur"])
            if drop in ("rush", "both") and abs(end - d) < 0.05 and e["dur"] >= 0.6:
                n_ramp += _set_ramp(e, sh, "rush")
            elif drop in ("impact", "both") and abs(float(e["out_start"]) - d) < 0.05 and e["dur"] >= 0.8:
                n_ramp += _set_ramp(e, sh, "impact")
    if n_ramp or n_fast:
        log(f"speed: {n_ramp} ramp(s), {n_fast} speed-up(s)")


def _entry_for(shot: dict, seg: dict, style: dict, kb_dir: int) -> tuple[dict, int]:
    e, kb_dir = _shot_fields(shot, seg["dur"], seg["level"], style, kb_dir)
    e.update({"out_start": seg["out_start"], "dur": seg["dur"], "level": seg["level"]})
    if seg.get("hold") and e["kind"] == "video":
        # one unbroken take: from where this shot starts, on through the rest of its clip, in real time
        a, b = (style.get("_spans") or {}).get(shot["id"], (shot["t0"], shot["t1"]))
        speed = clamp((b - shot["t0"]) / max(seg["dur"], 0.1), 0.6, 1.0)
        e.update({"in": round(shot["t0"], 3), "speed": round(speed, 3), "hold": True})
    # pop-out frame: photos with one clear, not-too-big subject (person, lighthouse, tree…)
    pcfg = style.get("popout") or {}
    if (e["kind"] == "photo" and float(pcfg.get("use", 0) or 0) > 0 and seg["dur"] >= 0.9
            and _stable_rand("pop", shot["id"], seg["out_start"]) < float(pcfg["use"])):
        sb = e.get("subject") or {}
        area = (sb.get("x1", 1) - sb.get("x0", 0)) * (sb.get("y1", 1) - sb.get("y0", 0))
        if 0.02 <= area <= 0.45 and sb.get("source") == "ai":
            e.update({"layout": "popout", "popout_bg": pcfg.get("bg", "paper"),
                      "popout_variant": pcfg.get("variant", "auto")})
    return e, kb_dir


def _panel_entry(seg: dict, shots: list[dict], grid: dict, style: dict, kb_dir: int) -> tuple[dict, int]:
    start, dur = seg["out_start"], seg["dur"]
    beats_rel = [round(b - start, 4) for b in grid["beats"] if start - 0.01 <= b < start + dur - 0.05]
    raw = plan_panel_clips(seg["panel"], dur, beats_rel, shots, seg.get("pmode", "reveal"), grid["beat_len"])
    clips = []
    for c in raw:
        x, y, w, h = c["rect"]
        f, kb_dir = _shot_fields(c["shot"], c["t1"] - c["t0"] + 0.3, seg["level"], style, kb_dir, size=(w, h))
        f.update({"rect": c["rect"], "t0": c["t0"], "t1": c["t1"], "intro": c["intro"]})
        clips.append(f)
    first = clips[0]
    e = {"panel": seg["panel"], "pmode": seg.get("pmode", "reveal"), "kind": "panel", "clips": clips,
         "out_start": start, "dur": dur, "level": seg["level"], "shot_id": first["shot_id"], "src": first["src"],
         "note": f"{seg['panel']} · {len(clips)} clips", "subject_out": {"y0": 0.45, "y1": 0.55},
         "static": False, "layout": "panel", "score": max(c["score"] for c in clips)}
    return e, kb_dir


def _spread_sources(shots: list[dict]) -> list[dict]:
    """Reorder so neighbouring panels don't show the same clip twice in a row."""
    out, pool = [], list(shots)
    while pool:
        pick = next((s for s in pool if not out or s["src"] != out[-1]["src"]), pool[0])
        out.append(pick)
        pool.remove(pick)
    return out


def _is_wide(shot: dict) -> bool:
    w, h = float(shot.get("w") or 0), float(shot.get("h") or 0)
    if int(shot.get("rotation") or 0) % 180 == 90:
        w, h = h, w
    return w > h * 1.05


def panel_shot_count(seg: dict) -> int:
    n = len(layout_rects(seg["panel"]))
    return n * 2 if seg.get("pmode") == "cycle" else n


def plan_panels(segs: list[dict], grid: dict, style: dict, avail: int) -> tuple[list[dict], float]:
    """Merge runs of beat segments into split-screen / grid moments (style `panels`)."""
    pc = style.get("panels") or {}
    use = float(pc.get("use", 0) or 0)
    beat_len = grid["beat_len"]
    if use <= 0 or len(segs) < 4:
        return segs, beat_len
    short = len(segs) < 6  # a short reel (a 7-second sound): its strip moment may start at the second shot
    from .panels import KINDS
    kinds = [k for k in (pc.get("kinds") or ["split2", "grid4", "split3", "columns3"]) if k in KINDS] or ["split2"]
    mode = pc.get("mode", "mixed")
    max_n = int(pc.get("max", 2))
    step_beats = 1 if beat_len >= 0.38 else 2
    out = list(segs)
    count, i = 0, (1 if short else 2)
    budget = avail - (len(segs) - 2)  # spare shots beyond one per remaining cut
    while i < len(out) - (1 if short else 2) and count < max_n:
        sg = out[i]
        if sg.get("panel") or sg["level"] == "calm" or sg.get("role") in ("hook", "peak", "ending") or _stable_rand("panel", i, sg["out_start"]) >= use:
            i += 1
            continue
        kind = kinds[int(_stable_rand("kind", i) * len(kinds)) % len(kinds)]
        n = len(layout_rects(kind))
        m = mode if mode in ("reveal", "cycle") else ("cycle" if count % 2 else "reveal")
        steps = n + (n if m == "cycle" else 1)
        need = steps * step_beats * beat_len
        j, total = i, 0.0
        while j < len(out) - 1 and total < need * 0.95 and out[j].get("role") not in ("hook", "peak", "ending"):
            total += out[j]["dur"]
            j += 1
        if total < (n + 0.5) * step_beats * beat_len:
            i += 1
            continue
        extra_needed = (n * (2 if m == "cycle" else 1)) - (j - i)
        if extra_needed > budget:
            if m == "cycle" and n - (j - i) <= budget:
                m = "reveal"
                extra_needed = n - (j - i)
            else:
                i += 1
                continue
        budget -= max(0, extra_needed)
        merged = {"out_start": out[i]["out_start"], "dur": round(sum(x["dur"] for x in out[i:j]), 4),
                  "level": "intense" if any(x["level"] == "intense" for x in out[i:j]) else "medium",
                  "panel": kind, "pmode": m, **({"role": out[i]["role"]} if out[i].get("role") else {})}
        out[i:j] = [merged]
        count += 1
        i += 3  # leave some full-screen shots between panel moments
    if count:
        log(f"{count} split-screen moment(s): " + ", ".join(f"{x['panel']} ({x['pmode']})" for x in out if x.get("panel")))
    return out, beat_len


# --------------------------------------------------------------- transitions
DEFAULT_PALETTE = {"calm": ["dissolve", "leak", "blur"], "medium": ["whip", "zoom_in", "blur"],
                   "intense": ["flash", "zoom_in", "whip", "spin", "glitch"]}


def _stable_rand(*parts) -> float:
    import hashlib
    h = hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


def _flat_colours(thumb: str | None, n: int = 3) -> list[list[int]]:
    """A few flat colours from a picture's own palette (its most colourful clusters, softened): the plain grounds
    a person is set against."""
    import cv2
    im = cv2.imread(str(thumb)) if thumb else None
    if im is None:
        return [[214, 132, 84], [128, 196, 140], [150, 150, 152]][:n]
    px = cv2.cvtColor(cv2.resize(im, (48, 48)), cv2.COLOR_BGR2RGB).reshape(-1, 3).astype(np.float32)
    _, lab, cen = cv2.kmeans(px, 6, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3,
                             cv2.KMEANS_PP_CENTERS)
    sat = cen.max(1) - cen.min(1)
    cols = [cen[k] for k in np.argsort(-sat)[:n]]
    return [[int(v) for v in np.clip(0.75 * c + 0.25 * c.mean() + 18, 0, 255)] for c in cols]


FACING = ("selfie", "toward camera", "towards camera", "to camera", "at the camera", "at camera", "facing",
          "posing", "pose", "smiling", "portrait", "waving")


def facing_camera(shot: dict) -> float:
    """How sure we are a person in the shot faces the camera: the AI's words for what they do (a selfie, walking
    toward the camera, posing), and a face the face detector finds in the thumbnail. 0 = no sign."""
    a = shot.get("ai") or {}
    words = " ".join(str(x) for x in ((a.get("people") or {}).get("activity"), a.get("note"), a.get("description"))
                     ).lower()
    v = 1.0 if any(w in words for w in FACING) else 0.0
    if shot.get("thumb"):
        import cv2
        from .nodes import _faces
        im = cv2.imread(str(shot["thumb"]))
        if im is not None:
            sc = 480 / max(im.shape[:2])
            faces = _faces(cv2.resize(im, (int(im.shape[1] * sc), int(im.shape[0] * sc))))
            if any(f[2] * f[3] > 0.002 for f in faces):
                v += 1.0
    return v


def backdrop_items(mode: str, seg: dict, shots: list[dict], used: set, beats: int) -> list:
    """What goes behind the person, one per beat: other places of the trip (one picture per landmark, no people)
    or flat colours from the shot's own palette."""
    if mode == "colour":
        thumb = next((s.get("thumb") for s in shots if s["id"] == seg.get("shot_id")), None)
        cols = _flat_colours(thumb)
        return [cols[k % len(cols)] for k in range(beats)]
    from .story import has_people, landmark
    seen, items = set(), []
    for s in sorted(shots, key=lambda s: -_quality(s)):
        if not s.get("thumb") or s["id"] in used or has_people(s) or not (s.get("ai") or {}).get("usable", True):
            continue
        m = landmark(s) or s["id"]
        if m not in seen:
            seen.add(m)
            items.append(s["thumb"])
        if len(items) >= beats:
            break
    return items


MOVING = ("walk", "run", "toward", "towards", "approach", "up to", "jump", "driving", "cycling", "hiking")


def _stays_put(s: dict) -> float:
    """A person who holds their place in a still frame (posing, sitting, smiling at the camera) rather than walking
    up to it: what the memory swarm opens on, so the face stays in frame while the pictures fly."""
    a = s.get("ai") or {}
    act = str((a.get("people") or {}).get("activity") or "").lower()
    return ((0.8 if a.get("motion") == "static" else 0.0) - (1.2 if any(w in act for w in MOVING) else 0.0)
            + (0.4 if a.get("shot_size") in ("close", "medium") else 0.0))


def _open_on_face(segs: list[dict], shots: list[dict], style: dict, every: float, still: bool = False) -> bool:
    """The swap opening (motion.backdrop_first): the first slot becomes the best clip of a person facing the
    camera, big in frame and long enough to hold the slot, the way these reels open on someone framing the shot.
    still: one who stays put in a still frame (the memory swarm)."""
    from .story import has_people
    s0 = segs[0]
    if s0.get("panel") or float(s0["dur"]) < 3 * every:
        return False
    used = {s.get("shot_id") for s in segs[1:]}

    def big(s):
        b = (s.get("ai") or {}).get("subject_box") or subject_for(s)
        if isinstance(b, (list, tuple)) and len(b) == 4:  # the AI's box comes as [x0, y0, x1, y1]
            b = dict(zip(("x0", "y0", "x1", "y1"), b))
        try:
            return (float(b["x1"]) - float(b["x0"])) * (float(b["y1"]) - float(b["y0"]))
        except (KeyError, TypeError, ValueError):
            return 0.0
    from .config import CANVAS
    pool = [s for s in shots if s.get("kind") == "video" and has_people(s) and s["id"] not in used
            and s["t1"] - s["t0"] >= float(s0["dur"]) * 0.8 and (s.get("ai") or {}).get("usable", True)
            and (float(s.get("w") or 1) >= float(s.get("h") or 1)) == CANVAS.horizontal]  # (the head stays in frame)
    pool = [s for s in pool if big(s) >= 0.05]  # the person big enough in frame for the swap to read
    pool = sorted(pool, key=lambda s: -(_quality(s) + 1.5 * min(big(s), 0.3) * 10))[:40]
    scored = [(facing_camera(s), s) for s in pool]
    best = max(scored, key=lambda x: (x[0] + (_stays_put(x[1]) if still else 0.0),
                                      _quality(x[1]) + 1.5 * min(big(x[1]), 0.3) * 10), default=(0, None))
    if not best[1] or best[0] <= 0:
        return False
    e, _ = _entry_for(best[1], {"out_start": s0["out_start"], "dur": s0["dur"], "level": s0["level"]}, style, 0)
    for k in ("trans_out", "trans_dur", "trans_params", "role", "idx", "drop", "beats"):
        if k in s0:
            e[k] = s0[k]
    segs[0] = e
    log(f"swap opening: {best[1]['id']} ({(best[1].get('ai') or {}).get('people', {}).get('activity') or 'a person facing the camera'})")
    return True


def plan_backdrops(segs: list[dict], shots: list[dict], style: dict, beat_len: float,
                   at: list[int] | None = None) -> list[int]:
    """The person stays, the world behind them changes (motion.backdrop: places, colour or both): a held shot of a
    person gets, on each beat, a picture of another place of the trip (or a flat colour from its own palette) behind
    them; its last beat is its real background again. The opening person shot gets the places, a later one colour."""
    want = (style.get("motion") or {}).get("backdrop")
    modes = ["places", "colour"] if want in (True, "both") else [str(want)]
    every = beat_len if beat_len >= 0.3 else 2 * beat_len  # a new place on every beat (every other on fast songs)
    if (style.get("motion") or {}).get("backdrop_first") and _open_on_face(segs, shots, style, every):
        segs[0]["backdrop"] = {"mode": modes[0], "every": round(every, 4), "items": backdrop_items(
            modes[0], segs[0], shots, {s.get("shot_id") for s in segs}, max(1, int(float(segs[0]["dur"]) / every) - 1))}
        modes = modes[1:]
        if not modes:
            return [0]

    def size(s):  # how much of the frame the subject (the person) fills
        b = s.get("subject") or {}
        return (float(b.get("x1", 0)) - float(b.get("x0", 0))) * (float(b.get("y1", 0)) - float(b.get("y0", 0)))
    cand = [i for i, s in enumerate(segs) if s.get("people") and s.get("kind") == "video" and not s.get("panel")
            and float(s["dur"]) >= 3 * every and not s.get("mosaic") and size(s) >= 0.03
            and (at is None or i in at)]   # (at: the slots the effects director chose)
    cand = sorted(cand, key=lambda i: -size(segs[i]))[:2]   # the person big in frame: the swap reads
    cand.sort()
    used = {s.get("shot_id") for s in segs}
    done = [0] if segs[0].get("backdrop") else []
    cand = [i for i in cand if not segs[i].get("backdrop")]
    for mode, i in zip(modes, cand[:1] + cand[-1:] if len(cand) > 1 else cand):
        beats = max(1, int(float(segs[i]["dur"]) / every) - 1)
        items = backdrop_items(mode, segs[i], shots, used, beats)
        if items:
            segs[i]["backdrop"] = {"mode": mode, "items": items, "every": round(every, 4)}
            done.append(i)
    return done


def mark_stabilize(segs: list[dict], by_id: dict, style: dict) -> int:
    """Which shots are stabilised (stabilize.py, style `shots.stabilize`): in `auto`, a shaky or handheld clip in a
    calm or held moment (an opening hold, a beatless stretch, a calm section, the breath before the payoff, a shot
    held 2.5 s or more), where a wobble reads as a mistake; `on`, every shaky or handheld clip; `off`, none. Never
    a shot given an added camera shake (the shake is the point there)."""
    from . import stabilize
    mode = str((style.get("shots") or {}).get("stabilize", "auto")).lower()
    n = 0
    for e in segs:
        e.pop("stabilize", None)
        sh = by_id.get(e.get("shot_id")) or {}
        if mode == "off" or e.get("panel") or e.get("kind") != "video" or e.get("shake") or e.get("ref_shake"):
            continue
        need = stabilize.needs_it(sh)
        if need < 1.0:
            continue
        calm = (e.get("hold") or e.get("beatless") or e.get("breath") or e.get("level") == "calm"
                or float(e.get("dur", 0)) >= 2.5 or float(e.get("speed", 1) or 1) < 0.9)
        if mode == "on" or calm:
            e["stabilize"] = True
            n += 1
    if n:
        log(f"stabilise: {n} shaky shot(s) ({stabilize.method()})")
    return n


def trip_pictures(segs: list[dict], shots: list[dict]) -> list[dict]:
    """Good shots of the trip the reel doesn't show, one per moment and per landmark (the photo wall and the
    camera roll show the trip, not Half Dome three times), best first."""
    used = {s.get("shot_id") for s in segs}
    from .diversity import scene_groups
    ok = [s for s in sorted(shots, key=lambda s: -_quality(s)) if s.get("thumb") and s["id"] not in used
          and s.get("ai", {}).get("usable", True)]
    from .story import landmark
    groups, seen, pool = scene_groups(ok) if ok else {}, set(), []
    marks = {landmark(s) for s in shots if s["id"] in used} - {""}
    for s in ok:
        g, m = groups.get(s["id"], s["id"]), landmark(s)
        if g in seen or (m and m in marks):
            continue
        seen.add(g)
        if m:
            marks.add(m)
        pool.append(s)
    return pool


def plan_roll(segs: list[dict], shots: list[dict], at: int, beat: float = 0.5) -> int | None:
    """The camera-roll opener on slot `at`: the phone's grid of the trip's photos scrolls and slows, and the cell
    holding this shot opens to fill the screen (motion.camera_roll). Takes about two beats, at least 0.9 s, and
    never more than half the shot. Returns the slot, or None."""
    if not 0 <= at < len(segs) or segs[at].get("panel"):
        return None
    # a camera roll holds everything: the trip's other moments first, then any good shot (the reel's own too)
    cells: list[str] = []
    for s in trip_pictures(segs, shots) + sorted(shots, key=lambda s: -_quality(s)):
        if s.get("thumb") and s["thumb"] not in cells and s.get("id") != segs[at].get("shot_id"):
            cells.append(s["thumb"])
        if len(cells) >= 30:
            break
    if len(cells) < 6:
        return None
    dur = float(segs[at]["dur"])
    d = max(0.9, 2 * beat)
    while d > 1.6:
        d /= 2
    d = min(d, 0.55 * dur)
    if d < 0.8:
        return None
    cols = 3
    target = cols * 3 + 1   # the middle of the fourth row: there are pictures above it to scroll past
    segs[at]["roll"] = {"cells": cells, "target": target, "cols": cols,
                        "dur": round(d, 3)}
    return at


def plan_mosaic(segs: list[dict], shots: list[dict], style: dict, at: int | None = None) -> int | None:
    """The photo wall: one shot near the middle of the reel (one with a person, held at least 1.5 s) gets the
    cells round its subject filled with little pictures of other shots from the trip (motion.mosaic). The subject
    keeps its cells clear. Returns the slot, or None."""
    from .config import CANVAS
    from .motion import grid_shape
    g = (style.get("motion") or {}).get("grid") or {}
    cols = int(g.get("cols", 8)) if isinstance(g, dict) else 8
    c, r = grid_shape(CANVAS.w, CANVAS.h, cols)
    total = sum(float(s["dur"]) for s in segs)
    cand = [i for i, s in enumerate(segs) if 0 < i < len(segs) - 1 and not s.get("panel") and float(s["dur"]) >= 1.5
            and not s.get("backdrop") and (at is None or i == at)]   # (at: the slot the effects director chose)
    if not cand:
        return None
    k = min(cand, key=lambda i: (not segs[i].get("people"), abs(float(segs[i]["out_start"]) + float(segs[i]["dur"]) / 2
                                                                 - 0.5 * total)))
    pool = trip_pictures(segs, shots)
    if not pool:
        return None
    sb = segs[k].get("subject_out") or {}
    sy = (float(sb.get("y0", 0.3)) + float(sb.get("y1", 0.8))) / 2
    cells = {}
    n = 0
    for ri in range(r):
        for ci in range(c):
            x, y = (ci + 0.5) / c, (ri + 0.5) / r
            if ((x - 0.5) / 0.24) ** 2 + ((y - sy) / 0.3) ** 2 < 1.0:  # the subject's cells stay clear
                continue
            if _stable_rand("mos", k, ri, ci) < 0.55:  # about half the cells: a wall with gaps, not a carpet
                cells[str(ri * c + ci)] = pool[n % len(pool)]["thumb"]
                n += 1
    segs[k]["mosaic"] = {"cells": cells, "cols": cols, "seed": k}
    return k


def plan_swarm(segs: list[dict], shots: list[dict], style: dict, at: int | None = None) -> int | None:
    """The memory swarm (swarm.py): one shot of a person, held at least 2 s, gets a cloud of the trip's other
    pictures flying round them in depth (the opening by default: a year of memories before the recap starts).
    Returns the slot, or None."""
    sw = (style.get("motion") or {}).get("swarm")
    cfg = sw if isinstance(sw, dict) else {}
    if at is None and segs and not segs[0].get("people") and float(segs[0]["dur"]) >= 2.0:
        # a style's swarm opens the reel: on someone facing the camera, the way these recaps start
        _open_on_face(segs, shots, style, float(segs[0]["dur"]) / 3, still=True)
    cand = [i for i, s in enumerate(segs) if not s.get("panel") and float(s["dur"]) >= 2.0 and not s.get("mosaic")
            and not s.get("backdrop") and not s.get("page") and (at is None or i == at)]
    if not cand:
        return None
    # the first shot of a person among the first few, else the first long shot
    early = [i for i in cand if i <= 2 and segs[i].get("people")]
    k = at if at is not None else (early[0] if early else min(cand))
    pics = [s["thumb"] for s in trip_pictures(segs, shots)]
    if len(pics) < 24:   # a short trip: its other good shots too, then the reel's own
        used = set(pics) | {segs[k].get("thumb")}
        more = [s.get("thumb") for s in sorted(shots, key=lambda s: -_quality(s))
                if s.get("thumb") and s.get("ai", {}).get("usable", True)]
        pics += [t for t in more if t not in used and not used.add(t)]
    pics = pics[:int(cfg.get("pictures", 80))]
    if len(pics) < 6:
        return None
    sb = segs[k].get("subject_out") or segs[k].get("subject") or {}
    try:
        fx = (float(sb["x0"]) + float(sb["x1"])) / 2
        fy = float(sb["y0"]) + 0.18 * (float(sb["y1"]) - float(sb["y0"]))
    except (KeyError, TypeError, ValueError):
        fx, fy = 0.5, 0.4
    dur = float(segs[k]["dur"])
    segs[k]["swarm"] = {"cards": pics, "count": int(cfg.get("count", min(150, 60 + 15 * dur))), "seed": k,
                        "speed": float(cfg.get("speed", 1.1)), "face": [round(fx, 3), round(fy, 3)],
                        "exit": bool(cfg.get("exit", True))}
    return k


def plan_stamp(segs: list[dict], shots: list[dict], style: dict) -> dict | None:
    """The style's small mark held over the whole reel (text `stamp`): its text, or `year` = the year most of the
    reel was filmed in."""
    st = (style.get("text") or {}).get("stamp")
    if not st:
        return None
    st = {"text": st} if isinstance(st, str) else dict(st)
    text = str(st.get("text") or "year")
    if text == "year":
        by_id = {s["id"]: s for s in shots}
        years = [str((by_id.get(g.get("shot_id")) or {}).get("created") or "")[:4] for g in segs]
        years = [y for y in years if y.isdigit()]
        if not years:
            return None
        text = max(set(years), key=years.count)
    st["text"] = text
    return {k: v for k, v in st.items() if k in ("text", "size", "x", "y", "color", "alpha", "font")}


def fit_transition(e: dict, nxt: dict, name: str, tempo: float | None, beats: float | None = None,
                   side: int = 0, speed: float = 1.0) -> tuple[float, dict]:
    """(length, params) of a transition from e into nxt. A masked reveal (split, vsplit, iris) lasts whole beats
    (`beats`, default 2), keyframed on each, and may take both shots whole; the others their natural length."""
    from .motion import MASKS, NATURAL
    if name not in MASKS:
        own = {"tear": {"seed": side}, "cube": {"direction": ("left", "right")[side % 2]}}.get(name, {})
        return round(NATURAL.get(name, 0.4) * speed, 4), own
    bl = 60.0 / float(tempo) if tempo else 0.5
    room = min(float(e["dur"]), float(nxt["dur"]))
    n = float(beats or 2)
    while n > 1 and n * bl > room + 1e-3:
        n -= 1
    d = min(n * bl, room)
    frames = max(2, int(d * OUT_FPS / 2) * 2)
    steps = max(1, int(round(d / bl)))
    params = {"steps": steps}
    if name == "split":
        params["pivot"] = ("bl", "br", "tr", "tl")[side % 4]
    elif name == "vsplit":
        params["side"] = "bottom" if side % 3 != 2 else "top"
    elif name == "iris":
        params.update({"cx": 0.5, "cy": 0.45})
    elif name == "cells":  # spreads from a different spot each time
        params.update({"seed": side, "ox": round(0.2 + 0.6 * _stable_rand("ox", side), 3),
                       "oy": round(0.2 + 0.6 * _stable_rand("oy", side), 3)})
    return round(frames / OUT_FPS, 4), params


def choose_transitions(segs: list[dict], style: dict) -> None:
    """Decide the transition at every cut (stored on the outgoing segment as trans_out).

    - level changes (calm->intense etc.) and drops always get a transition
    - otherwise a style-set share of cuts ("density") get one, the rest are hard cuts on the beat
    - the transition is picked from the palette for the incoming section's energy, never the same
      one twice in a row, and shortened (or swapped for a short one) if the shots are too brief
    """
    from .motion import NATURAL, normalize
    tr = style.get("transitions", {})
    palette = tr.get("palette") or (None if tr.get("type") else DEFAULT_PALETTE)
    legacy = normalize(tr.get("type")) if not palette else None
    if not palette:  # old style files: one transition type + "at"
        palette = {k: [legacy or "dissolve"] for k in ("calm", "medium", "intense")}
        density = {"all": 1.0, "sections": 0.0, "none": 0.0}.get(tr.get("at", "none"), 0.0)
        force_sections = tr.get("at") in ("sections", "all")
    else:
        density = float(tr.get("density", 0.5))  # share of ordinary cuts that get a transition
        force_sections = tr.get("at", "sections") != "none"
    speed = float(tr.get("speed", 1.0) or 1.0)
    order = [normalize(x) for x in tr.get("order") or [] if normalize(x)]
    tempo = style.get("_tempo")
    last = None
    side = 0
    for i, e in enumerate(segs):
        e["trans_out"], e["trans_dur"], e["trans_params"] = None, 0.0, {}
        if i == len(segs) - 1:
            break
        nxt = segs[i + 1]
        if order:
            # the style runs its transitions in order through the reel (a run of line wipes, then circles...),
            # one on every cut, each fitted to the beat
            name = order[min(len(order) - 1, int(i * len(order) / max(1, len(segs) - 1)))]
            d, params = fit_transition(e, nxt, name, tempo or (60.0 * float(e.get("beats") or 1) / float(e["dur"])
                                                              if e.get("beats") else None),
                                       tr.get("beats"), side, speed)
            side += 1
            g = (style.get("motion") or {}).get("grid")
            if name == "cells" and g:
                params["cols"] = int(g.get("cols", 8) if isinstance(g, dict) else 8)
            e["trans_out"], e["trans_dur"], e["trans_params"] = name, d, params
            continue
        if e.get("beatless") and nxt.get("beatless"):
            # no beat to cut on (music.sections): most shots melt into the next with a long, soft dissolve
            if _stable_rand("flow", e["shot_id"], nxt["shot_id"], i) < max(0.6, density):
                d = min(NATURAL["dissolve"] * 1.6 * speed, 0.9 * min(e["dur"], nxt["dur"]))
                if d >= 0.3:
                    e["trans_out"], e["trans_dur"] = "dissolve", round(max(2, int(round(d * OUT_FPS / 2)) * 2) / OUT_FPS, 4)
                    last = "dissolve"
            continue
        if e.get("breath"):
            # the held breath before the climax: a clean cut on the hit (or a flash, if this style flashes)
            if nxt.get("drop") and "flash" in [normalize(x) for x in palette.get(nxt["level"], [])]:
                e["trans_out"], e["trans_dur"] = "flash", round(max(2, int(round(NATURAL["flash"] * speed * OUT_FPS / 2)) * 2) / OUT_FPS, 4)
            else:
                # micro-black: two to four black frames just before the payoff (the trailer editor's pre-hit
                # black), so the hit lands out of nothing. auto: after a real held breath into an intense payoff
                bo = str((style.get("motion") or {}).get("blackout", "auto")).lower()
                if bo in ("on", "true", "1") or (bo == "auto" and float(e["breath"]) >= 0.4
                                                 and nxt.get("level") == "intense" and e["dur"] >= 0.8):
                    e["black_tail"] = 4 if float(e["breath"]) >= 0.6 else 3
            continue
        changed = nxt["level"] != e["level"]
        want = (force_sections and (changed or nxt.get("drop"))) or \
            _stable_rand(e["shot_id"], nxt["shot_id"], i, *([style["shots"]["variant"]] if style.get("shots", {}).get("variant") else [])) < density
        if not want:
            last = None
            continue
        opts = [normalize(x) for x in palette.get(nxt["level"], [])]
        opts = [o for o in opts if o] or ["dissolve"]
        if nxt.get("drop"):
            opts = [o for o in opts if o in ("flash", "zoom_in", "spin", "glitch")] or opts
        if len(opts) > 1 and last in opts:
            opts = [o for o in opts if o != last]
        name = opts[int(_stable_rand("pick", e["shot_id"], nxt["shot_id"], i) * len(opts)) % len(opts)]
        d = NATURAL.get(name, 0.4) * speed
        room = 0.9 * min(e["dur"], nxt["dur"])  # window is centred on the cut: d/2 into each shot
        if d > room:
            if room >= NATURAL["flash"] * speed:
                d = room
            else:
                continue
        frames = max(2, int(round(d * OUT_FPS / 2)) * 2)  # even -> handles are whole frames
        params = {}
        if name == "whip":
            params["direction"] = ["left", "right", "up", "left"][side % 4]
            side += 1
        elif name == "spin":
            params["clockwise"] = bool(side % 2)
            side += 1
        elif name == "glitch":
            params["seed"] = i
        e["trans_out"], e["trans_dur"], e["trans_params"] = name, round(frames / OUT_FPS, 4), params
        last = name


def _behind_wanted(style: dict) -> bool:
    from .typo import PRESETS
    loc = style["text"].get("location") or {}
    val = loc.get("behind")
    if val is None:
        val = PRESETS.get(str(style["text"].get("preset", "bold")), PRESETS["bold"])["location"].get("behind", "off")
    return str(val).lower() in ("auto", "on", "true")


def add_location_overlays(plan: dict, shots_by_id: dict, places: dict[str, str], style: dict,
                          override: str | None = None) -> None:
    cfg = style["text"]["location"]
    mode = cfg.get("mode", "first")
    want_d = float(cfg.get("duration", 2.6))
    hook_end = max([o["start"] + o["duration"] for o in plan["overlays"] if o["type"] == "hook"] or [0.0])
    want_coords = cfg.get("coords", True)
    behind = _behind_wanted(style)
    segs = plan["segments"]

    def gps_of(seg):
        g = shots_by_id.get(seg["shot_id"], {}).get("gps")
        return [round(g[0], 2), round(g[1], 2)] if (g and want_coords) else None

    def slot(after: float, seg_from: int = 0):
        """(start, duration, segment). For a title tucked behind the skyline, the title must
        start with a shot and end with it (another shot's skyline would re-cut the letters)."""
        if behind:
            for seg in segs[seg_from:]:
                if seg["out_start"] + 0.01 >= after and seg["dur"] >= 1.5 and not seg.get("panel"):
                    return seg["out_start"] + 0.05, min(want_d, seg["dur"] - 0.12), seg
        st = max(after, segs[seg_from]["out_start"] + 0.15 if seg_from else after)
        # don't start a title on a split screen: move it to the next full-screen shot
        for x in segs:
            if x["out_start"] <= st < x["out_start"] + x["dur"] and x.get("panel"):
                st = x["out_start"] + x["dur"] + 0.05
        seg = next((x for x in segs if x["out_start"] <= st < x["out_start"] + x["dur"]), segs[-1])
        return st, min(want_d, plan["duration"] - st - 0.3), seg

    if override:
        st, du, seg = slot(hook_end + 0.25 if hook_end else 0.4)
        gps = gps_of(seg) or next((gps_of(x) for x in segs if gps_of(x)), None)
        if du > 0.8:
            plan["overlays"].append({"type": "location", "text": override, "start": round(st, 3), "gps": gps,
                                     "duration": round(du, 3)})
        return
    if mode == "off":
        return
    last = None
    for i, seg in enumerate(segs):
        name = places.get(seg.get("shot_id"))
        if not name or name == last:
            continue
        prev_end = max([o["start"] + o["duration"] for o in plan["overlays"]] or [0.0])
        st, du, at = slot(max(seg["out_start"], prev_end + 0.25 if prev_end else 0.0), i)
        if st > plan["duration"] - 1.5 or du < 0.8:
            break
        if at is not seg:  # the title moved (off a split screen, after other text): name the shot it is over
            name = places.get(at.get("shot_id"))
            if not name or name == last:
                continue
        plan["overlays"].append({"type": "location", "text": name, "start": round(st, 3), "gps": gps_of(at),
                                 "duration": round(du, 3)})
        last = name
        if mode == "first":
            break