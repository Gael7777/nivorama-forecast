"""Alps-wide weather frames for the animated map on nivorama.com: five days.
Hours 1 to 48: ICON-D2 (2.2 km, DWD), one frame per hour. Then one frame per 3 hours to 120 h from MeteoSwiss ICON-CH2-EPS (2.1 km, control run), or from the
ECMWF 0.1 degree forecast when that one is missing. The total goes on from where ICON-D2 stopped. Days 6 to 15: alps_outlook.py (chances, not one run).

The PNGs carry NUMBERS, not colours: the site colours them, blends between hours and reads the value under a click.
Rows are equally spaced in Web Mercator, so an image laid on the four corners of `bbox` fits any slippy map exactly.
  f-HHH.png one per hour (per 3 hours after 48 h), 8-bit RGB   R = precipitation (mm per hour)        0..SCALE["precip"]
                                      G = snowfall (cm per hour)             0..SCALE["snow"]
                                      B = snow fallen since the run started (cm)  0..SCALE["total"]
            value = (byte / 255)^2 * scale (square-root packing: fine steps for light snow, still room for a storm)
  w-HHH.png one per 3 hours, coarse   R, G = east / north wind at 700 hPa (~3,000 m) in m/s: (byte - 128) / 2
  alps.json times, bbox, scales, run
Snow is fresh snow at 1 mm water = 1 cm, like maps.py. Model output, not radar."""
import datetime as dt, json, math, os, shutil, sys
import numpy as np
from .common import RAW
from .maps import _field, write_rgb

BBOX = (4.4, 43.6, 14.6, 48.2)             # west, south, east, north: Lyon to the Hohe Tauern
W, WIND_W = 600, 96                        # output columns (about 1.3 km per pixel for a 2.2 km model) and the coarse wind grid
SCALE = {"precip": 16.0, "snow": 12.0, "total": 300.0}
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


