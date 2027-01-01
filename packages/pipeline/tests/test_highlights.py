"""Stories for social posts: real thresholds, window, and the ICON-D2 frozen-column trap (no network)."""
import sys, pathlib, json, datetime as dt; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo import highlights as h

NOW = dt.datetime(2027, 1, 1, 7, 30, tzinfo=dt.timezone.utc)
REF = dt.datetime(2027, 1, 1, tzinfo=dt.timezone.utc); STEPS = list(range(0, 73, 3))

def write(base, dest="chamonix", snow=3.0, icon_fl=None, made=NOW, tv=-3, tm=-6, tmin=-8, sky="snow"):
    times = [(REF + dt.timedelta(hours=s)).isoformat() for s in STEPS]; n = len(STEPS)
    part = lambda: {"t": {"valley": tv, "mid": tm}, "low_cloud": 90, "sky": sky}
    days = [{"date": f"2027-01-0{d}", "bands": {"valley": {"t_min": tmin}}, "trust": {"score": 80}, "parts": {"morning": part(), "afternoon": part()}} for d in (1, 2, 3)]
    models = [{"id": m, "name": m, "attribution": m, "status": "ok", **r} for m, r in (("icon-d2", {}), ("ecmwf-ifs", {}), ("gfs", {}), ("ecmwf-aifs", {"role": "compare"}))]
    ser = lambda k: {"summit": {str(s): {"snowfall": snow * k} for s in STEPS}}
    f = {"conditions": {"generated_at": made.isoformat(), "days": days, "models": models},
         "visuals": {"times": times, "freezing_level": {"models": {"icon-d2": icon_fl or [1000.0] * n, "ecmwf-ifs": [1100.0 + s for s in STEPS], "gfs": [1150.0 + s for s in STEPS], "ecmwf-aifs": [3000.0] * n}}},
         "divergence": {"points": {p: {"snowfall": {str(s): {"median": snow * k} for s in STEPS}} for p, k in (("summit", 1), ("mid", .5))}},
         "forecast": {"steps_h": STEPS, "points": [{"id": "valley", "elev": 900}, {"id": "mid", "elev": 1900}, {"id": "summit", "elev": 3842}],
                      "series": {"icon-d2": ser(1.2), "ecmwf-ifs": ser(1), "gfs": ser(.8), "ecmwf-aifs": ser(9)}}}
    d = base / dest / "latest"; d.mkdir(parents=True)
    for k, v in f.items(): (d / f"{k}.json").write_text(json.dumps(v), encoding="utf-8")

def run(base): h.build(base, NOW); return json.loads((base / "hub/highlights.json").read_text(encoding="utf-8"))

def test_snow_counts_only_the_window_and_never_the_ai_model(tmp_path):
    write(tmp_path); s = run(tmp_path)["stories"][0]
    assert (s["type"], s["value"], s["elev"], s["mid"]["value"]) == ("snow", 36, 3842, 18)      # 12 steps of 3 cm, 09 h → 18 h next day
    assert s["range"] == [29, 43] and "ecmwf-aifs" not in s["models"]
    assert s["from"] == "2027-01-01T06:00:00+00:00" and s["to"] == "2027-01-02T18:00:00+00:00" and 8 <= int(s["at"][11:13]) <= 14

def test_icon_height_stuck_to_the_ground_is_not_a_disagreement(tmp_path):
    write(tmp_path, snow=0, icon_fl=[1813.5 + (i % 2) * .1 for i in range(len(STEPS))]); assert run(tmp_path)["stories"] == []

def test_real_model_disagreement(tmp_path):
    write(tmp_path, snow=0, icon_fl=[2000.0 + 10 * i for i in range(len(STEPS))]); s = run(tmp_path)["stories"][0]
    assert s["type"] == "models" and s["value"] > 800 and set(s["models"]) == {"icon-d2", "ecmwf-ifs", "gfs"}

def test_inversion_and_cold(tmp_path):
    write(tmp_path, snow=0, tv=-20, tm=-8, tmin=-25); s = run(tmp_path)["stories"]
    assert len(s) == 1 and s[0]["type"] == "inversion" and s[0]["value"] == 12 and s[0]["low_cloud"]      # one story per destination

def test_old_forecast_gives_no_story(tmp_path):
    write(tmp_path, made=NOW - dt.timedelta(hours=20)); d = run(tmp_path); assert d["stories"] == [] and d["skipped"] == {"chamonix": "old forecast"}

def test_same_kind_is_capped():
    mk = lambda i, t: {"id": str(i), "type": t, "dest": str(i), "score": 90 - i}
    assert [s["type"] for s in h.rank([mk(i, "snow") for i in range(6)] + [mk(9, "sun")])] == ["snow"] * 3 + ["sun"]
