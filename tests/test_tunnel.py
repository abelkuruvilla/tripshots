"""The photo tunnel (tunnel.py, style `year-tunnel`): one unbroken shot of pictures streaming past a cut-out person."""
import json

import cv2
import numpy as np
import pytest
from test_titleseq import _grid
from test_titleseq import _shots as _alike

from tripshots import history, planedit, titleseq, tunnel
from tripshots.config import load_style
from tripshots.planner import build_plan
from tripshots.util import ReelError

W, H = 180, 320


def _shots(tmp_path, n=40):
    """n pictures that look nothing like each other."""
    out = _alike(tmp_path, n)
    for k, s in enumerate(out):
        small = np.random.default_rng(k).integers(60, 256, (4, 6, 3)).astype(np.uint8)
        cv2.imwrite(s["src"], cv2.resize(small, (360, 240), interpolation=cv2.INTER_CUBIC))
    return out


def _figure(arms=3.2):
    """A cut-out of somebody, as tunnel.figure returns it."""
    a = np.zeros((800, 700), np.float32)
    a[20:, 280:420] = 1
    if arms > 2:
        a[200:260, 20:680] = 1
    return {"a": a, "rgb": np.full((800, 700, 3), 90, np.uint8), "head": (350.0, 20.0), "arms": arms, "tall": 780}


@pytest.fixture
def cut(monkeypatch):
    """Cutting out always works, on every shot."""
    from tripshots import popout
    monkeypatch.setattr(popout, "have_cutout", lambda: True)
    monkeypatch.setattr(tunnel, "figure", lambda c: _figure())


def _with_person(shots, k=5, text="A man seen from behind with his arms outstretched", h=2000):
    s = shots[k]
    ai = {**s["ai"], "people": {"count": 1}, "caption": text, "subject_box": [0.1, 0.1, 0.9, 0.95]}
    return [*shots[:k], {**s, "h": h, "ai": ai}, *shots[k + 1:]]


def _plan(shots, tmp_path, style=None, dur=12.0):
    seg, = tunnel.build(shots, _grid(dur), style or load_style("year-tunnel"))
    return {"segments": [seg], "color": {}, "work": str(tmp_path), "duration": dur}


