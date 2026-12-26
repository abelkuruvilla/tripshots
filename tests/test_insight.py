"""The extra shot details: measured on this computer (insight.py), asked of the AI once (ai.enrich_shots), and
used (quality, hooks, shot size, search)."""
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from conftest import ff, needs_ffmpeg

from tripshots import ai, insight
from tripshots import library as lib


def test_room_for_titles_and_crop_fit():
    img = np.full((640, 360, 3), (90, 140, 200), np.uint8)       # calm sky above
    rng = np.random.default_rng(0)
    img[400:] = rng.integers(0, 255, (240, 360, 3), np.uint8)     # busy rocks below
    room = insight.text_room(img)
    assert room["calmest"] in ("upper", "center") and room["lower"] > room["upper"] + 0.3
    wide = {"w": 1920, "h": 1080, "ai": {"subjects": [{"label": "a", "box": [0.45, 0.2, 0.55, 0.8]}]}}
    spread = {"w": 1920, "h": 1080, "ai": {"subjects": [{"label": "a", "box": [0.1, 0.2, 0.3, 0.8]},
                                                         {"label": "b", "box": [0.7, 0.2, 0.9, 0.8]}]}}
    assert insight.fit(wide) == {"9:16": True, "4:5": True, "1:1": True}
    assert insight.fit(spread)["9:16"] is False and insight.fit({"w": 1080, "h": 1920, "ai": {}})["9:16"] is True


def test_words_drawn_on_the_picture_are_found():
    from tripshots.reftext import detector
    if detector() is None:
        pytest.skip("no text detector")
    img = np.full((640, 360, 3), (60, 120, 90), np.uint8)
    clean = insight.ocr(img)
    cv2.putText(img, "DAY 3 ROAD TRIP", (20, 560), cv2.FONT_HERSHEY_DUPLEX, 1.1, (255, 255, 255), 3)
    cv2.putText(img, "follow for more", (40, 600), cv2.FONT_HERSHEY_DUPLEX, 0.9, (255, 255, 255), 2)
    drawn = insight.ocr(img)
    assert clean["burned_in"] == 0 and drawn["lines"] >= 1 and drawn["burned_in"] >= 0.5


@needs_ffmpeg
def test_motion_at_the_start_loops_and_sound(tmp_path):
    moving = tmp_path / "moving.mp4"
    still = tmp_path / "still.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2", "-f", "lavfi", "-i", "sine=f=330:d=2", "-shortest",
       "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", moving)
    ff("-f", "lavfi", "-i", "color=c=0x406080:s=320x180:r=30:d=2", "-f", "lavfi", "-i", "anoisesrc=d=2:c=pink:a=0.3",
       "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", still)
    mv = {"kind": "video", "src": str(moving), "t0": 0.0, "t1": 2.0}
    st = {"kind": "video", "src": str(still), "t0": 0.0, "t1": 2.0}
    assert insight.open_motion(mv) > insight.open_motion(st) and insight.open_motion(st) < 0.05
    assert insight.loop_match(st) > 0.95
    tone, noise = insight.audio(mv), insight.audio(st)
    assert tone["music"] > 0.5 and noise["music"] < 0.2 and noise["speech"] < 0.2


def _wav(path, x):
    import soundfile
    soundfile.write(path, (x / np.abs(x).max() * 0.5).astype(np.float32), insight.SR)
    return {"kind": "video", "src": str(path), "t0": 0.0, "t1": 5.0}


@needs_ffmpeg
def test_a_high_voice_is_speech_and_a_drum_beat_is_not(tmp_path):
    """A voice around 200 Hz stays voiced nearly all the way through, which used to read as music."""
    rng, sr = np.random.default_rng(1), insight.SR
    t = np.arange(5 * sr) / sr
    pitch = 2 * np.pi * np.cumsum(205 + 25 * np.sin(2 * np.pi * 0.7 * t)) / sr
    vowels = sum(np.sin(k * pitch) / k for k in range(1, 18))
    beat = t * 4.5                                        # syllables a second
    syllable = np.clip(np.sin(np.pi * (beat % 1)), 0, 1) ** 1.5 * (0.7 + 0.3 * rng.random(24)[beat.astype(int)])
    hiss = np.diff(rng.standard_normal(len(t) + 4), n=4) * (beat % 1 > 0.8)
    pause = (t % 1.9) < 1.6                               # a breath between phrases
    talk = insight.audio(_wav(tmp_path / "talk.wav", pause * (vowels * syllable + 0.1 * hiss)
                              + 1e-3 * rng.standard_normal(len(t))))
    assert talk["speech"] > 0.6 and talk["music"] < 0.3
    kick = np.sin(2 * np.pi * 55 * t) * np.exp(-12 * (t % 0.5))
    hats = 0.3 * rng.standard_normal(len(t)) * np.exp(-60 * ((t + 0.25) % 0.5))
    assert insight.audio(_wav(tmp_path / "beat.wav", kick + hats))["speech"] < 0.2


