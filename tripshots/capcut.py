"""A reel as a CapCut project, to finish by hand: clips, crops, zooms, transitions, words and sound all editable.

    tripshots capcut NAME.plan.json              # -> a new project on CapCut's home screen

CapCut has no import for projects. It keeps each one as a folder of plain JSON in its drafts folder, so this writes
such a folder: the media TripShots prepared (handoff.py) and the timeline that places it. The format is not
documented and moves with the app, so the settings that say which CapCut wrote a project are copied from the newest
project CapCut itself saved there. A project is only ever added, never changed.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from .util import ReelError, log, read_json, write_json

US = 1_000_000
# How many pixels tall CapCut's text size 1 is on a frame 1080 wide. CapCut doesn't say; an estimate.
TEXT_PX = 10.8
SHAPES = Path(__file__).with_name("schemas") / "capcut_draft.json"
INDEX = "root_meta_info.json"

# our transitions -> CapCut's free ones: (name, resource id, effect id, it overlaps the two clips)
_T = {
    "mix": ("Mix", "6724845717472416269", "CE454E9E-9C57-43c5-9E80-B46A6A495D10", True),
    "black": ("Black Fade", "6724239388189921806", "7CBE3442-7B48-4a73-9391-C74FB7580D30", False),
    "white": ("White Flash", "6724845376098013708", "B5F63066-4B98-4c8a-B4AD-1398E1D313F2", False),
    "blur": ("Blur", "6916426617455645186", "C5F81057-B249-4f1c-9F80-050CE6C2B25C", False),
    "radial": ("Radial Blur", "7215489792597824001", "53E34B82-8CA8-483f-BBE9-EB36EFD0EE1B", False),
    "hblur": ("Horizontal Blur", "7451535587812594193", "63C1D344-D734-4945-A2D8-867AE7559ABC", True),
    "vblur": ("Vertical Blur", "7140916992118100482", "6A89818E-BB6F-4246-AE07-8AFE7313E55D", False),
    "in": ("Pull in", "6724226861666144779", "E27206B3-FFA0-4ea4-B6E7-44350CED4574", False),
    "out": ("Pull Out", "6724226338418332167", "39411271-04D8-40f1-9DF9-1E0A7DA5CF64", False),
    "cw": ("CW Swirl", "6941282502480761346", "E5BF0039-EC93-4529-8D4C-6922E16246B4", False),
    "ccw": ("Anti-CW Swirl", "6941282383836484098", "B3E4C41E-A7F3-4463-8A7B-35D5CB32AB50", False),
    "glitch": ("Glitch", "6724866446842663431", "E082978D-EAC4-49e3-A1FC-7BAB68290FA6", False),
    "rgb": ("RGB Glitch", "7480389949041200390", "7C44F868-52C9-4b15-9F96-E7316A9A3DE9", True),
    "beam": ("Light Beam", "6983988935890309634", "6C2B6DA1-DDD0-4a27-9D87-15857C68B656", False),
    "burn": ("Burn", "7091576396731912705", "5F342C77-D6E5-4f9c-8B28-3236EA47CE38", False),
    "clock": ("Clock wipe", "6851775006418932238", "2C82254C-9BDD-4190-9CA7-F2D2B7BB65D9", False),
    "mosaic": ("Mosaic", "6724866519022440967", "D3BFC8FC-0F55-4ff6-9424-BCE5740E4D2B", False),
    "shake": ("Shake 3", "7252670515926536705", "33EED074-6860-488a-9C94-D5B8F07C1CA6", True),
    "flip": ("Flip", "6848792278710882824", "280B7887-CD12-466f-B32C-D3595AC99805", False),
    "shutter": ("Shutter", "6885172292339372546", "DD95C8CA-D8BB-4167-8FAA-94576CB16563", False),
    "ripple": ("Distortion", "7169838836304843265", "CC11E10F-A87D-442d-AD26-83C7037C728B", False),
    "stretch": ("Stretch", "7250006074781078017", "9BEE0F74-29E9-4ebe-A433-6C085B00451F", True),
    "gradient": ("Gradient Wipe", "6923134021744464386", "DDA0714D-730D-499d-AED1-05BA6455ED35", False),
    "film": ("Vintage Screening", "7242576260310766082", "8E23FB8D-17B8-4f6a-BE23-2EEE4D3F159D", True),
    "cube": ("Cube", "7429600601161338117", "BF8E9B01-A671-4a5a-B617-A1F18500B76A", False),
    "slide": ("Slide", "6757982416649851399", "AF0D3666-48D3-4ff0-B836-EB93B174A74A", False),
    "page": ("Page Turning", "6747979085894390279", "5E3BB33E-87AD-4b41-9222-C32D9A6D9D57", False),
    "dots": ("Dots Right", "6858191541706428941", "CFE7F1A0-ED26-4ca7-93FA-E72E8B148E49", False),
    "blocks": ("Blocks", "6724866346569437710", "5509169E-345F-471c-AF3A-7E6B045BCA8D", False),
    "hslice": ("Horizontal Slice", "7090080817849831938", "8FA54E1C-722C-49d7-A47F-5CE5910D46AA", True),
    "vslice": ("Vertical Slices", "7090080890201575938", "DC0BFFDA-FF8D-4ace-B01D-E412DE76AE96", True),
    "hopen": ("Open Horizontally", "6724492948144132621", "9A3770E3-2F40-479e-A344-09D9D7378362", False),
    "vopen": ("Open Vertically", "6726711903684399619", "92F83B7A-AD64-4514-A75A-D1D36686DB9A", False),
    "iris": ("Circular Slices II", "7320530650979635713", "0B97966C-1F8F-4d87-BD53-22902ABFEE62", True),
    "left": ("Left", "6726711499676455435", "9CA0C177-8A1D-410c-9D37-7F6606CD5BB5", False),
    "right": ("Right", "6724227599616184836", "C3D52822-B616-4e73-9588-AAED851B6CF9", False),
    "up": ("Up", "6724846395116753416", "19845B95-29A4-46a4-9E8D-9863FBA84E01", False),
}
# the closest thing CapCut has to each of ours
TRANSITIONS = {
    "dissolve": "mix", "fade": "mix", "dip": "black", "flash": "white", "blur": "blur", "whip": "hblur",
    "zoom_in": "in", "zoom_out": "out", "spin": "cw", "glitch": "glitch", "rgb": "rgb", "leak": "beam",
    "burn": "burn", "clock": "clock", "pixel": "mosaic", "shake": "shake", "flip": "flip", "blinds": "shutter",
    "ripple": "ripple", "stretch": "stretch", "luma": "gradient", "film": "film", "cube": "cube", "card": "slide",
    "push": "left", "wipe": "gradient", "zoomblur": "radial", "dots": "dots", "cells": "blocks", "tear": "page",
    "polaroid": "slide", "mirror": "flip", "slats": "vslice", "stripes": "hslice", "split": "vopen",
    "vsplit": "hopen", "curtain": "hopen", "frame": "vopen", "iris": "iris", "diamond": "iris",
}


def transition_for(name: str, params: dict | None = None) -> tuple | None:
    """CapCut's transition for one of ours (up or down whips blur upwards, a counter-clockwise spin turns that way)."""
    from .motion import normalize
    n = normalize(name)
    p = params or {}
    key = TRANSITIONS.get(n or "")
    if n == "whip" and p.get("direction") in ("up", "down"):
        key = "vblur"
    elif n == "spin" and p.get("clockwise") is False:
        key = "ccw"
    elif n == "push" and p.get("direction") in ("right", "up"):
        key = p["direction"]
    return _T[key] if key else None


