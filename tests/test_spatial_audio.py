"""iPhone clips with Spatial Audio carry two sound tracks: normal stereo and Apple's own format, which ffmpeg cannot
decode and still picks by default (it has more channels). Every reader has to take the stereo one, in either order."""
import subprocess
from pathlib import Path

import numpy as np
import pytest
from conftest import ff, needs_ffmpeg

from tripshots import edits, grade, insight, music, refprep, sound, util, watch

pytestmark = needs_ffmpeg
TONE = 440  # the stereo track; the spatial track plays another note


def _spatial(path, spatial_first=False, spatial_only=False, right="c0", song=None, dur=4):
    """A clip whose 4-channel track is relabelled as Apple's spatial format (`apac`), as ffmpeg sees an iPhone's."""
    stereo, quad = ["-map", "1:a"], ["-map", "2:a"]
    order = quad if spatial_only else quad + stereo if spatial_first else stereo + quad
    tone = ["-i", song] if song else ["-f", "lavfi", "-i", f"sine=f={TONE}:r=48000,volume=4,pan=stereo|c0=c0|c1={right}"]
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30", *tone,
       "-f", "lavfi", "-i", "sine=f=1500:r=48000,volume=4,pan=quad|c0=c0|c1=c0|c2=c0|c3=c0", "-map", "0:v", *order, "-t", dur,
       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-disposition:a", "default", "-f", "mp4", path)
    raw = path.read_bytes()
    entries = [i for i in range(len(raw)) if raw.startswith(b"mp4a", i) and raw[i - 4:i - 2] == b"\0\0"]
    at = entries[0] if spatial_first or spatial_only else entries[-1]
    rest = raw[at + 4:].replace(b"esds", b"free", 1)   # its codec description, which still says AAC
    path.write_bytes(raw[:at] + b"apac" + rest)
    return path


@pytest.fixture(params=[False, True], ids=["stereo-first", "spatial-first"])
def spatial(request, tmp_path):
    return _spatial(tmp_path / "IMG_0001.MOV", spatial_first=request.param)


def _note(x, sr):
    x = np.asarray(x, np.float32)
    x = x.mean(axis=1) if x.ndim > 1 else x
    return float(np.fft.rfftfreq(len(x), 1 / sr)[np.argmax(np.abs(np.fft.rfft(x)))])


def _file_note(path):
    return _note(sound.decode(path), sound.SR)


def _streams(path):
    return [s["codec_type"] for s in util.ffprobe(path)["streams"]]


def test_ffmpeg_alone_cannot_read_it(spatial):
    """The sample has to be a real reproduction, or the tests below prove nothing."""
    p = subprocess.run(util.ffmpeg_base() + ["-i", str(spatial), "-vn", "-f", "f32le", "-"], capture_output=True)
    assert p.returncode != 0


def test_the_clips_own_sound(spatial):
    assert _note(sound.clip_audio(str(spatial), 0.5, 2.0), sound.SR) == pytest.approx(TONE, abs=5)
    assert _file_note(spatial) == pytest.approx(TONE, abs=5)


def test_loudness_is_measured(spatial):
    got = insight.audio({"src": str(spatial), "t0": 0, "t1": 4})
    assert got and got["db"] > -40


def test_the_copy_gemini_watches(spatial, tmp_path):
    out = watch.make_proxy(str(spatial), tmp_path / "proxy.mp4", 180)
    assert _streams(out) == ["video", "audio"]
    assert _file_note(out) == pytest.approx(TONE, abs=5)


def test_as_a_song(spatial):
    y, sr = music.load_audio(spatial)
    assert _note(y, sr) == pytest.approx(TONE, abs=5)


def test_as_a_reference_reel(tmp_path):
    f = _spatial(tmp_path / "ref.MOV", spatial_first=True, right="-1*c0")   # left and right cancel out
    assert refprep.phase_cancelled(f)
    fixed = refprep.clean(f)
    assert fixed != f and _streams(fixed) == ["video", "audio"]
    assert _file_note(fixed) == pytest.approx(TONE, abs=5)


def test_a_graded_copy_plays_everywhere(spatial, tmp_path):
    (out,) = grade.grade_files([spatial], "natural", 1.0, tmp_path / "out", preview=False)
    assert _streams(out) == ["video", "audio"]
    assert _file_note(out) == pytest.approx(TONE, abs=5)


def test_only_spatial_sound_counts_as_no_sound(tmp_path):
    f = _spatial(tmp_path / "only.MOV", spatial_only=True)
    assert sound.clip_audio(str(f), 0, 2.0) is None
    assert insight.audio({"src": str(f), "t0": 0, "t1": 4}) is None
    assert _streams(watch.make_proxy(str(f), tmp_path / "p.mp4", 180)) == ["video"]


def test_silent_and_ordinary_clips_still_work(tmp_path):
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30", "-t", 2, "-pix_fmt", "yuv420p", tmp_path / "silent.mp4")
    ff("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30", "-f", "lavfi", "-i", f"sine=f={TONE}", "-t", 2, "-pix_fmt", "yuv420p",
       "-c:a", "aac", tmp_path / "plain.mp4")
    assert _streams(watch.make_proxy(str(tmp_path / "silent.mp4"), tmp_path / "a.mp4", 180)) == ["video"]
    assert _streams(watch.make_proxy(str(tmp_path / "plain.mp4"), tmp_path / "b.mp4", 180)) == ["video", "audio"]
    assert sound.clip_audio(str(tmp_path / "silent.mp4"), 0, 1) is None
    assert _file_note(tmp_path / "plain.mp4") == pytest.approx(TONE, abs=5)


@pytest.mark.slow
def test_a_reel_cut_to_it(footage, song, tmp_path):
    """An iPhone clip as the song: the reel and the package for Edits both carry its stereo track."""
    from tripshots.pipeline import make
    clip = _spatial(tmp_path / "IMG_0002.MOV", spatial_first=True, song=song, dur=20)
    out = tmp_path / "trip.mp4"
    r = make([footage], str(clip), "beat-montage", out, 6.0, "none", None, None, True, False,
             source_opts={"watch": "off"}, sound={"sfx": "off", "ambience": "off"}, route_map="off")
    assert _file_note(out) == pytest.approx(220, abs=5)      # the song's pad, not the spatial track's note
    pkg = Path(edits.package(Path(r["plan"]), stage=False)["package"])
    assert _file_note(pkg / "music.m4a") == pytest.approx(220, abs=5)
