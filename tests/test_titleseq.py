"""The title sequence (titleseq.py, letters3d.py): three drawn acts and a year in hollow 3D digits."""
import cv2
import numpy as np
import pytest

from tripshots import letters3d as L3
from tripshots import motion, planedit, titleseq
from tripshots.config import load_style

W, H = 320, 180


def _pic(tmp_path, k):
    im = np.full((240, 360, 3), (40 + 5 * k % 200, 200 - 4 * k % 190, 30 + 9 * k % 220), np.uint8)
    cv2.circle(im, (180, 120), 50, (255, 255, 255), -1)
    p = tmp_path / f"p{k}.jpg"
    cv2.imwrite(str(p), im)
    return str(p)


def _shots(tmp_path, n=40):
    out = []
    for k in range(n):
        p = _pic(tmp_path, k)
        out.append({"id": f"S{k:03d}", "kind": "photo", "src": p, "still": p, "thumb": p, "sig": f"sig{k}", "w": 360,
                    "h": 240, "t0": 0.0, "t1": None, "dur": None, "fps": None, "hdr": False, "gps": None,
                    "created": f"2025-{1 + k % 12:02d}-{1 + k % 27:02d}T10:00:00",
                    "metrics": {"sharp": 200, "bright": 0.5, "color": 30, "pan": 0, "shake": 0, "activity": 0},
                    "ai": {"score": 7 + (k % 5) * 0.3, "usable": True, "people": {"count": 0}, "tags": [f"t{k}"]}})
    return out


def _grid(dur=26.0, beat=0.5, drops=()):
    return {"duration": dur, "beats": [round(k * beat, 4) for k in range(int(dur / beat) + 1)], "beat_len": beat,
            "drops": list(drops), "peaks": []}


def test_digits_become_closed_wells_with_one_picture_per_stretch_of_wall():
    b = L3.block("2026")
    assert [lt["ch"] for lt in b.letters] == list("2026")
    assert not any(h for _, h in b.letters[1]["loops"])          # the 0 is one open well
    assert any(h for _, h in b.letters[3]["loops"])              # the 6 keeps its island
    assert all(0.1 < p["aspect"] < 2.2 for p in b.panels)
    for li, lt in enumerate(b.letters):                          # the walls go all the way round each letter
        ring = sum(np.linalg.norm(np.roll(p, -1, 0) - p, axis=1).sum() for p, _ in lt["loops"])
        assert sum(p["len"] for p in b.panels if p["letter"] == li) == pytest.approx(ring, rel=0.02)
    for d in "0123456789":
        assert L3.block(d).panels


def _look():
    return {"metal": (0.5, 0.5, 0.5), "lit": 1.0}


