"""The memory swarm (swarm.py): the trip's pictures flying round a person in depth, and the year stamp."""
import cv2
import numpy as np

from tripshots import fxlib, planedit, planner, swarm


def _pics(tmp_path, n=8):
    out = []
    for i in range(n):
        p = tmp_path / f"p{i}.jpg"
        cv2.imwrite(str(p), np.full((60, 90, 3), (30 + 25 * i, 200 - 20 * i, 120), np.uint8))
        out.append(str(p))
    return out


def test_cards_fly_in_depth_pass_behind_the_person_and_rush_past_at_the_end(tmp_path):
    pics = swarm.load_cards(_pics(tmp_path) + [str(tmp_path / "missing.jpg")])
    assert len(pics) == 8 and pics[0][0].shape[:2] == (60, 90) and len(pics[0]) > 1   # a small pyramid each
    w, h, dur = 320, 180, 3.0
    cards = swarm.field(len(pics), 80, dur, seed=3, face=(0.5, 0.4), aspect=w / h)
    assert len(cards) == 80 and cards == swarm.field(len(pics), 80, dur, seed=3, face=(0.5, 0.4), aspect=w / h)
    frame = np.zeros((h, w, 3), np.uint8)
    mid = swarm.draw(frame, cards, pics, 1.0, dur)
    assert mid.shape == frame.shape and (mid.max(-1) > 20).mean() > 0.05          # pictures on screen
    # the person (a block in the middle, its own colour) stays in front of the cards behind them
    mask = np.zeros((h, w), np.float32)
    mask[40:180, 130:190] = 1.0
    person = frame.copy()
    person[mask > 0] = (250, 0, 250)
    held = swarm.draw(person, cards, pics, 1.0, dur, mask=mask, person=person)
    front = swarm.draw(person, cards, pics, 1.0, dur, mask=mask, person=person, depth=0.0)   # all cards behind
    assert (front[mask > 0] == (250, 0, 250)).all()
    assert (held[mask > 0] == (250, 0, 250)).all(-1).mean() > 0.5
    # the camera moves faster at the end: every card has gone past by the last frame
    assert swarm._travel(dur, dur, 1.1, True) > swarm._travel(dur, dur, 1.1, False) + 1.0
    assert (swarm.draw(frame, cards, pics, 0.0, 0.1, exit=False).max(-1) > 20).mean() > 0.02
    assert swarm.draw(frame, [], pics, 1.0, dur) is frame


def test_the_year_stamp_sits_still_in_the_middle(tmp_path):
    frame = np.zeros((180, 320, 3), np.uint8)
    out = swarm.draw_stamp(frame.copy(), {"text": "2026", "size": 40})
    ys, xs = np.nonzero(out.max(-1) > 128)
    assert len(xs) and abs(xs.mean() - 160) < 12 and abs(ys.mean() - 90) < 12
    assert swarm.draw_stamp(frame, {"text": ""}) is frame
    shots = [{"id": "A", "created": "2026-03-01T10:00:00"}, {"id": "B", "created": "2026-05-01T10:00:00"},
             {"id": "C", "created": "2025-12-30T10:00:00"}]
    segs = [{"shot_id": i} for i in "ABC"]
    assert planner.plan_stamp(segs, shots, {"text": {"stamp": {"text": "year", "size": 30}}}) == {"text": "2026", "size": 30}
    assert planner.plan_stamp(segs, shots, {"text": {"stamp": "Summer"}}) == {"text": "Summer"}
    assert planner.plan_stamp(segs, shots, {"text": {}}) is None


def test_the_swarm_goes_on_an_early_held_shot_of_a_person_and_can_be_switched(tmp_path):
    paths = _pics(tmp_path, 10)
    shots = [{"id": f"S{i}", "thumb": p, "ai": {"score": 7}, "metrics": {}, "kind": "photo",
              "created": f"2026-10-{i + 1:02d}T10:00:00"} for i, p in enumerate(paths)]
    segs = [{"shot_id": "S0", "thumb": paths[0], "dur": 1.0, "out_start": 0.0},
            {"shot_id": "S1", "thumb": paths[1], "dur": 3.0, "out_start": 1.0, "people": True},
            {"shot_id": "S2", "thumb": paths[2], "dur": 1.0, "out_start": 4.0}]
    k = planner.plan_swarm(segs, shots, {"motion": {"swarm": {"speed": 1.4}}})
    sw = segs[1]["swarm"]
    assert k == 1 and len(sw["cards"]) >= 6 and sw["speed"] == 1.4 and not segs[0].get("swarm")
    assert paths[1] not in sw["cards"]                                  # not the shot it flies round
    # the director: offered on that shot only, set up within range, and taken off again
    plan = {"segments": [dict(s) for s in segs], "tempo": 120}
    for s in plan["segments"]:
        s.pop("swarm", None)
    el = fxlib.eligible(plan, {})
    assert el["swarm"] == [2]
    got = fxlib.check_moves([{"id": "memory_swarm", "shots": [2], "settings": {"speed": 9, "count": 100}}],
                            {"_eligible": el})
    assert got[0]["settings"] == {"speed": 1.8, "count": 100.0}
    fxlib.apply_moves(plan, got, shots)
    assert plan["segments"][1]["swarm"]["count"] == 100 and fxlib.moves_on(plan["segments"][1]) == ["memory_swarm"]
    assert fxlib.remove_move(plan, 2, "memory_swarm") and "swarm" not in plan["segments"][1]
    assert fxlib.eligible(plan, {"motion": {"swarm": True}})["swarm"] == []   # the style does it already