# ---------------------------------------------------------------- the wall
def test_every_picture_hangs_before_one_comes_back_and_the_best_hang_overhead():
    n = 96
    hung = tunnel.order(n, 24, 0)
    assert hung.shape == (24, tunnel.ROUND)
    assert set(hung[:n // tunnel.ROUND].ravel()) == set(range(n))
    flat = hung.ravel()
    for p in range(n):
        rows = np.nonzero((hung == p).any(1))[0]
        assert (np.diff(rows) >= 2).all()                        # never next to itself
    top, floor = hung[:, [0, tunnel.ROUND - 1]].mean(), hung[:, [7, 8]].mean()
    assert top < floor and flat.max() < n
    assert (tunnel.order(n, 24, 0) == hung).all() and (tunnel.order(n, 24, 1) != hung).any()


def test_few_pictures_still_fill_the_wall():
    assert set(tunnel.order(5, 10, 0).ravel()) == set(range(5))


def test_some_pictures_are_there_at_once_and_all_within_two_seconds():
    t = tunnel.arrivals(200, 0)
    assert 0.1 < (t < -0.1).mean() < 0.4                         # the first frame isn't a dark screen
    assert 0.4 < (t < 0.6).mean() < 0.8 and t.max() + 0.25 <= tunnel.FILL + 0.1


# ---------------------------------------------------------------- the words
@pytest.mark.parametrize("year,after,want", [("2026", "2027", ("202", "6", "7")), ("2029", "2030", ("20", "29", "30")),
                                             ("1999", "2000", ("", "1999", "2000")), ("2026", "", ("2026", "", ""))])
def test_only_the_digits_that_change_are_split(year, after, want):
    assert tunnel.split_year(year, after) == want
    lay, _ = tunnel._year_layer(year, after, 1080, 1920)
    xs = np.nonzero(lay.max(0) > 100)[0]
    assert 20 < xs[0] and xs[-1] < 1060                          # inside the frame


def test_the_counter_starts_at_one_and_holds_the_last_day():
    assert tunnel.day_at(0, 28, 365) == 1
    assert tunnel.day_at(27, 28, 365) == tunnel.day_at(28, 28, 365) == 365
    days = [tunnel.day_at(k / 30, 28, 365) for k in range(840)]
    assert days == sorted(days) and tunnel._days("2028") == 366 and tunnel._days("2026") == 365


# ---------------------------------------------------------------- the plan
def test_the_reel_is_one_slot_with_a_person(tmp_path, cut):
    seg = _plan(_with_person(_shots(tmp_path)), tmp_path)["segments"][0]
    sc = seg["scene"]
    assert (sc["kind"], sc["year"], sc["next"], sc["days"]) == ("tunnel", "2025", "2026", 365)
    assert seg["clips"][sc["figure"]]["shot_id"] == seg["shot_id"] == "S005" and seg["people"]
    assert seg["trans_out"] is None and seg["dur"] == 12.0
    assert titleseq.words_on(seg) == ["2025", "2026"]


def test_arms_out_from_behind_is_chosen_over_anyone_else(tmp_path, cut):
    shots = _with_person(_with_person(_shots(tmp_path), 9, "A man smiles at the camera"), 20)
    assert tunnel.cast_figure(shots, load_style("year-tunnel"))["shot_id"] == "S020"


def test_nobody_stands_there_when_nobody_can(tmp_path, monkeypatch, cut):
    style = load_style("year-tunnel")
    assert "figure" not in _plan(_shots(tmp_path), tmp_path)["segments"][0]["scene"]           # no person filmed
    shots = _with_person(_shots(tmp_path))
    off = {**style, "title_sequence": {**style["title_sequence"], "person": "off"}}
    assert "figure" not in _plan(shots, tmp_path, off)["segments"][0]["scene"]
    monkeypatch.setattr(tunnel, "figure", lambda c: None)                                       # a bad cut-out
    assert "figure" not in _plan(shots, tmp_path)["segments"][0]["scene"]


def test_a_face_counts_when_the_ai_never_looked(tmp_path, cut):
    shots = _shots(tmp_path)
    shots[3] = {**shots[3], "h": 2000, "ai": {}, "insight": {"faces": {"n": 1}}}
    assert tunnel.cast_figure(shots, load_style("year-tunnel"))["shot_id"] == "S003"


def test_too_little_footage_is_said_plainly(tmp_path):
    with pytest.raises(ReelError, match="at least 24"):
        tunnel.build(_shots(tmp_path, 10), _grid(), load_style("year-tunnel"))


def test_the_reel_is_as_long_as_asked_or_as_the_song():
    g = {**_grid(24.5), "music_start": 0.0}
    assert tunnel.whole(g, {"duration": 27.95}, 28)["duration"] == pytest.approx(27.9333, abs=1e-3)
    assert tunnel.whole(g, {"duration": 200}, 28)["duration"] == 28
    assert tunnel.whole(g, None, 15)["duration"] == 15


def test_the_whole_planner_makes_one_slot_and_other_styles_keep_theirs(tmp_path, cut):
    style = load_style("year-tunnel")
    plan = build_plan(_with_person(_shots(tmp_path)), None, style, 14.0, None)
    assert len(plan["segments"]) == 1 and plan["duration"] == pytest.approx(14.0, abs=0.04)
    assert not titleseq.unbroken(load_style("year-title")) and not titleseq.unbroken({})
    assert titleseq.unbroken(style)


# ---------------------------------------------------------------- the picture
def test_it_moves_at_one_speed_and_the_person_and_year_stand_still(tmp_path, cut):
    plan = _plan(_with_person(_shots(tmp_path)), tmp_path)
    a, b = titleseq.preview(plan, plan["segments"][0], [5.0, 5.2], (W, H))
    assert a.shape == (H, W, 3)
    diff = np.abs(a.astype(int) - b).mean(2)
    assert diff[:H // 3].mean() > 5                              # the pictures stream
    body = np.s_[int(0.72 * H):int(0.95 * H), W // 2 - 4:W // 2 + 4]
    assert a[body].max() < 45 and diff[body].max() <= 2          # a dark figure that stays
    row = 1 / tunnel.SPEED                                       # a row later every picture is where the next one was
    c, d = titleseq.preview(plan, {**plan["segments"][0]}, [5.0, 5.0 + row], (W, H))
    seam = lambda im: (im[:H // 3].max(2) < 40)                  # noqa: E731
    assert (seam(c) == seam(d)).mean() > 0.9


def test_the_year_is_white_and_the_counter_can_go(tmp_path):
    plan = _plan(_shots(tmp_path), tmp_path)
    seg = plan["segments"][0]
    on, = titleseq.preview(plan, seg, [6.0], (W, H))
    lay, _ = tunnel._year_layer("2025", "2026", W, H)
    assert on[lay > 250].min() > 235
    off, = titleseq.preview(plan, {**seg, "scene": {**seg["scene"], "days": 0}}, [6.0], (W, H))
    assert (on != off).any() and (on[int(0.48 * H):] == off[int(0.48 * H):]).all()


def test_a_shorter_slot_keeps_the_scene(tmp_path):
    plan = _plan(_shots(tmp_path), tmp_path)
    im, = titleseq.preview(plan, {**plan["segments"][0], "dur": 6.0}, [5.9], (W, H))
    assert im.mean() > 30


def test_pictures_that_are_gone_are_left_out(tmp_path):
    shots = _shots(tmp_path)
    plan = _plan(shots, tmp_path)
    for s in shots[:20]:
        (tmp_path / s["src"].rsplit("/", 1)[1]).unlink()
    im, = titleseq.preview(plan, plan["segments"][0], [5.0], (W, H))
    assert im.mean() > 30
    for s in shots[20:]:
        (tmp_path / s["src"].rsplit("/", 1)[1]).unlink()
    seg = plan["segments"][0]
    with pytest.raises(ReelError, match="drive"):
        titleseq.preview({**plan, "color": {"warmth": 0.1}}, seg, [5.0], (W, H))


# ---------------------------------------------------------------- the cut-out
def _mask(monkeypatch, m):
    from tripshots import popout
    im = np.full((*m.shape, 3), 120, np.uint8)
    monkeypatch.setattr(titleseq, "_picture", lambda c: (im, "k"))
    monkeypatch.setattr(popout, "subject_mask", lambda *a, **k: m)


def _body(h=1000, w=1000, x0=440, x1=560, y0=150, y1=900, arms=True):
    m = np.zeros((h, w), np.float32)
    m[y0:y1, x0:x1] = 1
    m[y0:y0 + 150, x0:x0 + (x1 - x0) // 4] = m[y0:y0 + 150, x1 - (x1 - x0) // 4:x1] = 0     # a head on shoulders
    m[y0 + 450:, (x0 + x1) // 2 - 20:(x0 + x1) // 2 + 20] = 0                               # and two legs
    if arms:
        m[y0 + 180:y0 + 230, x0 - 200:x1 + 200] = 1
    return m


def test_a_whole_person_is_accepted_and_their_arms_measured(monkeypatch):
    _mask(monkeypatch, _body())
    f = tunnel.figure({})
    assert f["arms"] > 3 and f["tall"] == pytest.approx(750, abs=3)
    _mask(monkeypatch, _body(arms=False))
    assert tunnel.figure({})["arms"] < 1.9


@pytest.mark.parametrize("m", [np.zeros((1000, 1000), np.float32),                  # nobody
                               _body(y0=0),                                         # no head
                               _body(y0=600),                                       # too small
                               _body(x0=100, x1=900, arms=False)])                  # a slab
def test_anything_else_is_refused(monkeypatch, m):
    _mask(monkeypatch, m)
    assert tunnel.figure({}) is None


# ---------------------------------------------------------------- changing it
def test_year_next_counter_and_person_can_be_edited(tmp_path, cut):
    shots = _with_person(_shots(tmp_path))
    seg = _plan(shots, tmp_path)["segments"][0]
    by = {s["id"]: s for s in shots}
    style = load_style("year-tunnel")
    n = len(seg["clips"])
    titleseq.edit(seg, {"year": "2028"}, by, style)
    assert (seg["scene"]["year"], seg["scene"]["next"], seg["scene"]["days"]) == ("2028", "2029", 366)
    titleseq.edit(seg, {"next": "", "counter": "off"}, by, style)
    assert seg["scene"]["next"] == "" and seg["scene"]["days"] == 0
    titleseq.edit(seg, {"counter": "on", "figure": "S009"}, by, style)
    assert seg["scene"]["days"] == 366 and seg["clips"][seg["scene"]["figure"]]["shot_id"] == "S009"
    assert len(seg["clips"]) == n
    titleseq.edit(seg, {"figure": "none"}, by, style)
    assert "figure" not in seg["scene"] and len(seg["clips"]) == n - 1


def test_a_bad_edit_changes_nothing(tmp_path, monkeypatch, cut):
    shots = _with_person(_shots(tmp_path))
    seg = _plan(shots, tmp_path)["segments"][0]
    before = json.dumps(seg, default=str)
    by = {s["id"]: s for s in shots}
    for bad in ({}, {"year": "26"}, {"next": "soon"}, {"word": "RECAP"}, {"figure": "S999"}, {"year": "2030", "figure": "S999"}):
        with pytest.raises(ValueError):
            titleseq.edit(seg, bad, by, load_style("year-tunnel"))
        assert json.dumps(seg, default=str) == before, bad
    monkeypatch.setattr(tunnel, "figure", lambda c: None)
    with pytest.raises(ValueError, match="cut out"):
        titleseq.edit(seg, {"figure": "S009"}, by, load_style("year-tunnel"))
    assert json.dumps(seg, default=str) == before
    assert '"figure"' in planedit.__doc__


def test_the_small_pictures_dont_count_as_shown(tmp_path):
    plan = _plan(_shots(tmp_path), tmp_path)
    assert history._uses(plan) == []
