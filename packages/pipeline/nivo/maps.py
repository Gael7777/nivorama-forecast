"""Precipitation and snowfall maps per destination from ICON-D2 (2.2 km, DWD, CC BY 4.0).

Same square as the site's terrain poster and 3D map (terrain/out/<dest>/terrain.json utm_bbox, north up), so the site
can lay the PNGs straight over the poster. One PNG per 3-hour interval and field, plus maps.json (times, legend, bounds).
  precip: total precipitation in the 3 h ending at that time (mm)            TOT_PREC (accumulated since run start)
  snow:   snowfall in the 3 h, as fresh snow (cm, 1 mm water = 1 cm snow)   SNOW_GSP + SNOW_CON (accumulated)
Values are model output on the native grid (nearest cell, no smoothing). Not a radar: no observations in these maps.
Pure numpy + zlib (no Pillow / pyproj in the pipeline)."""
import json, math, struct, zlib, datetime as dt, shutil
import numpy as np, eccodes as ec
from .common import ROOT, RAW

PX = 160                                   # output pixels per side (40 km square → 250 m per pixel; the browser smooths it)
FIELDS = {
    # name: (unit, legend thresholds, RGBA colours per class: below the first threshold = transparent)
    "precip": ("mm", [0.2, 0.5, 1, 2, 5, 10, 20], [(160, 210, 255, 120), (110, 175, 245, 150), (60, 135, 230, 175), (30, 95, 205, 195),
                                                  (20, 60, 170, 210), (120, 40, 170, 220), (200, 30, 120, 230)]),
    "snow": ("cm", [0.5, 1, 2, 5, 10, 20], [(235, 245, 255, 150), (200, 225, 255, 175), (150, 195, 250, 195), (95, 150, 240, 210),
                                            (120, 90, 220, 220), (200, 60, 200, 230)]),
}


def utm_inverse(E, N, zone):
    """UTM (WGS84, northern hemisphere) → lat/lon degrees, numpy arrays (Snyder 1987, < 1 m over a 40 km square)."""
    a, f, k0 = 6378137.0, 1 / 298.257223563, 0.9996
    e2 = f * (2 - f); ep2 = e2 / (1 - e2); e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    x = np.asarray(E, float) - 500000.0; M = np.asarray(N, float) / k0
    mu = M / (a * (1 - e2 / 4 - 3 * e2 ** 2 / 64 - 5 * e2 ** 3 / 256))
    p = mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * np.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32) * np.sin(4 * mu) \
        + (151 * e1 ** 3 / 96) * np.sin(6 * mu) + (1097 * e1 ** 4 / 512) * np.sin(8 * mu)
    C = ep2 * np.cos(p) ** 2; T = np.tan(p) ** 2; Nn = a / np.sqrt(1 - e2 * np.sin(p) ** 2)
    R = a * (1 - e2) / (1 - e2 * np.sin(p) ** 2) ** 1.5; D = x / (Nn * k0)
    lat = p - (Nn * np.tan(p) / R) * (D ** 2 / 2 - (5 + 3 * T + 10 * C - 4 * C ** 2 - 9 * ep2) * D ** 4 / 24
                                       + (61 + 90 * T + 298 * C + 45 * T ** 2 - 252 * ep2 - 3 * C ** 2) * D ** 6 / 720)
    lon = (D - (1 + 2 * T + C) * D ** 3 / 6 + (5 - 2 * C + 28 * T - 3 * C ** 2 + 8 * ep2 + 24 * T ** 2) * D ** 5 / 120) / np.cos(p)
    return np.degrees(lat), math.degrees(math.radians((zone - 1) * 6 - 180 + 3)) + np.degrees(lon)


def pixel_latlon(tj, n=PX):
    """Centre of every output pixel (row 0 = north), from the terrain square."""
    crs = tj["crs"]
    if not crs.startswith("EPSG:326"): raise ValueError(f"maps: unsupported terrain CRS {crs}")
    x0, y0, x1, y1 = tj["utm_bbox"]; step = (x1 - x0) / n
    E, N = np.meshgrid(x0 + step * (np.arange(n) + .5), y1 - step * (np.arange(n) + .5))
    return utm_inverse(E, N, int(crs[-2:]))


