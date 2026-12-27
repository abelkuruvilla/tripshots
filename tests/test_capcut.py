"""The CapCut project: what is written, where, and that it leaves everything else alone."""
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import capcut_player
from tripshots import capcut, handoff, motion
from tripshots.util import ReelError


@pytest.fixture
def timeline(tmp_path):
    f = tmp_path / "red.png"
    Image.new("RGB", (400, 200), (200, 30, 30)).save(f)
    top = tmp_path / "top.png"
    Image.new("RGBA", (108, 108), (0, 200, 0, 255)).save(top)
    shot = {"kind": "photo", "file": f, "w": 400, "h": 200, "in": 0.0, "speed": 1.0, "media_dur": None, "fill": None,
            "audio": False, "transition": {"name": "whip", "dur": 0.3, "params": {}}}
    here = {"t": 0.0, "x": 540, "y": 960, "k": 9.6, "rot": 0.0}
    text = {"type": "hook", "text": "Día 1 🏔\nPeaks", "start": 0.0, "dur": 1.0, "size": 108.0, "font": None,
            "color": (255, 210, 60), "tracking": 0.0, "x": 270, "y": 480}
    return {"w": 1080, "h": 1920, "fps": 30, "duration": 2.0, "notes": [], "audio": [],
            "clips": [{**shot, "start": 0.0, "dur": 1.0, "keys": [here]},
                      {**shot, "start": 1.0, "dur": 1.0, "keys": [here, {**here, "t": 1.0, "x": 640, "k": 10.6}]}],
            "overlays": [{"name": "top", "file": top, "kind": "photo", "start": 0.5, "dur": 1.0, "w": 108, "h": 108,
                          "x": 810, "y": 480, "k": 1.0}],
            "texts": [text, {**text, "start": 0.5, "text": "Second"}]}


def _segments(d, kind):
    return [t["segments"] for t in d.info["tracks"] if t["type"] == kind]


def test_compose_places_what_we_drew(timeline, tmp_path):
    d = capcut.compose(timeline, str)
    main, over = _segments(d, "video")
    assert [s["target_timerange"] for s in main] == [{"start": 0, "duration": 1_000_000},
                                                     {"start": 1_000_000, "duration": 1_000_000}]
    assert {k["property_type"] for k in main[1]["common_keyframes"]} == {"KFTypePositionX", "UNIFORM_SCALE"}
    assert over[0]["clip"]["transform"] == {"x": 0.5, "y": 0.5}          # up is plus, in half frames
    (tmp_path / "draft_info.json").write_text(json.dumps(d.info))
    fr = capcut_player.frame(capcut_player.load(tmp_path), 0.7)
    assert tuple(fr[960, 540]) == (200, 30, 30) and tuple(fr[480, 810]) == (0, 200, 0)
    assert tuple(fr[480, 750]) == (200, 30, 30)                         # 108 px wide, so it ends before 750
    # everything a segment points at is there, and every clip is in the project's media list
    ids = {m["id"] for v in d.info["materials"].values() for m in v}
    media = {m["id"] for m in d.media.values()}
    for t in d.info["tracks"]:
        for s in t["segments"]:
            assert {s["material_id"], *s["extra_material_refs"]} <= ids
    assert all(m["local_material_id"] in media for m in d.info["materials"]["videos"])


def test_texts_can_be_retyped(timeline):
    d = capcut.compose(timeline, str)
    assert [len(t) for t in _segments(d, "text")] == [1, 1]              # they overlap: a track each
    c = json.loads(d.info["materials"]["texts"][0]["content"])
    assert c["text"] == "Día 1 🏔\nPeaks"
    assert c["styles"][0]["range"] == [0, 14]                            # counted as CapCut does (UTF-16)
    assert c["styles"][0]["fill"]["content"]["solid"]["color"] == [1.0, 0.8235, 0.2353]


def test_every_transition_has_a_match():
    for name in motion.TRANSITIONS:
        if name != "cut":
            assert capcut.transition_for(name), name
    assert capcut.transition_for("whip", {"direction": "up"})[0] == "Vertical Blur"
    assert capcut.transition_for("spin", {"clockwise": False})[0] == "Anti-CW Swirl"


def test_the_last_transition_is_dropped_and_the_first_sits_on_its_clip(timeline):
    d = capcut.compose(timeline, str)
    tr = d.info["materials"]["transitions"]
    assert [(t["name"], t["duration"]) for t in tr] == [("Horizontal Blur", 300_000)]
    assert tr[0]["id"] in _segments(d, "video")[0][0]["extra_material_refs"]


def _own_project(root: Path, name="mine", **info):
    p = root / name
    p.mkdir()
    shape = json.loads(capcut.SHAPES.read_text())["draft"]
    shape.update(new_version="185.0.0", platform={**shape["platform"], "app_version": "9.9.0", "os": "mac"},
                 tracks=[{"secret": 1}], **info)
    (p / "draft_info.json").write_text(json.dumps(shape))
    return p


