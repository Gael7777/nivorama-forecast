"""3D map fields: snow follows altitude, clouds keep their top, frozen columns carry no 0 degC level."""
import datetime as dt, json, pathlib, sys
import numpy as np, pytest
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nivo import scene
from nivo.models import icon_d2
from nivo.maps import pixel_latlon
from nivo.common import ROOT
from test_alps import read_png

RUN = dt.datetime(2027, 1, 1, 12, tzinfo=dt.timezone.utc)
TJ = json.loads((ROOT / "terrain/out/chamonix/terrain.json").read_text(encoding="utf-8"))

@pytest.fixture
def world(monkeypatch, tmp_path):
    """Model cells every 2.2 km, ground from 900 m (west) to 3,300 m (east). Snow lies above 1,400 m (20 cm per 100 m), falls above 2,000 m,
    a fog layer fills the air up to 1,500 m, high cloud covers 50 % at 8 km. Rain/snow limit 2,000 m, 0 degC at 2,300 m."""
    lat, lon = pixel_latlon(TJ, 32); la, lo = np.meshgrid(np.arange(lat.min() - .3, lat.max() + .3, .02), np.arange(lon.min() - .4, lon.max() + .4, .028), indexing="ij"); la, lo = la.ravel(), lo.ravel()
    hs = np.interp(lo, [lon.min(), lon.max()], [900, 3300]); frozen = {"on": False}
    def field(path):
        h, rest = path.name.split("_", 1); h = int(h); rest = rest.replace(".grib2", "")
        if rest.startswith("ml"):
            k, var = rest[2:].split("_"); agl = lambda k: 10 * (66 - k) ** 1.72
            if var == "hhl": return hs + agl(int(k))
            z = hs + (agl(int(k)) + agl(int(k) + 1)) / 2; return np.where(z < 1500, 100., np.where((z > 7000) & (z < 9500), 50., 0.))
        return {"2d_hsurf": hs, "2d_h_snow": np.clip(hs - 1400, 0, None) * .002, "2d_hzerocl": hs if frozen["on"] else np.maximum(hs, 2300.), "2d_snowlmt": hs if frozen["on"] else np.maximum(hs, 2000.),
                "2d_t_2m": np.full(la.size, 260.) if frozen["on"] else 273.15 + (2300 - hs) * .0065, "2d_tot_prec": np.full(la.size, 1. * h), "2d_snow_gsp": np.where(hs > 2000, 1. * h, 0), "2d_snow_con": np.zeros(la.size)}[rest]
    scene.clear(); monkeypatch.setattr(scene, "_field", field)
    yield (la, lo), tmp_path, frozen
    scene.clear()

def load(tmp, k):
    m = json.loads((tmp / "scene/scene.json").read_text()); f = m["frames"][k]; box = read_png(tmp / "scene" / f["box"]).astype(float); g = m["grid"]
    vol = np.array([box[(i // m["tiles"]) * g:(i // m["tiles"] + 1) * g, (i % m["tiles"]) * g:(i % m["tiles"] + 1) * g] for i in range(m["nz"])])
    return m, vol, read_png(tmp / "scene" / f["flat"]).astype(float)

def test_snow_lies_by_altitude_not_by_cell(world):
    coords, tmp, _ = world; scene.render("chamonix", RUN, range(0, 25, 3), coords, tmp); m, vol, flat = load(tmp, -1)
    at = lambda z: round((z - m["z0"]) / m["dz"]); depth = (vol[..., 1] / 255) ** 2 * m["scale"]["depth"]
    assert depth[at(1050), 16, 16] < 3                                     # below the line: bare, although the cell right there is high
    assert depth[at(2400), 16, 16] == pytest.approx(200, abs=25)
    assert depth[at(300), 16, 4] == 0 and depth[at(6000), 16, 16] >= depth[at(2850), 16, 16] - 1
    fresh = (vol[..., 2] / 255) ** 2 * m["scale"]["fresh"]
    assert fresh[at(1200), 16, 16] < 2 and fresh[at(2700), 16, 16] == pytest.approx(24, abs=2)
    assert (flat[16, 16, 2] / 255) ** 2 * m["scale"]["precip"] == pytest.approx(1, abs=.05)

def test_fog_keeps_its_top_and_cirrus_is_apart(world):
    coords, tmp, _ = world; scene.render("chamonix", RUN, [0, 3, 6], coords, tmp); m, vol, flat = load(tmp, 1)
    fog = vol[:, 16, 3, 0] / 2.55; top = m["z0"] + m["dz"] * np.argmax(fog < 50)
    assert fog[0] > 95 and abs(top - 1500) <= 250                            # also below the model's own ground (900 m)
    assert vol[20:, :, :, 0].max() == 0 and flat[16, 32 + 16, 0] / 2.55 == pytest.approx(50, abs=3)

def test_levels_and_frozen_column(world):
    coords, tmp, frozen = world; scene.render("chamonix", RUN, [0, 3], coords, tmp); m, _, flat = load(tmp, 1)
    assert flat[16, 8, 0] * m["level_m"] == pytest.approx(2300, abs=50) and flat[16, 8, 1] * m["level_m"] == pytest.approx(2000, abs=50)
    frozen["on"] = True; scene.clear(); scene.render("chamonix", RUN, [0, 3], coords, tmp); _, _, flat = load(tmp, 1)
    assert flat[:, :32, :2].max() == 0                                       # ICON writes its ground height there: not a level

def test_missing_clouds_are_flagged_not_drawn_as_clear_sky(world, monkeypatch):
    coords, tmp, _ = world; f = scene._field; monkeypatch.setattr(scene, "_field", lambda p: None if "clc" in p.name else f(p))
    scene.render("chamonix", RUN, [0, 3], coords, tmp)
    assert not any(x["sky"] for x in json.loads((tmp / "scene/scene.json").read_text())["frames"])
