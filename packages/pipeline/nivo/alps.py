"""Alps-wide weather frames for the animated map on nivorama.com (ICON-D2, 2.2 km, DWD, CC BY 4.0).

The PNGs carry NUMBERS, not colours: the site colours them, blends between hours and reads the value under a click.
Rows are equally spaced in Web Mercator, so an image laid on the four corners of `bbox` fits any slippy map exactly.
  f-HH.png  one per hour, 8-bit RGB   R = precipitation in the hour (mm)      0..SCALE["precip"]
                                      G = snowfall in the hour (cm)           0..SCALE["snow"]
                                      B = snow fallen since the run started (cm)  0..SCALE["total"]
            value = (byte / 255)^2 * scale (square-root packing: fine steps for light snow, still room for a storm)
  w-HH.png  one per 3 hours, coarse   R, G = east / north wind at 700 hPa (~3,000 m) in m/s: (byte - 128) / 2
  alps.json times, bbox, scales, run
Snow is fresh snow at 1 mm water = 1 cm, like maps.py. Model output, not radar."""
import datetime as dt, json, math, os, shutil
import numpy as np
from .common import RAW
from .maps import _field, write_rgb

BBOX = (4.4, 43.6, 14.6, 48.2)             # west, south, east, north: Lyon to the Hohe Tauern
W, WIND_W = 600, 96                        # output columns (about 1.3 km per pixel for a 2.2 km model) and the coarse wind grid
SCALE = {"precip": 16.0, "snow": 12.0, "total": 200.0}
STEPS = {"precip": 64, "snow": 64, "total": 128}


def merc(lat): return np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))

def grid(w, bbox=BBOX):
    """Pixel-centre lat / lon of a Web Mercator raster over bbox (row 0 = north)."""
    x0, y0, x1, y1 = bbox; my0, my1 = merc(y0), merc(y1)
    h = round(w * (my1 - my0) / math.radians(x1 - x0))
    lon = x0 + (np.arange(w) + .5) / w * (x1 - x0)
    lat = np.degrees(2 * np.arctan(np.exp(my1 - (np.arange(h) + .5) / h * (my1 - my0))) - np.pi / 2)
    return np.meshgrid(lon, lat)[::-1]

