"""Paired titles (pairing.py): the key word huge, the rest small and tight, hard cuts, one colour."""
import json

import numpy as np
import pytest

from tripshots import pairing, planedit, story, typo
from tripshots.config import PAIRED_PRESETS, TEXT_PRESETS
from tripshots.render import TextTrack

DARK = np.full((1920, 1080, 3), 40, np.uint8)
SEG = {"out_start": 0.0, "dur": 4.0, "panel": True}


@pytest.fixture(autouse=True)
def no_faces(monkeypatch):
    monkeypatch.setattr(typo, "face_rows", lambda f: [])


def _el(overlay, preset="magazine", t=1.0, **plan):
    tr = TextTrack({"text": {"preset": preset}, "overlays": [{"start": 0.0, "duration": 3.0, **overlay}], **plan},
                   [0.0, 0.5, 1.0, 1.5], fx=False)
    tr.draw(DARK.copy(), t, SEG)
    return tr.built[0]


@pytest.mark.parametrize("text,key,want", [
    ("The pull of the West", None, ("the pull of the", "West", "")),
    ("33 days. No PTO.", None, ("", "33 days", "No PTO.")),
    ("Big Sur, California", None, ("", "Big Sur", "California")),
    ("Golden hour", None, ("", "Golden hour", "")),
    ("A moose walked through camp.", "moose", ("a", "moose", "walked through camp.")),
    ("I left my job for this", "job", ("I left my", "job", "for this")),
    ("A moose walked through camp.", "bison", ("a moose walked", "through", "camp.")),   # not in the line: ours
])
def test_the_word_that_carries_the_line(text, key, want):
    if key == "bison":
        assert pairing.split(text, key) == pairing.split(text)
    else:
        assert pairing.split(text, key) == want


def test_every_preset_is_listed_and_has_its_fonts():
    assert set(TEXT_PRESETS) == set(typo.PRESETS)
    for p in PAIRED_PRESETS:
        hook = typo.PRESETS[p]["hook"]
        for f in (hook["font"], hook["small_font"]):
            assert (typo.FONT_DIR / typo.FONTS[f][0]).exists()


@pytest.mark.parametrize("preset", PAIRED_PRESETS)
def test_one_word_leads_and_the_rest_sits_tight_against_it(preset):
    el = _el({"type": "hook", "text": "The pull of the West"}, preset)
    main = next(l for l in el.lines if l["role"] == "main")
    small = [l for l in el.lines if l["role"] == "small"]
    assert main["text"].lower() == "west" and main["font"] != small[0]["font"]
    assert 2.5 < main["size"] / small[0]["size"] < 5 and small[0]["size"] >= pairing.SMALL_MIN
    x0, y0, x1, y1 = el.box
    assert x0 >= typo.SAFE["left"] and x1 <= typo.SAFE["right"] and y0 >= typo.SAFE["top"] and y1 <= typo.SAFE["bottom"]
    ink = sum(l["h"] for l in el.lines)
    assert (y1 - y0) - ink < 0.35 * main["h"]           # hardly any air between the lines


def test_a_long_name_is_stacked_to_one_width():
    el = _el({"type": "location", "text": "x", "main": "Yosemite National Park", "sub": "California"})
    a, b = [l for l in el.lines if l["role"] == "main"]
    wa, wb = (typo.font(l["font"], l["size"]).getlength(l["text"]) for l in (a, b))
    assert (a["text"], b["text"]) == ("YOSEMITE", "NATIONAL PARK") and wa == pytest.approx(wb, rel=0.03)


def test_words_come_and_go_on_one_frame_and_the_opening_line_is_all_there():
    o = {"type": "hook", "text": "The pull of the West"}
    el = _el(o)
    assert el.anim == "build" and sorted({s.t_in for s in el.sprites}) == [0.0, 0.5]
    for s in el.sprites:
        assert el._sprite_state(s, s.t_in)[:2] == (1.0, 1.0)       # no fade, no growing
    plan = {"segments": [{"kind": "video", "out_start": 0.0, "dur": 3.0}], "text": {"preset": "magazine"},
            "overlays": [{**o, "start": 0.1, "duration": 2.5}]}
    assert story.open_on_words(plan)
    el = _el(plan["overlays"][0], t=0.0)
    assert {s.t_in for s in el.sprites} == {0.0}


def test_a_reference_s_words_and_other_scripts_keep_one_face():
    el = _el({"type": "hook", "text": "lately I've been", "recipe": "tease", "style": {"font": "anton", "size": 90}})
    assert {l["font"] for l in el.lines} == {"anton"} and el.lines[0]["size"] == 90
    assert not any(l.get("role") == "small" for l in _el({"type": "hook", "text": "മൂന്നാർ"}).lines)


def test_the_key_can_be_chosen_and_falls_with_the_words(tmp_path):
    p = tmp_path / "t.plan.json"
    (tmp_path / "shots_scored.json").write_text("[]")
    p.write_text(json.dumps({"style": "pov-hook", "work": str(tmp_path), "duration": 3.0, "color": {}, "segments": [
        {"shot_id": "S0", "kind": "video", "src": "/x/0.mp4", "in": 0, "speed": 1, "dur": 3.0, "out_start": 0.0}],
        "overlays": [{"type": "hook", "text": "The pull of the West", "start": 0.0, "duration": 2.0}]}))
    planedit.apply(p, [{"op": "edit_text", "index": 1, "key": "pull"}])
    assert json.loads(p.read_text())["overlays"][0]["key"] == "pull"
    with pytest.raises(Exception):
        planedit.apply(p, [{"op": "edit_text", "index": 1, "key": "East"}])
    planedit.apply(p, [{"op": "edit_text", "index": 1, "text": "Going home"}])
    assert "key" not in json.loads(p.read_text())["overlays"][0]


def test_a_paired_hook_sits_high_unless_the_style_places_it():
    o = {"type": "hook", "text": "The pull of the West", "start": 0.0, "duration": 3.0}
    mids = []
    for pos in ("auto", "lower"):
        tr = TextTrack({"text": {"preset": "magazine", "hook": {"position": pos}}, "overlays": [o]}, [], fx=False)
        tr.draw(DARK.copy(), 1.0, SEG)
        mids.append((tr.built[0].box[1] + tr.built[0].box[3]) / 2)
    assert mids[0] < 800 < mids[1]