def tail(run, last, lat, lon, max_h=120):
    """What comes after ICON-D2: (meta, {valid time: (precipitation, snow) since that model's start, on the map}); includes the time `last`, where it takes over."""
    from .models import ecmwf_alps, icon_ch2
    def steps(r, step_end): return [s for s in range(int((last - r).total_seconds() // 3600), step_end + 1, 3) if r + dt.timedelta(hours=s) <= run + dt.timedelta(hours=max_h)]
    def ch2():
        r = icon_ch2.latest(); w = weights(*icon_ch2.coords(), lat, lon)
        return icon_ch2.META, r, {s: [sample(np.nan_to_num(x), w, lat.shape) for x in v] for s, v in icon_ch2.accumulated(r, steps(r, 120)).items()}
    def ifs():
        r = ecmwf_alps.latest("oper", 144)
        return {**ecmwf_alps.META, "id": "ecmwf-ifs", "name": "ECMWF IFS"}, r, {s: [ecmwf_alps.bilinear(x, lat, lon) for x in v] for s, v in ecmwf_alps.accumulated(r, steps(r, 144), BBOX).items()}
    for source in (ch2, ifs):
        try:
            meta, r, acc = source(); out = {r + dt.timedelta(hours=s): v for s, v in acc.items()}
            if last not in out or len(out) < 9: raise RuntimeError(f"only {len(out)} steps")
            return {**{k: meta[k] for k in ("id", "name", "res_km", "attribution")}, "run": r.isoformat(), "from": last.isoformat()}, out
        except Exception as e: print(f"alps map {source.__name__} failed: {str(e)[:160]}", file=sys.stderr)
    return None, {}

def tail_wind(last, end, lat, lon):
    """Wind at 700 hPa from ECMWF, every 6 hours after ICON-D2."""
    from .models import ecmwf_alps
    try:
        r = ecmwf_alps.latest("wind", 144); h = lambda t: int((t - r).total_seconds() // 3600)
        ss = [s for s in range(h(last) // 6 * 6 + 6, min(h(end), 144) + 1, 6)]
        return {r + dt.timedelta(hours=s): [ecmwf_alps.bilinear(x, lat, lon) for x in v] for s, v in ecmwf_alps.wind700(r, ss, BBOX).items()}
    except Exception as e: print(f"alps map wind failed: {str(e)[:160]}", file=sys.stderr); return {}


def render(run, coords, out_root, max_h=48, after=(tail, tail_wind)):
    """Writes out_root/alps/. Built in a sibling folder and swapped in, so a failure never leaves half a map. Returns a short summary."""
    raw = RAW / "icon-d2" / run.strftime("%Y%m%d%H")
    acc = lambda var, s: _field(raw / f"{s:03d}_2d_{var}.grib2")
    lat, lon = grid(W); wts = weights(*coords, lat, lon); wlat, wlon = grid(WIND_W); wwts = weights(*coords, wlat, wlon)
    tmp, out = out_root / ".alps.new", out_root / "alps"
    shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    zero = np.zeros(len(coords[0])); prev_p, prev_s, prev_h = zero, zero, 0; frames, winds, size, top = [], [], 0, [0, 0]; total = None
    def frame(t, n, rain, snow, tot):
        nonlocal size, total, top
        total = tot; top = [max(top[0], float(rain.max())), max(top[1], float(tot.max()))]
        f = tmp / f"f-{int((t - run).total_seconds() // 3600):03d}.png"
        write_rgb(f, np.dstack([pack(rain, "precip"), pack(snow, "snow"), pack(tot, "total")])); size += f.stat().st_size
        frames.append({"time": t.isoformat(), "png": f.name, "hours": n})
    for h in range(1, max_h + 1):
        p, sg, sc = acc("tot_prec", h), acc("snow_gsp", h), acc("snow_con", h)
        if p is None or sg is None or sc is None: continue                              # a missing hour is spread over the next frame's rate
        s = sg + sc; n = h - prev_h
        rate = lambda a, b: np.clip(sample(np.nan_to_num(a - b), wts, lat.shape) / n, 0, None)
        frame(run + dt.timedelta(hours=h), n, rate(p, prev_p), rate(s, prev_s), sample(np.nan_to_num(s), wts, lat.shape)); prev_p, prev_s, prev_h = p, s, h
    if len(frames) < 12: shutil.rmtree(tmp, ignore_errors=True); raise RuntimeError(f"only {len(frames)} hourly frames")
    last, more, ends = run + dt.timedelta(hours=prev_h), None, None
    if after:
        more, acc2 = after[0](run, last, lat, lon); times = sorted(acc2)
        for a, b in zip(times, times[1:]):
            n = int((b - a).total_seconds() // 3600); dp, ds = (np.clip(acc2[b][k] - acc2[a][k], 0, None) for k in (0, 1))
            frame(b, n, dp / n, ds / n, total + ds)
        ends = times[-1] if times else None
    def wind(t, uv):
        uv = [np.clip(np.round(np.nan_to_num(a) * 2 + 128), 0, 255).astype(np.uint8) for a in uv]; f = f"w-{int((t - run).total_seconds() // 3600):03d}.png"
        write_rgb(tmp / f, np.dstack([*uv, np.zeros_like(uv[0])])); winds.append({"time": t.isoformat(), "png": f})
    for h in range(0, max_h + 1, 3):
        u, v = _field(raw / f"{h:03d}_700_u.grib2"), _field(raw / f"{h:03d}_700_v.grib2")
        if u is None or v is None: continue
        wind(run + dt.timedelta(hours=h), [sample(a, wwts, wlat.shape) for a in (u, v)])
    if ends:
        for t, uv in sorted(after[1](last, ends, wlat, wlon).items()): wind(t, uv)
    meta = {"model": "ICON-D2", "res_km": 2.2, "run": run.isoformat(), "bbox": BBOX, "px": [lat.shape[1], lat.shape[0]], "scale": SCALE,
            "attribution": "Source: Deutscher Wetterdienst (DWD), ICON-D2, CC BY 4.0", "frames": frames, "wind": winds, "then": more}
    (tmp / "alps.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True); os.replace(tmp, out)
    return f"{round((dt.datetime.fromisoformat(frames[-1]['time']) - run).total_seconds() / 3600)} h, then {more['name'] if more else 'nothing'}, {len(frames)} frames, {len(winds)} wind, {round(size / 1024)} KB, max {top[0]:.1f} mm/h, {top[1]:.0f} cm snow"
