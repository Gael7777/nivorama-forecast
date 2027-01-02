"""The air and the snow of one destination as numbers, for the 3D map: what ICON-D2 (2.2 km, DWD, CC BY 4.0) has in every cell, not one value per valley.

Written to data/<dest>/latest/scene/ : scene.json + two small PNGs per 3-hour step. Pixels are NUMBERS (8 bits), never colours.
  v-HH.png  a box of air over the terrain square (terrain.json utm_bbox, row 0 = north): GRID x GRID columns, NZ slices from Z0 every DZ metres above sea
            level, slices laid out left to right then top to bottom (TILES per row)
              R = cloud cover (0..100 %)                 CLC on model levels
              G = snow lying on the ground (cm) that a slope at this place AND altitude has:  (byte/255)^2 * SCALE["depth"]     H_SNOW
              B = snow fallen in the last 24 h (or since the run started), same idea:        (byte/255)^2 * SCALE["fresh"]     SNOW_GSP + SNOW_CON
  s-HH.png  two tiles side by side.  left:  R = 0 degC level, G = rain/snow limit (byte * 25 m, 0 = none: the whole column is frozen), B = precipitation (mm/h, sqrt packed)
                                     right: R = cloud cover above the box (cirrus, %), G = share of the precipitation that falls as snow at the model's ground (%), B = unused
G and B of the box answer "how much snow at 1,850 m on this side of the valley?": model cells near the place are weighted by distance and by how close their
ground is to that altitude, because a 2.2 km cell has one smoothed height while the real slope crosses 1,500 m of altitude inside it.
Model output, not an observation: the avalanche bulletin keeps priority for the snow line on the ground (site: useGroundSnow)."""
import json, math, shutil, datetime as dt
import numpy as np
from .common import ROOT, RAW
from .maps import _field, pixel_latlon, write_rgb

GRID, NZ, Z0, DZ, TILES = 32, 40, 300.0, 150.0, 8
SCALE = {"depth": 500.0, "fresh": 120.0, "precip": 20.0}
LEVEL_M = 25.0
TOP = Z0 + (NZ - 1) * DZ

sq = lambda v, top: np.round(np.sqrt(np.clip(np.nan_to_num(v), 0, top) / top) * 255).astype(np.uint8)
pct = lambda v: np.round(np.clip(np.nan_to_num(v), 0, 100) * 2.55).astype(np.uint8)


class Box:
    """Everything that depends only on the destination and the model grid: which cells count, and how much, at every column of the box."""
    def __init__(self, tj, clat, clon, hsurf):
        lat, lon = pixel_latlon(tj, GRID); clat, clon = np.asarray(clat), np.asarray(clon)
        m = (clat > lat.min() - .16) & (clat < lat.max() + .16) & (clon > lon.min() - .22) & (clon < lon.max() + .22)
        self.ids = np.nonzero(m)[0]
        if len(self.ids) < 30: raise ValueError("scene: the model grid does not cover the destination")
        self.hs = np.asarray(hsurf, float)[self.ids]
        dy = (clat[self.ids] - lat.ravel()[:, None]) * 111.2; dx = (clon[self.ids] - lon.ravel()[:, None]) * 111.2 * np.cos(np.radians(lat.ravel()))[:, None]
        d2 = dx * dx + dy * dy                                            # km2, column x cell
        near = np.exp(-d2 / (2 * 1.2 ** 2)) + 1e-9 / (d2 + 1)              # air and levels: about one model cell of smoothing
        self.near = near / near.sum(1, keepdims=True)
        self.z = Z0 + DZ * np.arange(NZ)
        side = np.exp(-d2 / (2 * 4.0 ** 2)) + 1e-7 / (d2 + 1)              # snow: the same side of the valley (4 km), at the same altitude (+- 180 m)
        self.side, self.alt = side, np.exp(-(self.hs[:, None] - self.z[None]) ** 2 / (2 * 180.0 ** 2))                 # column x cell, cell x slice
        mean = lambda x: (self.side @ (self.alt * x[:, None])) / self.ws
        self.ws = self.side @ self.alt; self.zm = mean(self.hs); self.var = np.maximum(mean(self.hs ** 2) - self.zm ** 2, 0) + 50.0 ** 2
        self.dz = np.clip(self.z[None] - self.zm, None, 100)               # above the highest model ground the last value is kept; below the lowest the trend goes on

    def near_mean(self, v, ok=None):
        """Column means of a per-cell field (cells with ok = False do not count; a column without any valid cell -> nan)."""
        ok = np.isfinite(v) if ok is None else ok & np.isfinite(v)
        n = self.near @ ok.astype(float)
        return np.where(n > .02, self.near @ np.where(ok, v, 0) / np.maximum(n, 1e-12), np.nan).reshape(GRID, GRID)

    def by_altitude(self, v):
        """Per-cell field -> column x slice: its value on a slope at that altitude (local linear fit in altitude, so valley floors are not painted with the snow of the slopes above)."""
        v = np.nan_to_num(v).astype(float); m = (self.side @ (self.alt * v[:, None])) / self.ws
        slope = ((self.side @ (self.alt * (v * self.hs)[:, None])) / self.ws - m * self.zm) / self.var
        return np.maximum(0, m + np.maximum(0, slope) * self.dz)

    def air(self, clc, zf):
        """Cloud cover on model levels (level x cell, heights zf) -> column x slice. Below the model's ground (real valleys are deeper than the model's): the lowest level."""
        o = np.argsort(zf[:, 0]); zf, clc = zf[o], np.nan_to_num(clc[o]); cells = np.empty((len(self.ids), NZ))
        for c in range(len(self.ids)): cells[c] = np.interp(self.z, zf[:, c], clc[:, c])
        return self.near @ cells

    def tiles(self, a):
        """column x slice -> one image, slices left to right, top to bottom"""
        v = a.T.reshape(NZ, GRID, GRID); rows = NZ // TILES
        return v.reshape(rows, TILES, GRID, GRID).transpose(0, 2, 1, 3).reshape(rows * GRID, TILES * GRID)


