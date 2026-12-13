"""Part-of-day breakdown, days 4–15 outlook and the compare-only (AI) model staying out of the median."""
import sys, pathlib, datetime as dt
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo.analyse import divergence, daily, outlook, sky_code, rules

TZ = "Europe/Zurich"
PTS = ["valley", "mid", "summit"]
BANDS = {p: p for p in PTS}
ELEV = {"valley": 540, "mid": 858, "summit": 2190}

def series(model, steps, fl, t_valley=2.0, t_mid=5.0, precip=0.0, low_cloud=0, cloud=50):
    out = {}
    for p in PTS:
        out[p] = {}
        for s in steps:
            t = {"valley": t_valley, "mid": t_mid, "summit": -4.0}[p]
            out[p][s] = {"t_best": t, "freezing_level": fl, "snow_line": fl - 300, "precip": precip if s else None,
                         "snowfall": (precip if ELEV[p] > fl - 300 else 0.0) if s else None, "total_cloud": cloud, "low_cloud": low_cloud,
                         "t2m": t, "wind_speed_700": 20, "wind_dir_700": 270, "mslp": 1020}
    return out

def ref_today():
    z = dt.timezone.utc; now = dt.datetime.now(z)
    return now.replace(hour=0, minute=0, second=0, microsecond=0)

def test_sky_code():
    assert sky_code(2.0, 500, 540, 90, 10, False) == "snow"
    assert sky_code(2.0, 900, 540, 90, 10, False) == "sleet"
    assert sky_code(2.0, 2000, 540, 90, 10, False) == "rain"
    assert sky_code(0.0, 2000, 540, 95, 90, True) == "fog"
    assert sky_code(0.0, 2000, 540, 95, 90, False) == "cloudy"
    assert sky_code(None, None, 540, 10, None, False) == "clear"

def test_ai_model_not_in_median():
    steps = list(range(0, 73, 3)); ref = ref_today()
    al = {"gfs": series("gfs", steps, 1500), "ecmwf-ifs": series("ecmwf-ifs", steps, 1700), "ecmwf-aifs": series("ecmwf-aifs", steps, 3500)}
    vars_ = ["t_best", "freezing_level", "snow_line", "precip", "snowfall", "total_cloud", "low_cloud", "wind_speed_700"]
    div = divergence(al, list(al), PTS, steps, vars_, vote=["gfs", "ecmwf-ifs"])
    x = div["valley"]["freezing_level"][3]
    assert x["median"] == 1600 and x["n"] == 2 and x["values"]["ecmwf-aifs"] == 3500 and x["outliers"] == []
    days = daily(div, {}, ref, steps, TZ, BANDS, ELEV)
    assert days and days[0]["by_model"]["freezing_level_mean"]["ecmwf-aifs"] == 3500   # shown next to the others
    assert days[0]["freezing_level"]["max"] == 1600                                       # ... but not in the median

def test_parts_fog_and_values():
    steps = list(range(0, 73, 3)); ref = ref_today()
    al = {"gfs": series("gfs", steps, 1500, t_valley=0.0, t_mid=4.0, low_cloud=95, cloud=95)}
    div = divergence(al, ["gfs"], PTS, steps, ["t_best", "freezing_level", "snow_line", "precip", "snowfall", "total_cloud", "low_cloud", "wind_speed_700"])
    d = daily(div, {}, ref, steps, TZ, BANDS, ELEV)[1]                  # tomorrow: a full day
    assert set(d["parts"]) == {"morning", "afternoon", "evening"}
    m = d["parts"]["morning"]
    assert m["sky"] == "fog" and m["inversion"] and m["t"]["valley"] == 0.0 and m["t"]["mid"] == 4.0 and m["freezing_level"] == 1500
    assert len(m["hours"]) == 2                                          # 3-hourly steps: two per 6-hour part

def test_parts_precip_by_interval_middle():
    steps = list(range(0, 73, 3)); ref = ref_today()
    al = {"gfs": series("gfs", steps, 600, precip=1.0)}                  # snow line 300 m: snow everywhere
    div = divergence(al, ["gfs"], PTS, steps, ["t_best", "freezing_level", "snow_line", "precip", "snowfall", "total_cloud", "low_cloud", "wind_speed_700"])
    p = daily(div, {}, ref, steps, TZ, BANDS, ELEV)[1]["parts"]
    assert all(p[k]["precip_mm"] == 2.0 for k in p)                      # two 3-hour amounts per 6-hour part, none counted twice
    assert p["morning"]["sky"] == "snow" and p["morning"]["new_snow_cm"]["summit"] == 2.0

def test_outlook_trend_periods_confidence():
    ref = ref_today(); steps = list(range(0, 73, 3)) + list(range(78, 361, 6))
    al = {"gfs": series("gfs", steps, 1500, precip=0.5), "ecmwf-ifs": series("ecmwf-ifs", steps, 1600, precip=0.5),
          "ecmwf-aifs": {p: {s: v for s, v in ser.items() if s % 6 == 0} for p, ser in series("ecmwf-aifs", steps, 2400).items()}}
    o = outlook(al, ["gfs", "ecmwf-ifs"], list(al), ref, TZ, BANDS)
    assert o["models"] == ["gfs", "ecmwf-ifs"] and o["compare"] == ["ecmwf-aifs"]
    assert [d["day_index"] for d in o["trend"]] == [3, 4, 5, 6]
    d = o["trend"][0]
    assert d["freezing_level"]["median"] == 1550 and d["freezing_level"]["spread"] == 100 and d["n"] == 2
    assert d["ai_fl_delta"] == 850 and d["by_model"]["ecmwf-aifs"]["fl"] == 2400
    assert d["precip_mm"] == 2.0 and "showers" in d["signals"]          # 4 × 0.5 mm (6-hourly beyond 72 h)
    assert o["periods"] and o["periods"][0]["day_from"] == 8 and o["periods"][0]["day_to"] == 10
    late = [x for x in o["days"] if x["day_index"] == 12][0]
    assert late["confidence"]["score"] < d["confidence"]["score"]       # further ahead = less confident
