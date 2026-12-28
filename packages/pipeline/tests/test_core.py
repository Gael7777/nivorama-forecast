"""Fixed-fixture tests for derivations, de-accumulation and the rules engine (deterministic, no network)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo.derive import freezing_level, isotherm_level, profile_value_at, wind, snowfall_cm, snow_ratio, ground_snow_line
from nivo.extract import deaccumulate
from nivo.analyse import rules

def test_freezing_level_highest_crossing():
    # inversion: 0 °C crossed twice (cold valley, warm layer, cold aloft) -> highest crossing
    prof = [(500, -5), (1200, 3), (2000, 0.0), (3000, -6)]
    assert round(freezing_level(prof)) == 2000

def test_freezing_level_zero_when_all_below_and_none_when_all_above():
    # cold winter storm: whole column below 0 °C -> 0 m (must NOT return None, or ECMWF snowfall drops!)
    assert freezing_level([(500, -2), (3000, -15)]) == 0.0
    assert freezing_level([(500, 15), (3000, 3)]) is None
    assert round(isotherm_level([(1000, -2), (3000, -14)], -10.0)) == 2333

def test_profile_interp_and_bounds():
    assert profile_value_at(1500, [(1000, 0), (2000, -10)]) == -5
    assert profile_value_at(4000, [(1000, 0), (2000, -10)]) is None

def test_wind_from_north():
    sp, d = wind(0.0, -10.0)          # v<0: air moving south = wind FROM north
    assert round(sp) == 36 and round(d) == 0

def test_snowfall_linear_band_and_temp_ratio():
    assert snowfall_cm(10, 1500, 1700) == 10 and snowfall_cm(10, 1500, 1300) == 0 and snowfall_cm(10, 1500, 1500) == 5
    # cold powder (-15 °C -> 15:1) produces more snow depth than wet snow (+0.5 °C -> 7:1)
    assert snowfall_cm(10, 0, 2000, t_c=-15.0) == 15.0
    assert snowfall_cm(10, 0, 2000, t_c=0.5) == 7.0
    assert snow_ratio(None) == 1.0

def test_normalise_gfs_zero_cloud_and_ecmwf_cold_column():
    from nivo.normalise import normalise
    pts = [{"id": "valley", "elev": 1000}]
    # GFS with 0.0% clear sky must NOT be turned into None
    gfs_inst = {"valley": {("tcc", "atmosphere", 0): {3: 0.0}, ("2t", "heightAboveGround", 2): {3: 273.15}}}
    gfs_out = normalise("gfs", gfs_inst, {}, pts, [3])
    assert gfs_out["valley"][3]["total_cloud"] == 0.0
    # ECMWF with entire column below 0 °C must keep freezing_level=0.0, snow_line=0.0, and positive snowfall!
    ifs_inst = {"valley": {
        ("2t", "heightAboveGround", 2): {3: 268.15},
        ("t", "isobaricInhPa", 1000): {3: 271.15}, ("gh", "isobaricInhPa", 1000): {3: 200.0},
        ("t", "isobaricInhPa", 700): {3: 258.15}, ("gh", "isobaricInhPa", 700): {3: 3000.0},
    }}
    ifs_acc = {("valley", ("tp", "surface", 0)): [(0, 3, 0.010)]}   # 10 mm in m
    ifs_out = normalise("ecmwf-ifs", ifs_inst, ifs_acc, pts, [3])
    assert ifs_out["valley"][3]["freezing_level"] == 0.0
    assert ifs_out["valley"][3]["snow_line"] == 0.0
    assert ifs_out["valley"][3]["snowfall"] > 10.0

def test_alps_summary_builder(tmp_path):
    import json
    from nivo.cli import build_alps_summary
    d = tmp_path / "chamonix" / "latest"; d.mkdir(parents=True)
    (d / "conditions.json").write_text(json.dumps({
        "generated_at": "2026-12-21T06:00:00+00:00",
        "models": [{"id": "icon-d2", "status": "ok"}],
        "days": [{"date": "2026-12-21", "freezing_level": {"min": 1100, "max": 1300}, "confidence": "high",
                  "trust": {"score": 82}, "bands": {"valley": {"t_min": -5, "t_max": 1}, "summit": {"new_snow_cm": 12}}, "phenomena": []}],
        "avalanche": {"status": "current", "ratings": [{"level": 3}], "url": "https://www.slf.ch/"},
    }), encoding="utf-8")
    res = build_alps_summary(tmp_path)
    assert res["destinations"] == 1
    out = json.loads((tmp_path / "alps-summary.json").read_text(encoding="utf-8"))
    assert out["destinations"]["chamonix"]["avalanche"]["max_level"] == 3
    assert out["destinations"]["chamonix"]["snow72_summit_cm"] == 12.0

def test_deaccumulate_gfs_buckets():
    # GFS: f003 = 0-3 h, f006 = 0-6 h, f009 = 6-9 h, f012 = 6-12 h
    rows = [(0, 3, 1.0), (0, 6, 3.0), (6, 9, 2.0), (6, 12, 2.5)]
    assert deaccumulate(rows, [0, 3, 6, 9, 12]) == {3: 1.0, 6: 2.0, 9: 2.0, 12: 0.5}

def test_rules_agreement():
    ph = [{"id": "inv", "detect": {"all": [{"var": "t2m", "at": "valley", "op": "<", "ref": {"var": "t_at_elev", "at": "mid"}, "delta": -1}]}}]
    series = {"a": {"valley": {3: {"t2m": -8}}, "mid": {3: {"t_at_elev": -2}}},
              "b": {"valley": {3: {"t2m": -1}}, "mid": {3: {"t_at_elev": -2}}},
              "c": {"valley": {3: {"t2m": None}}, "mid": {3: {"t_at_elev": -2}}}}
    r = rules(ph, series, ["a", "b", "c"], [3])
    assert r["inv"][3] == {"agreement": 0.5, "n": 2}     # c has no data -> excluded, not counted as "no"


def test_prune_raw_keeps_recent_runs_only(tmp_path):
    import datetime as dt
    from nivo.cli import prune_raw
    now = dt.datetime(2026, 11, 29, 18, tzinfo=dt.timezone.utc)
    for rel in ("icon-d2/2026112915", "icon-d2/2026112700", "gfs/2026112812", "obs/somefile"):
        (tmp_path / rel).mkdir(parents=True)
    assert prune_raw(12, tmp_path, now) == 2
    assert (tmp_path / "icon-d2/2026112915").exists() and (tmp_path / "obs/somefile").exists()
    assert not (tmp_path / "icon-d2/2026112700").exists() and not (tmp_path / "gfs/2026112812").exists()

def test_prune_raw_never_deletes_runs_in_use(tmp_path):
    # a run older than keep_hours that the current refresh still uses must stay cached for the next destination
    import datetime as dt
    from nivo.cli import prune_raw
    now = dt.datetime(2026, 12, 1, 0, 30, tzinfo=dt.timezone.utc)
    for rel in ("ecmwf-ifs/2026113012", "gfs/2026113000"):
        (tmp_path / rel).mkdir(parents=True)
    assert prune_raw(12, tmp_path, now, keep_runs={"2026113012"}) == 1
    assert (tmp_path / "ecmwf-ifs/2026113012").exists() and not (tmp_path / "gfs/2026113000").exists()


def test_ground_snow_line_is_not_the_rain_snow_limit():
    # spring: snow lying from ~1500 m even though it would rain up to 2500 m
    assert ground_snow_line([(1000, 0), (2000, 65), (3000, 185)]) == (1500, "between")
    assert ground_snow_line([(1000, 0), (2000, 45)]) == (1111, "between")
    assert ground_snow_line([(1000, 20), (2000, 60)]) == (1000, "below")
    assert ground_snow_line([(1000, 0), (2000, 2)]) == (2000, "above")
    assert ground_snow_line([(1000, None)]) == (None, None)

def test_ground_snow_ignores_coarse_models():
    # GFS has one depth per 25 km cell (same in the valley and on the summit): it must not put snow on the valley floor
    from nivo.cli import ground_snow
    pts = [{"id": "valley", "elev": 800}, {"id": "mid", "elev": 2000}, {"id": "summit", "elev": 3000}]
    al = {"gfs": {p: {0: {"snow_depth": 25}} for p in ("valley", "mid", "summit")},
          "icon-d2": {"valley": {0: {"snow_depth": 0}}, "mid": {0: {"snow_depth": 65}}, "summit": {0: {"snow_depth": 185}}}}
    meta = [{"id": "gfs", "status": "ok", "res_km": 25}, {"id": "icon-d2", "status": "ok", "res_km": 2.2}]
    g = ground_snow(al, meta, pts, [0])
    assert g["models"] == ["icon-d2"] and g["line"] == [1500] and g["state"] == ["between"]
    assert ground_snow({"gfs": al["gfs"]}, meta[:1], pts, [0])["line"] == [None]


def test_slf_station_rows_are_read(tmp_path, monkeypatch):
    """Rows as the SLF measurement API returns them: half-hourly, wind in m/s, only whole hours kept."""
    import io, json
    from nivo import observations as o
    rows = [{"station_code": "ZER4", "measure_date": f"2026-12-28T06:{m}:00Z", "HS": 84.0, "TA_30MIN_MEAN": -6.4, "RH_30MIN_MEAN": 71, "VW_30MIN_MEAN": 2.0, "VW_30MIN_MAX": 5.0, "DW_30MIN_MEAN": 210} for m in ("00", "30")]
    asked = []
    monkeypatch.setattr(o, "OUT", tmp_path); monkeypatch.setattr(o.urllib.request, "urlopen", lambda r, timeout: asked.append(r.full_url) or io.BytesIO(json.dumps(rows).encode()))
    assert o.slf_imis("zermatt", [{"id": "slf-ZER4", "code": "ZER4"}]) == {"slf-ZER4": 1}
    assert asked == ["https://measurement-api.slf.ch/public/api/imis/station/ZER4/measurements"]
    h = json.loads((tmp_path / "zermatt/obs/slf-ZER4.json").read_text())["hours"]["2026-12-28T06:00:00+00:00"]
    assert h["snow_depth"] == 84 and h["t"] == -6.4 and h["wind"] == 7.2