@needs_ffmpeg
@pytest.mark.skipif(not shutil.which("say"), reason="macOS voices")
@pytest.mark.parametrize("voice", [None, "Samantha", "Daniel", "Karen"])
def test_spoken_sentences_are_speech(tmp_path, voice):
    import subprocess
    if voice and voice not in subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout:
        pytest.skip(f"{voice} isn't installed")
    aiff, talk = tmp_path / "s.aiff", tmp_path / "talk.mp4"
    subprocess.run(["say", *(["-v", voice] if voice else []), "-o", str(aiff),
                    "We drove up the coast and stopped at every viewpoint we could find before the fog came back in."],
                   check=True)
    ff("-i", aiff, "-f", "lavfi", "-i", "color=black:s=64x64:d=6", "-shortest", "-c:v", "libx264", "-c:a", "aac", talk)
    sp = insight.audio({"kind": "video", "src": str(talk), "t0": 0, "t1": 5})
    assert sp["speech"] > 0.5 and sp["music"] < 0.3


def test_only_the_sound_is_measured_again_when_its_estimate_improves(tmp_path, monkeypatch):
    s = _shot(tmp_path, "S050", kind="video")
    lib.put_analysis(insight._key(s), insight.VERSION,
                     {"v": insight.VERSION, "deep": True, "loop": 0.7,
                      "audio": {"db": -20, "speech": 0.0, "music": 0.6}})
    heard = []
    monkeypatch.setattr(insight, "measure", lambda *a, **k: pytest.fail("everything was measured again"))
    monkeypatch.setattr(insight, "audio", lambda shot: heard.append(1) or {"db": -20, "speech": 0.9, "music": 0.0})
    for _ in range(2):
        fresh = _shot(tmp_path, "S050", kind="video")
        assert insight.attach([fresh], quiet=True) == 0
        assert fresh["insight"]["audio"]["speech"] == 0.9 and fresh["insight"]["loop"] == 0.7
    assert len(heard) == 1


def test_a_clip_stored_as_silent_is_listened_to_once_more(tmp_path, monkeypatch):
    """Its sound may have been in a track that couldn't be read then (iPhone Spatial Audio)."""
    for sid, now in (("S051", {"db": -20, "speech": 0.0, "music": 0.0}), ("S052", None)):
        lib.put_analysis(insight._key(_shot(tmp_path, sid, kind="video")), insight.VERSION,
                         {"v": insight.VERSION, "deep": True, "audio": None, "audio_v": 2})
        heard = []
        monkeypatch.setattr(insight, "audio", lambda shot, now=now, heard=heard: heard.append(1) or now)
        for _ in range(2):
            fresh = _shot(tmp_path, sid, kind="video")
            insight.attach([fresh], quiet=True)
            assert fresh["insight"]["audio"] == now
        assert len(heard) == 1


def _shot(tmp_path, sid="S001", kind="photo"):
    thumb = tmp_path / f"{sid}.jpg"
    cv2.imwrite(str(thumb), np.full((270, 480, 3), 120, np.uint8))
    return {"id": sid, "sig": f"sig{sid}", "t0": 0.0, "t1": 0.0, "kind": kind, "w": 1920, "h": 1080,
            "src": str(thumb), "thumb": str(thumb), "dur": 0, "metrics": {"bright": 0.5}, "ai": {"score": 7}}


def test_measured_once_and_kept(tmp_path, monkeypatch):
    calls = []
    real = insight.measure
    monkeypatch.setattr(insight, "measure", lambda s, deep=True: calls.append(s["id"]) or real(s, deep))
    shots = [_shot(tmp_path, f"S00{i}") for i in range(3)]
    assert insight.attach(shots, quiet=True) == 3 and all("text_room" in s["insight"] for s in shots)
    again = [_shot(tmp_path, f"S00{i}") for i in range(3)]
    assert insight.attach(again, quiet=True) == 0 and len(calls) == 3 and again[0]["insight"]["fit"]


