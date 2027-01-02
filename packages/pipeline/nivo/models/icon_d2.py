"""DWD ICON-D2 (2.2 km, CC BY 4.0). One GRIB2 file per variable, level and step (DWD open data v1 tree)."""
import datetime as dt
from ..common import RAW, get, parallel
META = {"id": "icon-d2", "name": "ICON-D2", "provider": "DWD", "res_km": 2.2, "licence": "CC BY 4.0",
        "attribution": "Source: Deutscher Wetterdienst (DWD), ICON-D2, CC BY 4.0", "max_step": 48, "run_every": 3, "delay_h": 2}
SL = ["t_2m", "tot_prec", "hzerocl", "snowlmt", "clct", "clcl", "pmsl", "h_snow", "relhum_2m", "snow_gsp", "snow_con"]   # snow_*: maps.py
PL = [(v, l) for v in ("t", "fi") for l in (1000, 950, 850, 700, 600, 500)] + [("u", 700), ("v", 700)]
# Open-data layout since late 2026 (the old /weather/nwp/icon-d2/grib/ tree answers 404, so every run since then had no ICON-D2):
#   single level: /weather/nwp/v1/m/icon-d2/p/<VAR>/r/<YYYY-MM-DDTHH:MM>/s/PT<hhh>H00M.grib2
#   pressure:     /weather/nwp/v1/m/icon-d2/p/<VAR>/lvt1/100/lv1/<level Pa>/r/<run>/s/PT<hhh>H00M.grib2   (lvt1 100 = isobaric)
# Files are plain GRIB2 (no bz2) on the native icosahedral grid: cell centres come from CLAT / CLON (registered for extract()).
BASE = "https://opendata.dwd.de/weather/nwp/v1/m/icon-d2/p/{var}/{lev}r/{run}/s/PT{step:03d}H00M.grib2"

def fetch(run: dt.datetime, steps, pts=None):
    r = run.strftime("%Y-%m-%dT%H%%3A%M"); rd = run.strftime("%Y%m%d%H"); jobs = []
    for s in steps:
        if s > META["max_step"]: continue
        jobs += [(v, "", "2d", s) for v in SL] + [(v, f"lvt1/100/lv1/{l * 100}/", str(l), s) for v, l in PL]
    def one(j):
        v, lev, tag, s = j
        url = BASE.format(var=v.upper(), lev=lev, run=r, step=s)
        return get(url, RAW / "icon-d2" / rd / f"{s:03d}_{tag}_{v}.grib2")
    files = [p for p in parallel(one, jobs, 8) if p]
    if files: _register_coords(run, r, rd)
    return files

def _register_coords(run, r, rd):
    import eccodes as ec
    from ..extract import register_grid
    vals = {}
    for v in ("CLAT", "CLON"):
        f = get(BASE.format(var=v, lev="", run=r, step=0), RAW / "icon-d2" / rd / f"coords_{v.lower()}.grib2")
        if not f: raise RuntimeError(f"ICON-D2 {v} (grid coordinates) not found for run {rd}")
        with open(f, "rb") as fh:
            g = ec.codes_grib_new_from_file(fh)
            try: vals[v] = ec.codes_get_values(g)
            finally: ec.codes_release(g)
    register_grid(vals["CLAT"], vals["CLON"])
    global COORDS; COORDS = (vals["CLAT"], vals["CLON"])      # also used by maps.py

COORDS = None

# 3D map (scene.py): cloud cover on model levels (65 = lowest, about 10 m above the model ground) and the heights of the layer boundaries (HHL, run start only).
# Every level up to ~6 km so a 200 m thick fog layer keeps its top, then a few for cirrus.   .../p/CLC/lvt1/150/lv1/<level>/r/<run>/s/...
CLOUD_LEVELS = [65, 63, 61, 59, 57, 55, 54, 53, 52, 51, 50, 49, 48, 47, 46, 45, 44, 43, 42, 41, 40, 39, 38, 37, 36, 35, 34, 32, 30, 27, 24, 21]
CLOUD_HALF = sorted({h for k in CLOUD_LEVELS for h in (k, k + 1)})
def fetch_scene(run: dt.datetime, steps):
    """What only the 3D map needs, on top of fetch(): about 560 small files. Returns how many arrived."""
    r = run.strftime("%Y-%m-%dT%H%%3A%M"); d = RAW / "icon-d2" / run.strftime("%Y%m%d%H")
    jobs = [("hsurf", "", "2d", 0)] + [("hhl", f"lvt1/150/lv1/{k}/", f"ml{k}", 0) for k in CLOUD_HALF] + [("clc", f"lvt1/150/lv1/{k}/", f"ml{k}", s) for s in steps if s <= META["max_step"] for k in CLOUD_LEVELS]
    return sum(1 for p in parallel(lambda j: get(BASE.format(var=j[0].upper(), lev=j[1], run=r, step=j[3]), d / f"{j[3]:03d}_{j[2]}_{j[0]}.grib2"), jobs, 12) if p)

HOURLY = ["tot_prec", "snow_gsp", "snow_con"]            # accumulated since run start; alps.py turns them into hourly rates
def fetch_hourly(run: dt.datetime, max_h=48):
    """The hours between the 3-hourly steps for the Alps map (tot_prec + snow). Same cache and names as fetch(), so the 3-hourly files are reused."""
    r = run.strftime("%Y-%m-%dT%H%%3A%M"); rd = run.strftime("%Y%m%d%H")
    jobs = [(v, s) for s in range(1, max_h + 1) for v in HOURLY]
    return [p for p in parallel(lambda j: get(BASE.format(var=j[0].upper(), lev="", run=r, step=j[1]), RAW / "icon-d2" / rd / f"{j[1]:03d}_2d_{j[0]}.grib2"), jobs, 8) if p]
