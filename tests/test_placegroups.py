"""A montage told place by place (placegroups.py): blocks of different shots of one place, in filming order."""
from tripshots import chapters, placegroups
from tripshots.config import load_style

SPOTS = {"Half Dome": (37.75, -119.53), "Horseshoe Bend": (36.88, -111.51), "Ruby Beach": (47.71, -124.41)}


def _shots(per=4, score=8.0):
    out = []
    for d, (nm, at) in enumerate(SPOTS.items()):
        for i in range(per):
            out.append({"id": f"{nm[0]}{nm[-1]}{i}", "src": f"/x/{nm}{i}.mov", "sig": f"{nm}{i}", "kind": "video",
                        "t0": 0.0, "t1": 5.0, "w": 1920, "h": 1080, "fps": 30, "gps": list(at), "metrics": {},
                        "created": f"2026-10-{3 * d + 1:02d}T{10 + i}:00:00",
                        "ai": {"score": score - 0.1 * i, "landmark": nm if i % 2 else f"{nm}, Some Park"}})
    return out


def _style(**kw):
    st = load_style("year-recap")
    st["shots"].update(kw)
    return st


def test_blocks_fill_every_slot_and_last_long_enough_to_read():
    for n in range(2, 25):
        b = placegroups.blocks([0.47] * n, 3)
        assert sum(b) == n and min(b) >= 2 and max(b) <= 4
    assert placegroups.blocks([0.6] * 5, 3) == [3, 2]
    assert placegroups.blocks([0.4] * 6, 3) == [3, 3]          # two of them would be too short for a title


def test_each_place_is_one_run_of_different_shots_in_filming_order():
    shots = _shots()
    got = placegroups.cast(shots, [0.47] * 9, _style())
    names = [s["ai"]["landmark"].split(",")[0] for s in got]
    assert names == ["Half Dome"] * 3 + ["Horseshoe Bend"] * 3 + ["Ruby Beach"] * 3
    assert len({s["src"] for s in got}) == 9
    assert [s["created"] for s in got] == sorted(s["created"] for s in got)
    # so every place gets its title, held over its shots
    segs = [{"dur": 2.0, "out_start": 0.0}] + [{"dur": 0.47, "out_start": 2.0 + 0.47 * i} for i in range(9)]
    facts = [{}] + [{"landmark": s["ai"]["landmark"]} for s in got]
    over = chapters.overlays({"segments": segs}, facts, _style()["text"]["chapters"])
    assert [o["text"] for o in over] == ["HALF DOME", "HORSESHOE BEND", "RUBY BEACH"]
    assert all(o["duration"] > 1.3 for o in over)


def test_short_slots_get_the_longer_block_whatever_order_the_places_come_in():
    shots = _shots()
    for s in shots[:4]:
        s["ai"]["score"] += 1                                  # the best place, filmed first
    durs = [0.6, 0.6, 0.6, 0.6, 0.6, 0.4, 0.4, 0.4]
    assert placegroups.blocks(durs, 3) == [3, 2, 3]
    got = [s["ai"]["landmark"].split(",")[0] for s in placegroups.cast(shots, durs, _style())]
    assert got == ["Half Dome"] * 3 + ["Horseshoe Bend"] * 2 + ["Ruby Beach"] * 3


def test_repeats_and_strays_are_left_out_and_thin_footage_falls_back():
    shots = _shots()
    shots[1]["ai"]["duplicate_of"] = shots[0]["id"]            # the same picture again
    shots[2]["gps"] = [47.0, -124.0]                           # "Half Dome" on the coast: named wrong
    ids = {s["id"] for s in shots[:4]}
    got = [s["id"] for s in placegroups.cast(shots, [0.6] * 8, _style()) if s["id"] in ids]
    assert got == [shots[0]["id"], shots[3]["id"]]
    shots[3]["ai"]["description"] = "A man in front of a granite wall."   # its own words don't name Half Dome
    assert not placegroups.sure(shots[3], "Half Dome") and shots[3] not in placegroups.places(shots)["lm:half dome"]["shots"]
    assert placegroups.cast(_shots(per=1), [0.47] * 9, _style()) is None


def test_names_drop_asides_and_landmarks_come_before_regions():
    assert chapters.name_of({"landmark": "Monument Valley (Forrest Gump Point)"}) == "Monument Valley"
    assert chapters.name_of({"landmark": "Zion National Park entrance sign"}) == "Zion National Park"
    segs = [{"dur": 1.0, "out_start": float(i)} for i in range(8)]
    facts = [{}] + [{"region": "Oregon"}] * 5 + [{"landmark": "Half Dome", "region": "California"}] * 2
    assert [o["text"] for o in chapters.overlays({"segments": segs}, facts, {"max": 1})] == ["HALF DOME"]