def render(dest, run, steps, coords, out_dir):
    """Writes out_dir/scene/. Built beside it and swapped in, so a failure never leaves half a scene. Returns a short summary."""
    from .models import icon_d2
    tj = json.loads((ROOT / "terrain" / "out" / dest / "terrain.json").read_text(encoding="utf-8")); raw = RAW / "icon-d2" / run.strftime("%Y%m%d%H")
    hs = _cached(raw / "000_2d_hsurf.grib2")
    if hs is None: raise RuntimeError("no model ground height (HSURF)")
    b = Box(tj, *coords, hs); f = lambda s, name: _cached(raw / f"{s:03d}_{name}.grib2")
    cut = lambda v: None if v is None else v[b.ids]
    half = {k: cut(f(0, f"ml{k}_hhl")) for k in icon_d2.CLOUD_HALF}
    full = {k: (half[k] + half[k + 1]) / 2 for k in icon_d2.CLOUD_LEVELS if half.get(k) is not None and half.get(k + 1) is not None}
    tmp, out = out_dir / ".scene.new", out_dir / "scene"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    zero = np.zeros(len(b.ids)); snow_at = lambda s: zero if s == 0 else (lambda g, c: None if g is None else g + (np.nan_to_num(c) if c is not None else 0))(cut(f(s, "2d_snow_gsp")), cut(f(s, "2d_snow_con")))
    ss = [s for s in steps if s <= 48 and s % 3 == 0]; frames, size, clouds = [], 0, 0
    for s in ss:
        lv = [(k, cut(f(s, f"ml{k}_clc"))) for k in full]; lv = [(k, v) for k, v in lv if v is not None]
        depth, fl, sl, t2 = cut(f(s, "2d_h_snow")), cut(f(s, "2d_hzerocl")), cut(f(s, "2d_snowlmt")), cut(f(s, "2d_t_2m"))
        a, z = (s - 3, s) if s else (0, 3)                                # rate over the 3 h that end now (step 0: the 3 h to come)
        rain = lambda h: zero if h == 0 else cut(f(h, "2d_tot_prec"))
        p0, p1, s0, s1, now, before = rain(a), rain(z), snow_at(a), snow_at(z), snow_at(s), snow_at(max(0, s - 24))
        if depth is None or fl is None or any(x is None for x in (p0, p1, s0, s1, now, before)): continue
        sky = len(lv) >= .8 * len(full) and len(full) >= 12
        box = np.zeros((NZ * GRID * GRID // (TILES * GRID), TILES * GRID, 3), np.uint8); flat = np.zeros((GRID, 2 * GRID, 3), np.uint8)
        if sky:
            zf, clc = np.array([full[k] for k, _ in lv]), np.array([v for _, v in lv])
            box[..., 0] = b.tiles(pct(b.air(clc, zf))); clouds += 1
            flat[:, GRID:, 0] = pct(b.near_mean(np.where(zf > TOP, np.nan_to_num(clc), 0).max(0)))
        box[..., 1] = b.tiles(sq(b.by_altitude(depth * 100), SCALE["depth"])); box[..., 2] = b.tiles(sq(b.by_altitude(np.clip(now - before, 0, None)), SCALE["fresh"]))
        # ICON writes its own ground height when the whole column is below 0 degC (see derive.below_ground): those cells carry no level
        real = lambda v: v > b.hs + 60 if t2 is None else (v > b.hs + 60) | (t2 > 273.15)
        lev = lambda v: np.zeros((GRID, GRID), np.uint8) if v is None else np.nan_to_num(np.round(np.clip(b.near_mean(v, real(v)), 0, 6375) / LEVEL_M)).astype(np.uint8)
        rate = np.clip(p1 - p0, 0, None) / 3; flat[:, :GRID, 0], flat[:, :GRID, 1] = lev(fl), lev(sl); flat[:, :GRID, 2] = sq(b.near_mean(rate), SCALE["precip"])
        flat[:, GRID:, 1] = pct(100 * np.clip(b.near_mean(np.clip(s1 - s0, 0, None) / 3) / np.maximum(b.near_mean(rate), .02), 0, 1))
        fr = {"time": (run + dt.timedelta(hours=s)).isoformat(), "box": f"v-{s:02d}.png", "flat": f"s-{s:02d}.png", "sky": bool(sky)}
        for name, px in ((fr["box"], box), (fr["flat"], flat)): write_rgb(tmp / name, px); size += (tmp / name).stat().st_size
        frames.append(fr)
    if len(frames) < 2: shutil.rmtree(tmp, ignore_errors=True); raise RuntimeError(f"only {len(frames)} steps")
    (tmp / "scene.json").write_text(json.dumps({"version": "scene-v1", "destination": dest, "model": "icon-d2", "run": run.isoformat(), "attribution": icon_d2.META["attribution"], "bbox_utm": tj["utm_bbox"],
        "grid": GRID, "nz": NZ, "z0": Z0, "dz": DZ, "tiles": TILES, "level_m": LEVEL_M, "scale": SCALE, "frames": frames}, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True); tmp.replace(out)
    return f"{len(frames)} steps, {clouds} with clouds, {round(size / 1024)} KB"


_CACHE = {}
def _cached(path):
    """Decoded fields shared by all destinations of a batch (540,000 cells x float32: ~2 MB each). clear() frees them."""
    if path not in _CACHE: v = _field(path); _CACHE[path] = None if v is None else v.astype(np.float32)
    return _CACHE[path]
def clear(): _CACHE.clear()