def test_the_camera_sees_the_far_wall_from_inside_and_the_block_from_outside():
    b = L3.block("2026")
    z = b.letters[1]
    cx = (z["x0"] + z["x1"]) / 2
    pics = {i: np.full((40, 60, 3), (10, 10, 200), np.uint8) for i in range(len(b.panels))}
    far = next(i for i, p in enumerate(b.panels) if p["letter"] == 1)
    pics[far] = np.full((40, 60, 3), (220, 20, 20), np.uint8)
    inside = L3.render(L3.Camera((cx, 0.3, 0.25), (cx, 0, 0.22), 0, 58, (0, 0, -1)), (W, H), b, pics, {}, _look())
    assert inside[H // 2, W // 2, 0] > 150 > inside[H // 2, W // 2, 2]
    mid = (b.box[0] + b.box[2]) / 2
    front = L3.render(L3.Camera((mid, 0.5, -4), (mid, 0.5, 0), 0, 36), (W, H), b, pics, {}, _look())
    assert front[4, 4].max() < 8                                 # nothing beside the block
    grey = (np.ptp(front.astype(int), axis=2) < 12) & (front.max(2) > 60)
    assert 0.1 < grey.mean() < 0.6                               # the metal round the digits


def test_the_second_word_stands_beside_the_year():
    b, w = L3.block("2026"), L3.word("RECAP")
    cam = L3.Camera((2.4, 0.5, -7), (2.4, 0.5, 0), 0, 38)
    alone = L3.render(cam, (W, H), b, {}, {}, _look())
    both = L3.render(cam, (W, H), b, {}, {}, _look(), w, {"move": (b.box[2] + 0.1, 0, 0)})
    assert (both[:, W * 5 // 8:] > 60).mean() > (alone[:, W * 5 // 8:] > 60).mean() + 0.05


def test_acts_start_on_beats_and_the_letters_on_a_drop():
    s = titleseq.slots(_grid(), {})
    assert [x["act"] for x in s] == ["flip", "lineup", "letters"]
    assert sum(x["dur"] for x in s) == pytest.approx(26.0, abs=1e-3)
    assert all((x["out_start"] / 0.5) % 1 == pytest.approx(0, abs=1e-6) for x in s)
    assert titleseq.slots(_grid(drops=[9.0]), {})[2]["out_start"] == 9.0
    m = titleseq.marks(16.0, [k * 0.5 for k in range(33)])
    assert m["out"] < m["glow"] < m["word"] < m["lock"] < m["end"] == 16.0


@pytest.fixture
def plan(tmp_path, monkeypatch):
    monkeypatch.setattr(titleseq, "cast_people", lambda *a, **k: [])
    style = load_style("year-title")
    segs = titleseq.build(_shots(tmp_path), _grid(), style, (1920, 1080))
    return {"segments": segs, "color": {}, "work": str(tmp_path), "duration": 26.0}


def test_without_a_person_the_line_up_gives_its_time_to_the_others(plan):
    kinds = [s["scene"]["kind"] for s in plan["segments"]]
    assert kinds == ["flip", "letters"] and sum(s["dur"] for s in plan["segments"]) == pytest.approx(26.0, abs=1e-3)
    let = plan["segments"][1]
    assert let["scene"]["year"] == "2025" and let["scene"]["word"] == "RECAP"
    n = len(L3.block("2025").panels)
    end = let["scene"]["marks"]["lock"]
    for t in (let["scene"]["marks"]["out"] + 0.1, end):          # every wall has a picture once the camera is out
        assert {w["panel"] for w in let["scene"]["walls"] if "panel" in w and w["t0"] <= t < w["t1"]} == set(range(n))
    assert all(0 <= w["clip"] < len(let["clips"]) for w in let["scene"]["walls"])


def test_scenes_are_drawn_and_play_faster_in_a_shorter_slot(plan):
    flip, let = plan["segments"]
    a, b = titleseq.preview(plan, flip, [0.3, 2.0], (W, H))
    assert a.shape == (H, W, 3) and np.abs(a.astype(int) - b).mean() > 8
    end, = titleseq.preview(plan, let, [let["dur"] - 1.0], (W, H))
    assert (end > 120).mean() > 0.05
    short = {**let, "dur": let["dur"] / 2}
    half, = titleseq.preview(plan, short, [short["dur"] - 0.5], (W, H))
    assert np.abs(half.astype(int) - end).mean() < 3


def test_line_up_steps_in_one_by_one(tmp_path, monkeypatch):
    im = np.full((400, 200, 3), 200, np.uint8)
    a = np.zeros((400, 200), np.float32)
    a[20:, 40:160] = 1
    monkeypatch.setattr(titleseq, "cutout", lambda c: {"rgb": im, "a": a, "face": (100.0, 70.0, 80.0)})
    sc = {"kind": "lineup", "dur": 5.0, "year": "2026", "people": [
        {"clip": i, "t": 0.4 + i, "name": f"PLACE {i}", "when": "May 2026"} for i in range(3)]}
    seg = {"scene": sc, "clips": [{}] * 3, "dur": 5.0}
    got = titleseq.preview({"color": {}, "work": str(tmp_path)}, seg, [0.3, 1.3, 3.3], (W, H))
    bright = [(g[:, :].min(2) > 120).mean() for g in got]
    assert bright[0] < bright[1] < bright[2]


def test_scene_words_people_and_colours_can_be_edited(plan):
    let = plan["segments"][1]
    assert "MY YEAR" in titleseq.edit(let, {"word": "MY YEAR", "handle": "@me"}) and let["scene"]["handle"] == "me"
    titleseq.edit(let, {"year": "2019"})
    assert {w["panel"] for w in let["scene"]["walls"] if "panel" in w} == set(range(len(L3.block("2019").panels)))
    who = {"scene": {"kind": "lineup", "people": [{"clip": i, "t": i, "name": str(i), "when": ""} for i in range(4)]}}
    titleseq.edit(who, {"person": 2, "name": "Kyoto"})
    titleseq.edit(who, {"person": 1, "remove": True})
    assert [(p["name"], p["t"]) for p in who["scene"]["people"]] == [("Kyoto", 0), ("2", 1), ("3", 2)]
    for bad in ({"person": 9, "name": "x"}, {"colors": {"accent": "red"}}, {"colors": {"nope": "#ffffff"}}, {}, {"word": "x"}):
        with pytest.raises(ValueError):
            titleseq.edit(who, bad)
    assert "scene" in (planedit.__doc__ or "")


def test_the_curtain_hides_the_cut():
    a, b = np.full((H, W, 3), 30, np.uint8), np.full((H, W, 3), 220, np.uint8)
    f = [motion.apply_transition("curtain", a, b, p).astype(int) for p in (0.0, 0.49, 0.51, 1.0)]
    assert np.abs(f[0] - a).max() < 2 and np.abs(f[3] - b).max() < 2
    assert np.abs(f[1] - f[2]).mean() < 45                       # (a plain cut here would jump by 190)


def test_an_upright_title_sequence_fills_the_screen(tmp_path, monkeypatch):
    from tripshots import framing, planner
    monkeypatch.setattr(titleseq, "cast_people", lambda *a, **k: [])
    style = load_style("year-title")
    style["frame"] = {**style["frame"], "output": "vertical"}
    try:
        plan = planner.build_plan(_shots(tmp_path), None, style)
        assert not (plan.get("frame") or {}).get("band")
        assert tuple((plan.get("frame") or {}).get("canvas") or (1080, 1920)) == (1080, 1920)
    finally:
        framing.set_canvas((1080, 1920))
        framing.set_frame(9 / 16)