def nearest_cells(clat, clon, lat, lon):
    """Index of the nearest grid cell for every pixel (cells first cut to the square + margin, then chunked argmin)."""
    clat = np.asarray(clat); clon = np.asarray(clon)
    m = (clat > lat.min() - .1) & (clat < lat.max() + .1) & (clon > lon.min() - .15) & (clon < lon.max() + .15)
    ids = np.nonzero(m)[0]
    if not len(ids): raise ValueError("maps: no ICON-D2 cell in the destination square")
    cy, cx = np.radians(clat[ids]), np.radians(clon[ids]); out = np.empty(lat.size, int)
    py, px = np.radians(lat.ravel()), np.radians(lon.ravel())
    for i in range(0, lat.size, 2000):
        y, x = py[i:i + 2000, None], px[i:i + 2000, None]
        d = np.sin((cy - y) / 2) ** 2 + np.cos(y) * np.cos(cy) * np.sin((cx - x) / 2) ** 2
        out[i:i + 2000] = ids[np.argmin(d, axis=1)]
    return out.reshape(lat.shape)


def _png(path, px, colour_type):
    """Minimal 8-bit PNG writer (no interlace)."""
    h, w, _ = px.shape
    a = px.astype(np.uint8).reshape(h, -1); bpp = px.shape[2]
    up = np.vstack([a[:1], a[1:] - a[:-1]]); sub = np.hstack([a[:, :bpp], a[:, bpp:] - a[:, :-bpp]])      # PNG filters 2 and 1 (bytes wrap)
    raw = min((zlib.compress(np.hstack([np.full((h, 1), t, np.uint8), f]).tobytes(), 9) for t, f in ((0, a), (1, sub), (2, up))), key=len)
    chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, colour_type, 0, 0, 0))
                     + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def write_png(path, rgba): _png(path, rgba, 6)
def write_rgb(path, rgb): _png(path, rgb, 2)


def colourise(v, thresholds, colours):
    img = np.zeros(v.shape + (4,), np.uint8)
    for t, c in zip(thresholds, colours): img[v >= t] = c
    return img


def _field(path):
    """Full values array of a one-message GRIB file (missing → nan), or None."""
    if not path.exists(): return None
    with open(path, "rb") as fh:
        g = ec.codes_grib_new_from_file(fh)
        try:
            v = ec.codes_get_values(g); miss = ec.codes_get(g, "missingValue")
            return np.where((v == miss) | (v >= 9.9e20), np.nan, v)
        finally: ec.codes_release(g)


def render(dest, run, steps, coords, out_dir):
    """Writes out_dir/maps/{precip,snow}-<k>.png + maps.json. coords = (CLAT, CLON) of the ICON-D2 grid. Returns a short summary."""
    tjf = ROOT / "terrain" / "out" / dest / "terrain.json"
    if not tjf.exists(): return "no terrain"
    tj = json.loads(tjf.read_text(encoding="utf-8")); lat, lon = pixel_latlon(tj); idx = nearest_cells(*coords, lat, lon)
    rd = run.strftime("%Y%m%d%H"); raw = RAW / "icon-d2" / rd
    acc = lambda var, s: _field(raw / f"{s:03d}_2d_{var}.grib2")
    d = out_dir / "maps"; shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
    ss = [s for s in steps if s <= 48 and s % 3 == 0]
    meta = {"destination": dest, "model": "icon-d2", "run": run.isoformat(), "attribution": "Source: Deutscher Wetterdienst (DWD), ICON-D2, CC BY 4.0",
            "bbox_utm": tj["utm_bbox"], "crs": tj["crs"], "px": PX, "interval_h": 3, "frames": [],
            "legend": {k: {"unit": u, "thresholds": t, "colours": ["#%02x%02x%02x%02x" % c for c in cs]} for k, (u, t, cs) in FIELDS.items()}}
    prev = {}; zero = np.zeros(len(coords[0]))
    for k, s in enumerate(ss):
        cur = {"precip": acc("tot_prec", s)}
        sg, sc = acc("snow_gsp", s), acc("snow_con", s)
        cur["snow"] = None if sg is None else sg + (np.nan_to_num(sc) if sc is not None else 0)
        if s == 0: cur = {f: zero if v is None else v for f, v in cur.items()}      # accumulations start at 0 (step-0 files may be absent)
        if k:
            fr = {"time": (run + dt.timedelta(hours=s)).isoformat()}
            for f, (unit, th, cs) in FIELDS.items():
                a, b = cur.get(f), prev.get(f)
                if a is None or b is None: continue
                v = np.clip(np.nan_to_num(a[idx] - b[idx]), 0, None)        # kg/m² in the interval = mm water; snow: ×1 → cm (10:1)
                write_png(d / f"{f}-{k:02d}.png", colourise(v, th, cs))
                fr[f] = {"png": f"{f}-{k:02d}.png", "max": round(float(v.max()), 1)}
            meta["frames"].append(fr)
        prev = cur
    (d / "maps.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    return f"{len(meta['frames'])} frames"