# ================================================================== where CapCut keeps its projects
def _places() -> list[Path]:
    home = Path.home()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        return [base / "CapCut/User Data/Projects/com.lveditor.draft"]
    return [home / "Movies/CapCut/User Data/Projects/com.lveditor.draft",
            home / "Library/Containers/com.lemon.lvoverseas/Data/Movies/CapCut/User Data/Projects/com.lveditor.draft"]


def drafts_dir(override: str | Path | None = None) -> Path:
    """CapCut's projects folder, or a clear reason why there is none."""
    given = override or os.environ.get("TRIPSHOTS_CAPCUT_DRAFTS")
    if given:
        p = Path(given).expanduser().resolve()
        if not p.is_dir():
            raise ReelError(f"no such folder: {p}")
        return p
    for p in _places():
        if p.is_dir():
            return p
    raise ReelError("CapCut has no projects folder on this computer. Install CapCut for desktop, open it once and make "
                    "a small project, quit it, then try again. (Projects kept elsewhere? Pass --drafts FOLDER.)")


def running() -> bool:
    try:
        if sys.platform == "win32":
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CapCut.exe"], capture_output=True, text=True,
                                 timeout=10).stdout
            return "CapCut.exe" in out
        return subprocess.run(["pgrep", "-x", "CapCut"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def donor(root: Path) -> dict | None:
    """The newest project CapCut saved here that can be read: {file, draft, meta}. New CapCut versions refuse
    projects that carry another version's settings, so ours borrows them."""
    found = []
    for d in root.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        for name in ("draft_info.json", "draft_content.json"):
            f = d / name
            if f.is_file():
                found.append((f.stat().st_mtime, f))
                break
    for _, f in sorted(found, reverse=True):
        if (f.parent / "tripshots.json").exists():
            continue  # one of ours: it proves nothing about the app
        try:
            draft = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # encrypted or damaged
        if isinstance(draft, dict) and isinstance(draft.get("platform"), dict) and "tracks" in draft:
            meta = read_json(f.parent / "draft_meta_info.json")
            return {"file": f.name, "draft": draft, "meta": meta if isinstance(meta, dict) else None}
    return None


def status(drafts: str | Path | None = None) -> dict:
    """Is there a CapCut to hand a project to?"""
    try:
        root = drafts_dir(drafts)
    except ReelError as e:
        return {"ready": False, "why": str(e), "drafts": None, "version": None, "running": False}
    d = donor(root)
    return {"ready": True, "why": None, "drafts": str(root), "running": running(),
            "version": (d["draft"]["platform"].get("app_version") if d else None)}


# ================================================================== the timeline as CapCut writes it
def _id() -> str:
    return str(uuid.uuid4()).upper()


def _us(t: float) -> int:
    """Seconds on the frame grid, in CapCut's microseconds."""
    return int(round(round(float(t) * 30) * US / 30))


class Draft:
    """One project being written: its timeline, its list of media, and helpers that add to both."""

    def __init__(self, w: int, h: int, fps: int, seed: dict | None = None):
        self.shape = json.loads(SHAPES.read_text(encoding="utf-8"))
        self.w, self.h = w, h
        self.info = copy.deepcopy(self.shape["draft"])
        self.meta = copy.deepcopy(self.shape["meta"])
        self.file = "draft_content.json" if sys.platform == "win32" else "draft_info.json"
        if seed:
            self.file = seed["file"]
            for k, v in seed["draft"].items():   # the settings of the CapCut that is installed, not its content
                if k not in ("id", "name", "path", "tracks", "materials", "keyframes", "keyframe_graph_list",
                             "relationships", "cover", "retouch_cover", "static_cover_image_path", "group_container",
                             "extra_info", "time_marks", "mutable_config", "lyrics_effects", "duration",
                             "function_assistant_info"):
                    self.info[k] = copy.deepcopy(v)
            for k in seed["draft"].get("materials") or {}:
                self.info["materials"].setdefault(k, [])
        else:
            for k in ("platform", "last_modified_platform"):
                self.info[k]["os"] = "windows" if sys.platform == "win32" else "mac"
        ratio = {(9, 16): "9:16", (16, 9): "16:9", (4, 3): "4:3", (3, 4): "3:4", (1, 1): "1:1"}
        r = next((v for (a, b), v in ratio.items() if abs(w * b - h * a) < 0.01 * w * b), "original")
        self.info.update(id=_id(), name="", duration=0, fps=float(fps), tracks=[], create_time=0, update_time=0,
                         canvas_config={**self.info["canvas_config"], "ratio": r, "width": w, "height": h,
                                        "background": None})
        self.media: dict[str, dict] = {}

    # -- pieces
    def add(self, kind: str, **values) -> str:
        """A small material (speed, canvas, fade...) and its id."""
        m = {**copy.deepcopy(self.shape["extras"].get(kind, {})), **values, "id": _id()}
        self.info["materials"].setdefault(kind, []).append(m)
        return m["id"]

    def _media(self, path: str, kind: str, dur: int, w: int = 0, h: int = 0) -> str:
        """The file's entry in the project's media list."""
        if path not in self.media:
            now = time.time()
            self.media[path] = {**copy.deepcopy(self.shape["media"]), "id": str(uuid.uuid4()), "file_Path": path,
                                "extra_info": Path(path).name, "metetype": kind, "duration": dur, "width": w,
                                "height": h, "create_time": int(now), "import_time": int(now),
                                "import_time_ms": int(now * US), "roughcut_time_range": {"start": 0, "duration": dur}}
        return self.media[path]["id"]

    def track(self, kind: str, name: str = "") -> dict:
        t = {**copy.deepcopy(self.shape["track"]), "id": _id(), "type": kind, "name": name,
             "is_default_name": not name}
        self.info["tracks"].append(t)
        return t

    def _segment(self, track: dict, material: str, start: int, dur: int, refs: list[str], **values) -> dict:
        s = {**copy.deepcopy(self.shape["segment"]), "id": _id(), "material_id": material, "extra_material_refs": refs,
             "target_timerange": {"start": start, "duration": dur},
             "track_render_index": self.info["tracks"].index(track), **values}
        track["segments"].append(s)
        return s

    # -- what goes on the timeline
    def picture(self, track: dict, path: str, c: dict, start: int, dur: int, layer: int = 0) -> dict:
        """A clip or a photo. c: {kind, w, h, in, speed, media_dur, keys [{t, x, y, k, rot}], fill, audio}."""
        photo = c["kind"] == "photo"
        speed = float(c.get("speed") or 1.0)
        length = 3 * 3600 * US if photo else int(round(float(c["media_dur"]) * US))
        src = int(round(dur * speed))
        begin = 0 if photo else max(0, min(int(round(float(c.get("in") or 0) * US)), length - src))
        m = {**copy.deepcopy(self.shape["video"]), "id": _id(), "type": "photo" if photo else "video", "path": path,
             "material_name": Path(path).name, "width": c["w"], "height": c["h"], "duration": length,
             "has_audio": bool(c.get("audio")),
             "local_material_id": self._media(path, "photo" if photo else "video", 5 * US if photo else length,
                                              c["w"], c["h"])}
        self.info["materials"]["videos"].append(m)
        refs = [self.add("speeds", speed=speed), self.add("placeholder_infos"),
                self.add("canvases", **({"type": "canvas_blur", "blur": 0.375} if c.get("fill") == "blur" else {})),
                self.add("sound_channel_mappings"), self.add("material_colors"), self.add("vocal_separations")]
        # CapCut's scale 1 is the whole picture just fitting the frame; places are in half frames, up is plus
        fit = min(self.w / c["w"], self.h / c["h"])
        at = [{"t": f["t"], "x": (f["x"] / self.w - 0.5) * 2, "y": (0.5 - f["y"] / self.h) * 2, "s": f["k"] / fit,
               "r": f.get("rot") or 0.0} for f in c["keys"]]
        f0 = at[0]
        clip = {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": round(f0["r"], 4),
                "scale": {"x": round(f0["s"], 6), "y": round(f0["s"], 6)},
                "transform": {"x": round(f0["x"], 6), "y": round(f0["y"], 6)}}
        keys = []
        if len(at) > 1:
            for prop, k in (("KFTypePositionX", "x"), ("KFTypePositionY", "y"), ("UNIFORM_SCALE", "s"),
                            ("KFTypeRotation", "r")):
                v = [f[k] for f in at]
                if max(v) - min(v) < (0.01 if k == "r" else 1e-4):
                    continue
                keys.append({"id": _id(), "material_id": "", "property_type": prop, "keyframe_list": [
                    {"id": _id(), "curveType": "Line", "graphID": "", "left_control": {"x": 0.0, "y": 0.0},
                     "right_control": {"x": 0.0, "y": 0.0}, "time_offset": min(dur, _us(f["t"])),
                     "values": [round(f[k], 6)]} for f in at]})
        return self._segment(track, m["id"], start, dur, refs, clip=clip, common_keyframes=keys, speed=speed,
                             source_timerange={"start": begin, "duration": src}, render_index=layer,
                             volume=0.0)   # a clip's own sound is there to turn up

    def transition(self, seg: dict, t: tuple, dur: int) -> None:
        name, resource, effect, overlap = t
        seg["extra_material_refs"].append(self.add(
            "transitions", type="transition", name=name, resource_id=resource, effect_id=effect, duration=dur,
            is_overlap=overlap, platform="all", category_id="", category_name="", path="", request_id=""))

    def text(self, track: dict, t: dict, start: int, dur: int, font: str) -> dict:
        size = round(t["size"] / TEXT_PX * 1080 / min(self.w, self.h), 2)
        rgb = [round(c / 255, 4) for c in t["color"]]
        words = t["text"]
        style = {"fill": {"alpha": 1.0, "content": {"render_type": "solid", "solid": {"alpha": 1.0, "color": rgb}}},
                 "font": {"id": "", "path": font}, "size": size, "range": [0, len(words.encode("utf-16-le")) // 2]}
        m = {**copy.deepcopy(self.shape["text"]), "id": _id(), "font_path": font, "font_size": size,
             "text_size": int(round(size * 2)), "text_color": "#%02X%02X%02X" % tuple(t["color"]),
             "content": json.dumps({"text": words, "styles": [style]}, ensure_ascii=False, separators=(",", ":")),
             "line_max_width": 1.0,   # the lines are already broken where they should be
             "letter_spacing": round(t.get("tracking", 0) / max(1.0, t["size"]), 4), "has_shadow": True,
             "shadow_color": "#000000", "shadow_alpha": 0.5}
        self.info["materials"]["texts"].append(m)
        clip = {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0,
                "scale": {"x": 1.0, "y": 1.0},
                "transform": {"x": round((t["x"] / self.w - 0.5) * 2, 6), "y": round((0.5 - t["y"] / self.h) * 2, 6)}}
        i = self.info["tracks"].index(track)
        return self._segment(track, m["id"], start, dur, [self.add("material_animations")], clip=clip,
                             render_index=14000 + i, source_timerange=None, enable_lut=False, enable_adjust=False,
                             hdr_settings=None)

    def sound(self, track: dict, path: str, a: dict, start: int, dur: int) -> dict:
        length = int(round(float(a["media_dur"]) * US))
        begin = max(0, min(int(round(float(a["in"]) * US)), length - 1))
        dur = min(dur, length - begin)
        m = {**copy.deepcopy(self.shape["audio"]), "id": _id(), "path": path, "name": a["name"], "duration": length,
             "local_material_id": self._media(path, "music", length)}
        self.info["materials"]["audios"].append(m)
        refs = [self.add("speeds", speed=1.0), self.add("placeholder_infos"), self.add("sound_channel_mappings"),
                self.add("vocal_separations")]
        if a.get("fade_in") or a.get("fade_out"):
            refs.append(self.add("audio_fades", type="audio_fade", fade_type=0,
                                 fade_in_duration=int(a.get("fade_in", 0) * US),
                                 fade_out_duration=int(min(a.get("fade_out", 0), dur / US) * US)))
        gain = round(float(a.get("gain", 1.0)), 4)
        return self._segment(track, m["id"], start, dur, refs, clip=None, uniform_scale=None, hdr_settings=None,
                             enable_lut=False, enable_adjust=False, volume=gain, last_nonzero_volume=gain,
                             source_timerange={"start": begin, "duration": dur})

    # -- the folder
    def write(self, folder: Path, final: Path, name: str, duration: int) -> None:
        self.info["duration"] = duration
        now = int(time.time() * US)
        groups = self.meta["draft_materials"]
        next(g for g in groups if g["type"] == 0)["value"] = list(self.media.values())
        self.meta.update(draft_id=_id(), draft_name=name, draft_fold_path=final.as_posix(),
                         draft_root_path=str(final.parent), tm_draft_create=now, tm_draft_modified=now,
                         tm_duration=duration,
                         draft_timeline_materials_size_=sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()))
        for f, data in ((self.file, self.info), ("draft_meta_info.json", self.meta)):
            (folder / f).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _free_track(tracks: list[tuple[dict, int]], start: int, new) -> int:
    """Pieces that overlap in time need tracks of their own: the first one free at `start`."""
    for i, (_, end) in enumerate(tracks):
        if start >= end:
            return i
    tracks.append((new(), 0))
    return len(tracks) - 1


def compose(tl: dict, where, seed: dict | None = None) -> Draft:
    """A handoff timeline as a CapCut draft. `where(file)` gives the path the project will hold the file at."""
    d = Draft(tl["w"], tl["h"], tl["fps"], seed)
    main = d.track("video")
    for i, c in enumerate(tl["clips"]):
        a, b = _us(c["start"]), _us(c["start"] + c["dur"])
        seg = d.picture(main, where(c["file"]), c, a, b - a)
        t = c.get("transition")
        if t and i + 1 < len(tl["clips"]):
            to = transition_for(t["name"], t.get("params"))
            room = min(c["dur"], tl["clips"][i + 1]["dur"])
            if to:
                d.transition(seg, to, _us(max(2 / 30, min(float(t["dur"]) or 0.4, room * 0.9))))
    over: list[tuple[dict, int]] = []
    for o in tl["overlays"]:
        a, b = _us(o["start"]), _us(o["start"] + o["dur"])
        i = _free_track(over, a, lambda: d.track("video", "over the picture"))
        tr = over[i][0]
        d.picture(tr, where(o["file"]), {"speed": 1.0, "in": 0.0, "media_dur": o["dur"], **o,
                                         "keys": [{"t": 0.0, "x": o["x"], "y": o["y"], "k": o["k"]}]},
                  a, b - a, layer=i + 1)
        over[i] = (tr, b)
    words: list[tuple[dict, int]] = []
    pics: list[tuple[dict, int]] = []
    for t in tl["texts"]:
        a, b = _us(t["start"]), _us(t["start"] + t["dur"])
        if b <= a:
            continue
        if t.get("image"):
            i = _free_track(pics, a, lambda: d.track("video", "text"))
            tr = pics[i][0]
            d.picture(tr, where(t["image"]), {"kind": "photo", "w": t["w"], "h": t["h"],
                                              "keys": [{"t": 0.0, "x": t["x"], "y": t["y"], "k": 1.0}]}, a, b - a,
                      layer=100 + i)
            pics[i] = (tr, b)
        else:
            i = _free_track(words, a, lambda: d.track("text"))
            tr = words[i][0]
            d.text(tr, t, a, b - a, where(t["font"]) if t.get("font") else "")
            words[i] = (tr, b)
    for a in tl["audio"]:
        d.sound(d.track("audio", a["name"] if not a.get("music") else ""), where(a["file"]), a, _us(a["start"]),
                _us(a["dur"]))
    return d


# ================================================================== the export
def _register(root: Path, final: Path, d: Draft) -> bool:
    """Put the project on CapCut's home screen: a new entry in its list, shaped like the ones already there."""
    idx = root / INDEX
    entry = {"draft_cover": (final / "draft_cover.jpg").as_posix(), "draft_is_invisible": False,
             "draft_is_ai_shorts": False, "draft_new_version": "", "draft_timeline_materials_size": 0}
    data = {"all_draft_store": [], "draft_ids": 0, "root_path": root.as_posix()}
    if idx.exists():
        try:
            data = json.loads(idx.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            log("CapCut's project list can't be read, so it was left alone: CapCut may list the project itself")
            return False
        if not isinstance(data, dict) or not isinstance(data.get("all_draft_store", []), list):
            return False
        bak = idx.with_name(INDEX + ".tripshots.bak")
        shutil.copyfile(idx, bak)
    store = data.setdefault("all_draft_store", [])
    like = next((e for e in store if isinstance(e, dict) and e.get("draft_id")), None)
    if like:   # keep this version's fields, but none of that project's own facts
        blank = {str: "", bool: False, int: 0, float: 0.0}
        entry = {**{k: ([] if isinstance(v, list) else {} if isinstance(v, dict) else blank.get(type(v)))
                    for k, v in like.items()}, **entry}
        for k, v in like.items():   # -1 means "never in the cloud"
            if v == -1:
                entry[k] = -1
    m = d.meta
    entry.update(draft_id=m["draft_id"], draft_name=m["draft_name"], draft_fold_path=m["draft_fold_path"],
                 draft_root_path=m["draft_root_path"], draft_json_file=(final / d.file).as_posix(),
                 draft_cover=(final / "draft_cover.jpg").as_posix(), tm_draft_create=m["tm_draft_create"],
                 tm_draft_modified=m["tm_draft_modified"], tm_draft_removed=0, tm_duration=m["tm_duration"],
                 draft_timeline_materials_size=m["draft_timeline_materials_size_"])
    store.insert(0, entry)
    if isinstance(data.get("draft_ids"), int):
        data["draft_ids"] += 1
    write_json(idx, data)
    return True


def _name(root: Path, want: str) -> str:
    want = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", want).strip(" .") or "TripShots reel"
    name, n = want, 2
    while (root / name).exists():
        name, n = f"{want} ({n})", n + 1
    return name


def _cover(plan_path: Path, name: str, first: Path, out: Path) -> None:
    from PIL import Image

    from .util import ffmpeg_base, run
    src = next((f for f in (plan_path.with_name(name + ".cover.jpg"),) if f.exists()), None)
    if src is None and first.suffix == ".mp4":
        run(ffmpeg_base() + ["-i", str(first), "-frames:v", "1", str(out)])
        src = out
    with Image.open(src or first) as im:
        im = im.convert("RGB")
        im.thumbnail((720, 1280))
        im.save(out, quality=88)


def export(plan_path: Path, name: str | None = None, drafts: str | Path | None = None, colour: str = "graded",
           text_as: str = "text", workers: int = 2) -> dict:
    """Write a reel as a new CapCut project. Returns {project, folder, clips, texts, notes, ...}."""
    from . import handoff
    from .pipeline import load_plan
    if text_as not in ("text", "image"):
        raise ReelError("text: text or image")
    root = drafts_dir(drafts)
    if running():
        raise ReelError("CapCut is open. Quit it first: it only finds new projects when it starts, and it would "
                        "overwrite its project list.")
    seed = donor(root)
    plan_path = Path(plan_path).resolve()
    plan, work = load_plan(plan_path)
    reel = plan_path.name.replace(".plan.json", "")
    for old in root.glob(".tripshots-*"):   # an export that was stopped half way
        if time.time() - old.stat().st_mtime > 6 * 3600:
            shutil.rmtree(old, ignore_errors=True)
    tmp = Path(tempfile.mkdtemp(prefix=".tripshots-", dir=root))
    try:
        media = tmp / "media"
        media.mkdir()
        tl = handoff.build(plan, work, media, colour=colour, text_as=text_as, workers=workers)
        name = _name(root, name or reel)
        final = root / name
        d = compose(tl, lambda f: (final / Path(f).relative_to(tmp)).as_posix(), seed)
        try:
            _cover(plan_path, reel, tl["clips"][0]["file"], tmp / "draft_cover.jpg")
        except (OSError, ReelError):
            pass   # the home screen shows an empty tile
        d.write(tmp, final, name, _us(tl["duration"]))
        write_json(tmp / "tripshots.json", {"made_by": "TripShots", "plan": str(plan_path), "notes": tl["notes"]})
        if running():
            raise ReelError("CapCut was opened while its project was being made. Quit it and run this again.")
        os.chmod(tmp, 0o755)
        tmp.rename(final)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
    listed = _register(root, final, d)
    notes = list(tl["notes"])
    if not seed:
        notes.append("CapCut had no project of its own here to take its settings from. If it won't open this one, make "
                     "a small project in CapCut, quit it, and export again")
    size = sum(f.stat().st_size for f in final.rglob("*") if f.is_file())
    log(f"CapCut project: {name} ({len(tl['clips'])} clips, {len(tl['texts'])} texts, {size / 1e6:.0f} MB)")
    for n in notes:
        log(f"  - {n}")
    return {"project": name, "folder": str(final), "clips": len(tl["clips"]), "texts": len(tl["texts"]),
            "sounds": len(tl["audio"]), "listed": listed, "mb": round(size / 1e6), "notes": notes,
            "capcut": seed["draft"]["platform"].get("app_version") if seed else None}