class FakeAI(ai.Backend):
    name = "fake"

    def __init__(self):
        self.calls = 0

    def ask(self, prompt, images=None, max_tokens=4000):
        import re
        self.calls += 1
        ids = re.findall(r"^(S\d+):", prompt, re.M)
        return json.dumps([{"id": i, "vibes": {"epic": 0.9, "made-up": 1, "serene": 0.3}, "shot_size": "detail",
                            "angle": "aerial", "face": {"looking": True, "eyes_open": False}, "first_frame": 9}
                           for i in ids])


def test_details_are_asked_once_merged_and_used(tmp_path, monkeypatch):
    import tripshots.text as text
    monkeypatch.setattr(text, "contact_sheets", lambda shots, d, **k: [(Path("sheet.jpg"), [s["id"] for s in shots])])
    s = _shot(tmp_path, "S010")
    lib.put_scores({lib.shot_key(s): {"v": 2, "score": 7, "caption": "a lake"}}, "fake")
    fake = FakeAI()
    assert ai.enrich_shots([s], fake, tmp_path) == 1 and fake.calls == 1
    assert s["ai"]["vibes"] == {"epic": 0.9, "serene": 0.3} and s["ai"]["shot_size"] == "detail"
    stored = lib.get_scores([lib.shot_key(s)])[lib.shot_key(s)]
    assert stored["caption"] == "a lake" and stored["x"] == ai.ENRICH_VERSION and stored["angle"] == "aerial"
    fresh = _shot(tmp_path, "S010")
    assert ai.enrich_shots([fresh], fake, tmp_path) == 0 and fake.calls == 1 and fresh["ai"]["angle"] == "aerial"
    # used: a detail shot is "close"; eyes shut while looking at the camera costs; words drawn on the picture cost more
    from tripshots import story
    from tripshots.planner import _quality
    assert story.size(fresh) == "close" and _quality(fresh) == 6.0
    fresh["insight"] = {"ocr": {"burned_in": 0.9}}
    assert _quality(fresh) < 4


def test_an_opening_that_moves_comes_first():
    from tripshots.planner import opening_bonus
    a = {"kind": "video", "ai": {"first_frame": 9}, "insight": {"open_motion": 0.4}}
    b = {"kind": "video", "ai": {"first_frame": 4}, "insight": {"open_motion": 0.0}}
    assert opening_bonus(a) > opening_bonus(b) + 1


def test_finding_footage_by_what_the_ai_saw(tmp_path, monkeypatch):
    from tripshots import catalog
    recs = [{"path": "/f/IMG_1.jpg", "sig": "aaa", "kind": "photo", "created": "2026-01-01T10:00:00"},
            {"path": "/f/IMG_2.jpg", "sig": "bbb", "kind": "photo", "created": "2026-01-01T11:00:00"}]
    monkeypatch.setattr(catalog, "records", lambda *a, **k: [dict(r) for r in recs])
    monkeypatch.setattr(catalog, "SEL_DIR", tmp_path / "sel")
    lib.put_scores({"aaa@0.000": {"caption": "A bison grazing in a meadow", "tags": ["bison", "meadow"]},
                    "bbb@0.000": {"caption": "A lake at dawn", "tags": ["lake"]}}, "fake")
    res = catalog.find(folders=["/f"], text="bisons")
    assert res["count"] == 1


class BrokenAI(ai.Backend):
    name = "broken"

    def ask(self, prompt, images=None, max_tokens=4000):
        raise ai.ReelError("the AI went away") if hasattr(ai, "ReelError") else RuntimeError("the AI went away")


def test_asking_again_keeps_old_verdicts_until_replaced(tmp_path, monkeypatch):
    """Analyse everything again used to delete every verdict first: a stopped run lost them."""
    import tripshots.text as text
    monkeypatch.setattr(text, "contact_sheets", lambda shots, d, **k: [(Path("sheet.jpg"), [s["id"] for s in shots])])
    s = _shot(tmp_path, "S020")
    lib.put_scores({lib.shot_key(s): {"v": 2, "score": 8, "caption": "a canyon"}}, "fake")
    try:
        ai.score_shots([s], BrokenAI(), tmp_path, rescore=True)
    except Exception:
        pass
    assert lib.get_scores([lib.shot_key(s)])[lib.shot_key(s)]["caption"] == "a canyon"
