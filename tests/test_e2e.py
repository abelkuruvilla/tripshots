"""One real reel, no AI: ingest -> shots -> plan -> render -> exports."""
import json
import subprocess
from pathlib import Path

import pytest
from conftest import needs_ffmpeg

from tripshots.pipeline import make


@needs_ffmpeg
@pytest.mark.slow
def test_make_renders_a_vertical_reel(footage, song, tmp_path):
    out = tmp_path / "trip.mp4"
    r = make([footage], str(song), "beat-montage", out, 8.0, "none", None, None, True, False,
             source_opts={"watch": "off"}, sound={"sfx": "off", "ambience": "off"}, route_map="off")
    assert out.exists() and r["edl"].endswith(".edl")
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(out)],
                                     capture_output=True, text=True).stdout)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (1080, 1920)
    plan = json.loads(out.with_suffix(".plan.json").read_text())
    assert abs(sum(s["dur"] for s in plan["segments"]) - plan["duration"]) < 1e-3


@needs_ffmpeg
@pytest.mark.slow
def test_edits_package(footage, song, tmp_path):
    from tripshots import edits
    out = tmp_path / "trip.mp4"
    r = make([footage], str(song), "beat-montage", out, 8.0, "none", "Day one", None, True, True,
             source_opts={"watch": "off"}, sound={"sfx": "off", "ambience": "off"}, route_map="off")
    res = edits.package(Path(r["plan"]), stage=False, editable=True)
    m = json.loads(Path(res["manifest"]).read_text())
    plan = json.loads(Path(r["plan"]).read_text())
    assert len(m["clips"]) == len(plan["segments"])
    assert [t["text"] for t in m["texts"] if t["type"] == "hook"] == ["Day one"]
    assert m["music"]["song_start"] == round(plan["music"]["start"], 3)
    frames = [int(subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v",
                                  "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0",
                                  str(Path(res["package"]) / c["file"])], capture_output=True, text=True).stdout)
              for c in m["clips"]]
    assert sum(frames) == round(plan["duration"] * 30)      # clips butt together frame-exactly
    assert [round(c["start"], 2) for c in m["editable_clips"]] == [round(s["out_start"], 2) for s in plan["segments"]]
    assert all((Path(res["package"]) / c["file"]).exists() for c in m["editable_clips"])
    assert any(c["trim_start"] > 0 for c in m["editable_clips"])      # spare footage before the cut


@pytest.mark.slow
def test_capcut_project_looks_like_the_reel(footage, song, tmp_path, monkeypatch):
    """The project, played as its file says, shows the same picture as our own render."""
    import capcut_player
    import cv2
    import numpy as np

    from tripshots import capcut, pipeline
    from tripshots.render import render
    monkeypatch.setattr(capcut, "running", lambda: False)
    r = make([footage], str(song), "beat-montage", tmp_path / "trip.mp4", 6.0, "none", "Day one", None, True, True,
             source_opts={"watch": "off"}, sound={"sfx": "off", "ambience": "off"}, route_map="off")
    f = Path(r["plan"])
    plan = json.loads(f.read_text())
    plan["loop"] = False
    plan["freeze"] = None
    plan["motion"].update(pulse=0, rgb_split=0)
    for s in plan["segments"]:   # keep what an editor can rebuild
        s["trans_out"] = None
        for k in ("colour_in", "zoompunch", "effect", "rgb", "parallax", "mosaic"):
            s.pop(k, None)
    f.write_text(json.dumps(plan))
    drafts = tmp_path / "drafts"
    drafts.mkdir()
    res = capcut.export(f, drafts=drafts)
    assert res["clips"] == len(plan["segments"]) and res["texts"] >= 1 and res["sounds"] == 1
    bare, work = pipeline.load_plan(f)
    bare["overlays"] = []
    ref = render(bare, tmp_path / "ref.mp4", work)
    d = capcut_player.load(res["folder"])
    for s in plan["segments"]:
        if s["src"].endswith("PXL_20260501_130000123.mp4"):
            continue   # one-pixel black and white checks: grading before or after enlarging them differs in colour
        t = s["out_start"] + s["dur"] / 2
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(ref), "-frames:v", "1", "-f",
                              "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        a = capcut_player.frame(d, t)
        b = np.frombuffer(raw, np.uint8).reshape(a.shape)
        a, b = (cv2.resize(x, (36, 64), interpolation=cv2.INTER_AREA).astype(int) for x in (a, b))
        assert np.abs(a - b).mean() < 7, (s["shot_id"], s["src"], t)
