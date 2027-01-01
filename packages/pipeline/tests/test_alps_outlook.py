"""Snow chances day by day: which ensemble serves which day, percentiles, packing."""
import datetime as dt, json, pathlib, sys
import numpy as np, pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo import alps_outlook as o
from nivo.models import ecmwf_alps
from test_alps import read_png
T = lambda d, h=0: dt.datetime(2027, 1, d, h, tzinfo=dt.timezone.utc)

def test_plan_uses_the_fine_model_for_whole_days_only():
    p = o.plan(T(1, 16), T(1, 12), T(1, 0))
    assert [x[1] for x in p] == ["ens"] + ["ch2"] * 4 + ["ens"] * 10
    assert p[0][2:] == (0, 24) and p[1][2:] == (12, 36) and p[-1][2:] == (336, 360)
    p = o.plan(T(2, 7), T(2, 0), T(1, 12)); assert p[0] == (T(2), "ch2", 0, 24) and len(p) == 14      # the ensemble of the evening before
    assert all(b % 6 == 0 for _, n, a, b in p if n == "ens")                     # beyond 144 h there are only 6-hourly steps
    assert [x[1] for x in o.plan(T(1, 16), None, T(1, 0))] == ["ens"] * 15

def test_chances_and_ranges():
    a = np.zeros((21, 1, 1)); a[:7] = 12; b = np.full((51, 1, 1), 20.)
    (p0, d0, c0), (p1, d1, c1) = o.combine([a, b])
    assert p0[:, 0, 0] == pytest.approx([1 / 3, 1 / 3, 0]) and d0[:, 0, 0].tolist() == [0, 0, 12]
    assert p1[:, 0, 0].tolist() == [1, 1, 0] and c1[:, 0, 0].tolist() == [20, 20, 32]

def test_files_and_gap(tmp_path):
    days = [(T(1) + dt.timedelta(days=k), "ens", 24 * k, 24 * k + 24) for k in (0, 1, 2, 3, 4, 6)]
    src = lambda now: (days, {"ens": {"name": "E"}, "ch2": {"name": "C"}}, lambda d: np.full((51, 20, 30), 10.))
    o.render(tmp_path, T(1), src); m = json.loads((tmp_path / "alps-outlook" / "outlook.json").read_text())
    assert len(m["days"]) == 5 and m["px"] == [30, 20] and list(m["models"]) == ["ens"]        # stops before the missing day
    c = read_png(tmp_path / "alps-outlook" / m["days"][4]["c"]); assert (c[5, 5, 1] / 255) ** 2 * m["scale"]["sum"] == pytest.approx(50, abs=2)
    assert read_png(tmp_path / "alps-outlook" / m["days"][0]["p"])[0, 0].tolist() == [255, 255, 0]

def test_bilinear_follows_a_plane():
    la, lo = np.arange(49, 43, -.1), np.arange(4, 15, .1); X, Y = np.meshgrid(lo, la); lat, lon = o.grid(50)
    assert np.allclose(ecmwf_alps.bilinear((la, lo, np.array([2 * Y + X])), lat, lon)[0], 2 * lat + lon)
