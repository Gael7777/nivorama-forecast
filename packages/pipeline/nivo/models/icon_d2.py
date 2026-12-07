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
