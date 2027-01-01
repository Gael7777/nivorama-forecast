"""What went wrong in the last days of December 2026: clamped ICON-D2 freezing level, expired avalanche levels, one slow server stopping a cycle."""
import datetime as dt, io, json, pathlib, sys, time, xml.etree.ElementTree as ET
import pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo import avalanche, mirror
from nivo.normalise import normalise

def icon(t2m, hzero, profile):
    d = {("2t", "heightAboveGround", 2): {3: t2m + 273.15}, ("HZEROCL", "unknown", 0): {3: hzero}, ("SNOWLMT", "unknown", 0): {3: hzero}}
    for lev, h, t in profile: d[("t", "isobaricInhPa", lev)] = {3: t + 273.15}; d[("gh", "isobaricInhPa", lev)] = {3: h}
    pts = [{"id": "valley", "elev": 1560}]
    return normalise("icon-d2", {"valley": d}, {("valley", ("tp", "surface", 0)): [(0, 3, 10.0)]}, pts, [3])["valley"][3]

def test_icon_ground_height_is_not_a_freezing_level():
    davos = icon(-9, 1814, [(950, 560, 1), (850, 1450, -6), (700, 2950, -15)])      # 31 Dec: 1,814 m is the model's ground
    assert 560 < davos["freezing_level"] < 750 and davos["snow_line"] < 560 and davos["snowfall"] > 10
    frozen = icon(-9, 1814, [(950, 560, -2), (850, 1450, -6), (700, 2950, -15)])
    assert frozen["freezing_level"] == 0 and frozen["snow_line"] == 0

def test_real_icon_freezing_level_is_kept():
    assert icon(4, 2200, [(850, 1450, 5), (700, 2950, -5)])["freezing_level"] == 2200
    assert icon(-3, 2150, [(950, 560, -4), (850, 1450, 5), (700, 2950, -6)])["freezing_level"] == 2150      # cold valley under warm air

BRA = """<BULLETINS_NEIGE_AVALANCHE DATEBULLETIN="2026-12-31T16:00:00" DATEVALIDITE="2027-01-01T18:00:00"><CARTOUCHERISQUE><RISQUE RISQUE1="3" LOC1="&lt;2000" RISQUE2="4" LOC2="&gt;2000" ALTITUDE="2000" RISQUEMAXI="4"/></CARTOUCHERISQUE></BULLETINS_NEIGE_AVALANCHE>"""
CFG = {"provider": "meteofrance-bra", "massif": "Mont-Blanc"}

def test_bulletin_with_a_key_comes_from_the_api(monkeypatch):
    seen = []
    def urlopen(req, timeout): seen.append((req.full_url, req.headers)); return io.BytesIO(BRA.encode())
    monkeypatch.setenv("METEOFRANCE_API_KEY", "k"); monkeypatch.setattr(avalanche.urllib.request, "urlopen", urlopen)
    b = avalanche.bra(CFG, dt.datetime(2027, 1, 1, 16, tzinfo=dt.timezone.utc))
    assert "id-massif=3&" in seen[0][0] and seen[0][1]["Apikey"] == "k"
    assert (b["status"], b["max_level"], b["valid_to"]) == ("current", 4, "2027-01-01T18:00:00+01:00")
    assert avalanche.bra(CFG, dt.datetime(2027, 1, 1, 17, 30, tzinfo=dt.timezone.utc))["status"] == "stale"

def test_expired_level_is_not_in_the_summary(tmp_path):
    from nivo.cli import build_alps_summary
    for dest, status in (("a", "stale"), ("b", "current")):
        d = tmp_path / dest / "latest"; d.mkdir(parents=True)
        (d / "conditions.json").write_text(json.dumps({"days": [], "avalanche": {"status": status, "max_level": 3, "valid_to": "x", "ratings": [{"level": 3}]}}))
    build_alps_summary(tmp_path); out = json.loads((tmp_path / "alps-summary.json").read_text())["destinations"]
    assert out["a"]["avalanche_level"] is None and out["a"]["avalanche"]["max_level"] is None and out["b"]["avalanche_level"] == 3

def test_slow_server_is_given_up():
    with pytest.raises(TimeoutError): mirror.limited(lambda: time.sleep(5), .1)
    assert mirror.limited(lambda: 7, 5) == 7
    with pytest.raises(KeyError): mirror.limited(lambda: {}["x"], 5)

def test_incomplete_run_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(mirror, "fields", lambda *a, **k: [({"step": "3"}, b"x"), ({"step": "3"}, b"y"), ({"step": "6"}, b"z")])
    with pytest.raises(RuntimeError): mirror.retrieve(dt.datetime(2027, 1, 1), "ifs", [3, 6], "sfc", ["2t", "tp"], tmp_path / "x")