def weights(clat, clon, lat, lon, k=3, cell=.04):
    """Inverse-distance weights of the k nearest model cells for every pixel, found through a bucket grid (no scipy in the pipeline)."""
    clat, clon = np.asarray(clat), np.asarray(clon)
    la0, lo0 = lat.min() - 3 * cell, lon.min() - 3 * cell
    ny, nx = int((lat.max() + 3 * cell - la0) / cell) + 1, int((lon.max() + 3 * cell - lo0) / cell) + 1
    iy, ix = np.floor((clat - la0) / cell).astype(int), np.floor((clon - lo0) / cell).astype(int)
    ids = np.nonzero((iy >= 0) & (iy < ny) & (ix >= 0) & (ix < nx))[0]
    if len(ids) < k: raise ValueError("alps: the model grid does not cover the map")
    b = iy[ids] * nx + ix[ids]; o = np.argsort(b, kind="stable"); ids, b = ids[o], b[o]
    start = np.searchsorted(b, b); depth = np.arange(len(b)) - start                    # position of each cell inside its bucket
    table = np.full((ny * nx, depth.max() + 1), -1); table[b, depth] = ids
    py, px = np.floor((lat.ravel() - la0) / cell).astype(int), np.floor((lon.ravel() - lo0) / cell).astype(int)
    cand = np.concatenate([table[(py + dy) * nx + px + dx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], axis=1)
    dy = clat[cand] - lat.ravel()[:, None]; dx = (clon[cand] - lon.ravel()[:, None]) * np.cos(np.radians(lat.ravel()))[:, None]
    d2 = np.where(cand < 0, np.inf, dy * dy + dx * dx)
    near = np.argpartition(d2, k - 1, axis=1)[:, :k]; d2 = np.take_along_axis(d2, near, 1); cand = np.take_along_axis(cand, near, 1)
    if not np.isfinite(d2).all(): raise ValueError("alps: map pixels without model cells around them")
    wt = 1 / (d2 + 1e-6)
    return cand, wt / wt.sum(axis=1, keepdims=True)

def sample(v, wts, shape): return (v[wts[0]] * wts[1]).sum(axis=1).reshape(shape)

def pack(v, kind):
    """Value -> byte, rounded to STEPS levels: the last digits of a model are noise, and noise does not compress (a storm run was 11 MB)."""
    n = STEPS[kind]; return np.round(np.round(np.sqrt(np.clip(np.nan_to_num(v), 0, SCALE[kind]) / SCALE[kind]) * n) / n * 255).astype(np.uint8)


def render(run, coords, out_root, max_h=48):
    """Writes out_root/alps/. Built in a sibling folder and swapped in, so a failure never leaves half a map. Returns a short summary."""
    raw = RAW / "icon-d2" / run.strftime("%Y%m%d%H")
    acc = lambda var, s: _field(raw / f"{s:03d}_2d_{var}.grib2")
    lat, lon = grid(W); wts = weights(*coords, lat, lon); wlat, wlon = grid(WIND_W); wwts = weights(*coords, wlat, wlon)
    tmp, out = out_root / ".alps.new", out_root / "alps"
    shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    zero = np.zeros(len(coords[0])); prev_p, prev_s, prev_h = zero, zero, 0; frames, winds, size, top = [], [], 0, [0, 0]
    for h in range(1, max_h + 1):
        p, sg, sc = acc("tot_prec", h), acc("snow_gsp", h), acc("snow_con", h)
        if p is None or sg is None or sc is None: continue                              # a missing hour is spread over the next frame's rate
        s = sg + sc; n = h - prev_h
        rate = lambda a, b: np.clip(sample(np.nan_to_num(a - b), wts, lat.shape) / n, 0, None)
        rain, total = rate(p, prev_p), sample(np.nan_to_num(s), wts, lat.shape); top = [max(top[0], float(rain.max())), max(top[1], float(total.max()))]
        img = np.dstack([pack(rain, "precip"), pack(rate(s, prev_s), "snow"), pack(total, "total")])
        f = tmp / f"f-{h:02d}.png"; write_rgb(f, img); size += f.stat().st_size
        frames.append({"time": (run + dt.timedelta(hours=h)).isoformat(), "png": f.name, "hours": n}); prev_p, prev_s, prev_h = p, s, h
    if len(frames) < 12: shutil.rmtree(tmp, ignore_errors=True); raise RuntimeError(f"only {len(frames)} hourly frames")
    for h in range(0, max_h + 1, 3):
        u, v = _field(raw / f"{h:03d}_700_u.grib2"), _field(raw / f"{h:03d}_700_v.grib2")
        if u is None or v is None: continue
        uv = [np.clip(np.round(np.nan_to_num(sample(a, wwts, wlat.shape)) * 2 + 128), 0, 255).astype(np.uint8) for a in (u, v)]
        write_rgb(tmp / f"w-{h:02d}.png", np.dstack([*uv, np.zeros_like(uv[0])]))
        winds.append({"time": (run + dt.timedelta(hours=h)).isoformat(), "png": f"w-{h:02d}.png"})
    meta = {"model": "ICON-D2", "res_km": 2.2, "run": run.isoformat(), "bbox": BBOX, "px": [lat.shape[1], lat.shape[0]], "scale": SCALE,
            "attribution": "Source: Deutscher Wetterdienst (DWD), ICON-D2, CC BY 4.0", "frames": frames, "wind": winds}
    (tmp / "alps.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True); os.replace(tmp, out)
    return f"{len(frames)} h, {len(winds)} wind, {round(size / 1024)} KB, max {top[0]:.1f} mm/h, {top[1]:.0f} cm snow"