def _export(monkeypatch, timeline, tmp_path, root, **kw):
    def build(plan, work, folder, **k):
        for row in timeline["clips"] + timeline["overlays"]:
            f = folder / Path(row["file"]).name
            f.write_bytes((tmp_path / f.name).read_bytes())
            row["file"] = f
        return timeline
    monkeypatch.setattr(handoff, "build", build)
    monkeypatch.setattr("tripshots.pipeline.load_plan", lambda p: ({}, tmp_path))
    return capcut.export(tmp_path / "trip.plan.json", drafts=root, **kw)


def test_export_adds_a_project_and_touches_nothing_else(monkeypatch, timeline, tmp_path):
    monkeypatch.setattr(capcut, "running", lambda: False)
    root = tmp_path / "drafts"
    root.mkdir()
    mine = _own_project(root)
    before = (mine / "draft_info.json").read_bytes()
    entry = {"draft_id": "A", "draft_name": "mine", "draft_fold_path": str(mine), "tm_duration": 5, "new_field": "x",
             "tm_draft_cloud_user_id": -1}
    (root / capcut.INDEX).write_text(json.dumps({"all_draft_store": [entry], "draft_ids": 1, "root_path": "r"}))
    r = _export(monkeypatch, timeline, tmp_path, root)
    folder = Path(r["folder"])
    d = capcut_player.load(folder)
    assert r["project"] == "trip" and r["capcut"] == "9.9.0" and d["new_version"] == "185.0.0"
    assert "secret" not in json.dumps(d)                                  # its settings, not its content
    assert all(Path(m["path"]).exists() and folder in Path(m["path"]).parents for m in d["materials"]["videos"])
    store = json.loads((root / capcut.INDEX).read_text())["all_draft_store"]
    assert store[1] == entry and store[0]["draft_name"] == "trip" and store[0]["new_field"] == ""
    assert store[0]["tm_draft_cloud_user_id"] == -1 and store[0]["tm_duration"] == 2_000_000
    assert (mine / "draft_info.json").read_bytes() == before
    timeline["clips"], timeline["overlays"] = timeline["clips"][:1], []
    timeline["clips"][0]["file"] = tmp_path / "red.png"
    assert _export(monkeypatch, timeline, tmp_path, root)["project"] == "trip (2)"
    assert sorted(p.name for p in root.iterdir() if p.is_dir()) == ["mine", "trip", "trip (2)"]


def test_a_damaged_list_is_left_alone(monkeypatch, timeline, tmp_path):
    monkeypatch.setattr(capcut, "running", lambda: False)
    root = tmp_path / "drafts"
    root.mkdir()
    (root / capcut.INDEX).write_text("{not json")
    r = _export(monkeypatch, timeline, tmp_path, root)
    assert r["listed"] is False and (root / capcut.INDEX).read_text() == "{not json"
    assert any("make a small project" in n for n in r["notes"])


def test_clear_reasons(monkeypatch, tmp_path):
    monkeypatch.delenv("TRIPSHOTS_CAPCUT_DRAFTS", raising=False)
    monkeypatch.setattr(capcut, "_places", lambda: [tmp_path / "nowhere"])
    with pytest.raises(ReelError, match="Install CapCut"):
        capcut.export(tmp_path / "trip.plan.json")
    assert capcut.status()["ready"] is False
    monkeypatch.setattr(capcut, "running", lambda: True)
    with pytest.raises(ReelError, match="Quit it first"):
        capcut.export(tmp_path / "trip.plan.json", drafts=tmp_path)
    assert not list(tmp_path.iterdir())


def test_simplify_keeps_the_path():
    fr = [{"t": i / 30, "x": 540 + 200 * np.sin(i / 20), "y": 960.0, "k": 1.0, "rot": 0.0} for i in range(90)]
    ks = handoff.simplify(fr)
    assert 3 <= len(ks) < 20 and ks[0] is fr[0] and ks[-1] is fr[-1]
    x = np.interp([f["t"] for f in fr], [k["t"] for k in ks], [k["x"] for k in ks])
    assert np.abs(x - [f["x"] for f in fr]).max() <= 4
    assert len(handoff.simplify([{**fr[0], "t": i / 30} for i in range(30)])) == 1


def test_what_arrives_finished():
    s = {"out_start": 1.0, "dur": 1.0}
    assert handoff.baked_why({}, s) is None
    assert handoff.baked_why({}, {**s, "panel": "split2"}) == "a split screen"
    assert handoff.baked_why({}, {**s, "page": {"title": "x"}}) is None   # no page layout in the plan
    assert handoff.baked_why({"freeze": {"t": 1.5, "dur": 0.6}}, s)
    assert handoff.baked_why({"freeze": {"t": 2.0, "dur": 0.6}}, s) is None
