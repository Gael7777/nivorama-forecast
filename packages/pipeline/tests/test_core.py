"""Fixed-fixture tests for derivations, de-accumulation and the rules engine (deterministic, no network)."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo.derive import freezing_level, profile_value_at, wind, snowfall_cm, ground_snow_line
from nivo.extract import deaccumulate
from nivo.analyse import rules

def test_freezing_level_highest_crossing():
    # inversion: 0 °C crossed twice (cold valley, warm layer, cold aloft) -> highest crossing
    prof = [(500, -5), (1200, 3), (2000, 0.0), (3000, -6)]
    assert round(freezing_level(prof)) == 2000

def test_freezing_level_none_when_all_below():
    assert freezing_level([(500, -2), (3000, -15)]) is None

def test_profile_interp_and_bounds():
    assert profile_value_at(1500, [(1000, 0), (2000, -10)]) == -5
    assert profile_value_at(4000, [(1000, 0), (2000, -10)]) is None

def test_wind_from_north():
    sp, d = wind(0.0, -10.0)          # v<0: air moving south = wind FROM north
    assert round(sp) == 36 and round(d) == 0

def test_snowfall_linear_band():
    assert snowfall_cm(10, 1500, 1700) == 10 and snowfall_cm(10, 1500, 1300) == 0 and snowfall_cm(10, 1500, 1500) == 5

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
