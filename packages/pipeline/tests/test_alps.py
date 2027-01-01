"""Alps map frames: georeferencing, interpolation and the packed numbers, on a synthetic scattered grid."""
import datetime as dt, json, math, pathlib, struct, sys, zlib
import numpy as np, pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo import alps

RUN = dt.datetime(2026, 12, 28, 6, tzinfo=dt.timezone.utc)

def model_grid():
    rng = np.random.default_rng(1)
    lat, lon = np.meshgrid(np.arange(43.2, 48.7, .02), np.arange(3.9, 15.1, .028), indexing="ij")
    return lat.ravel() + rng.uniform(-.004, .004, lat.size), lon.ravel() + rng.uniform(-.004, .004, lat.size)

def read_png(path):
    b = path.read_bytes(); w, h, _, ct = struct.unpack(">IIBB", b[16:26]); assert ct == 2
    i, data = 8, b""
    while i < len(b):
        n = struct.unpack(">I", b[i:i + 4])[0]
        if b[i + 4:i + 8] == b"IDAT": data += b[i + 8:i + 8 + n]
        i += 12 + n
    rows = np.frombuffer(zlib.decompress(data), np.uint8).reshape(h, 1 + w * 3); f, px = rows[0, 0], rows[:, 1:].reshape(h, w, 3)
    assert (rows[:, 0] == f).all() and f in (0, 1, 2)
    return px if f == 0 else np.cumsum(px, axis=2 - f if f == 2 else 1, dtype=np.uint8)

def test_grid_is_web_mercator_north_up():
    lat, lon = alps.grid(100)
    assert lat[0, 0] > lat[-1, 0] and lon[0, 0] < lon[0, -1]
    steps = np.diff(alps.merc(lat[:, 0]))
    assert np.allclose(steps, steps[0])                                  # equal steps in Mercator, not in degrees
    assert abs(steps[0]) == pytest.approx(math.radians(lon[0, 1] - lon[0, 0]), rel=.01)      # square pixels

def test_interpolation_follows_a_plane():
    la, lo = model_grid(); lat, lon = alps.grid(120)
    w = alps.weights(la, lo, lat, lon)
    assert np.allclose(w[1].sum(axis=1), 1)
    assert np.abs(alps.sample(2 * la + 3 * lo, w, lat.shape) - (2 * lat + 3 * lon)).max() < .1

def test_grid_not_covering_the_map_is_an_error():
    la, lo = model_grid(); lat, lon = alps.grid(60); west = lo < 9
    with pytest.raises(ValueError): alps.weights(la[west], lo[west], lat, lon)

def fields(la, lo, missing=()):
    """2 mm of rain per hour everywhere, 1 cm of snow per hour east of 9°E, steady 10 m/s westerly."""
    def f(path):
        h, rest = path.name.split("_", 1); h = int(h)
        if h in missing and "2d" in rest: return None
        return {"2d_tot_prec.grib2": np.full(la.size, 2. * h), "2d_snow_gsp.grib2": np.where(lo > 9, 1. * h, 0), "2d_snow_con.grib2": np.zeros(la.size),
                "700_u.grib2": np.full(la.size, 10.), "700_v.grib2": np.zeros(la.size)}[rest]
    return f

def test_frames_hold_hourly_rates_and_totals(tmp_path, monkeypatch):
    la, lo = model_grid(); monkeypatch.setattr(alps, "_field", fields(la, lo, missing=(5,)))
    alps.render(RUN, (la, lo), tmp_path, after=None)
    meta = json.loads((tmp_path / "alps" / "alps.json").read_text()); times = [f["time"] for f in meta["frames"]]
    assert len(times) == 47 and "2026-12-28T11:00:00+00:00" not in times and not (tmp_path / ".alps.new").exists()
    un = lambda px, k: (px / 255) ** 2 * meta["scale"][k]
    for f in (meta["frames"][0], next(f for f in meta["frames"] if f["hours"] == 2)):    # also after the missing hour: still a rate per hour
        px = read_png(tmp_path / "alps" / f["png"])
        assert un(px[50, 10, 0], "precip") == pytest.approx(2, abs=.1)
        assert px[50, 10, 1] == 0 and un(px[50, -10, 1], "snow") == pytest.approx(1, abs=.1)
    last = read_png(tmp_path / "alps" / meta["frames"][-1]["png"])
    assert un(last[50, -10, 2], "total") == pytest.approx(48, abs=1)
    w = read_png(tmp_path / "alps" / meta["wind"][0]["png"])
    assert (int(w[5, 5, 0]) - 128) / 2 == 10 and w[5, 5, 1] == 128

def test_a_failed_run_keeps_the_previous_map(tmp_path, monkeypatch):
    la, lo = model_grid(); (tmp_path / "alps").mkdir(); (tmp_path / "alps" / "alps.json").write_text("old")
    monkeypatch.setattr(alps, "_field", fields(la, lo, missing=range(1, 45)))
    with pytest.raises(RuntimeError): alps.render(RUN, (la, lo), tmp_path, after=None)
    assert (tmp_path / "alps" / "alps.json").read_text() == "old"

def test_the_map_goes_on_with_the_next_model(tmp_path, monkeypatch):
    la, lo = model_grid(); monkeypatch.setattr(alps, "_field", fields(la, lo)); last = RUN + dt.timedelta(hours=48)
    def tail(run, at, lat, lon):
        assert (run, at) == (RUN, last); one = np.ones(lat.shape)
        return {"id": "icon-ch2", "name": "N"}, {last + dt.timedelta(hours=h): (one * (70 + 3 * h), one * (40 + 1.5 * h)) for h in range(0, 73, 3)}     # its own totals, from its own start
    alps.render(RUN, (la, lo), tmp_path, after=(tail, lambda *a: {last + dt.timedelta(hours=6): [np.zeros((2, 2))] * 2}))
    meta = json.loads((tmp_path / "alps" / "alps.json").read_text()); f = meta["frames"]
    assert len(f) == 72 and [f[47]["hours"], f[48]["hours"], f[-1]["png"]] == [1, 3, "f-120.png"] and meta["then"]["id"] == "icon-ch2" and meta["wind"][-1]["png"] == "w-054.png"
    un = lambda b, k: (b / 255) ** 2 * meta["scale"][k]
    a, b, z = (read_png(tmp_path / "alps" / f[i]["png"]) for i in (47, 48, 71))
    assert un(b[50, -10, 0], "precip") == pytest.approx(3, abs=.1) and un(b[50, -10, 1], "snow") == pytest.approx(1.5, abs=.1)
    assert un(a[50, -10, 2], "total") == pytest.approx(48, abs=1.5) and un(z[50, -10, 2], "total") == pytest.approx(48 + 108, abs=3)      # no jump where the models change
