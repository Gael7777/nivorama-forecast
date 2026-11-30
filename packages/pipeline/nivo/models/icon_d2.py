"""DWD ICON-D2 (2.2 km, CC BY 4.0). Regular lat-lon single/pressure-level files, one per variable per step, bz2."""
import datetime as dt
from ..common import RAW, get, parallel
META = {"id": "icon-d2", "name": "ICON-D2", "provider": "DWD", "res_km": 2.2, "licence": "CC BY 4.0",
        "attribution": "Source: Deutscher Wetterdienst (DWD), ICON-D2, CC BY 4.0", "max_step": 48, "run_every": 3, "delay_h": 2}
SL = ["t_2m", "tot_prec", "hzerocl", "snowlmt", "clct", "clcl", "pmsl", "h_snow", "relhum_2m"]
PL = [(v, l) for v in ("t", "fi") for l in (1000, 950, 850, 700, 600, 500)] + [("u", 700), ("v", 700)]
BASE = "https://opendata.dwd.de/weather/nwp/icon-d2/grib/{hh:02d}/{var}/icon-d2_germany_regular-lat-lon_{kind}_{run}_{step:03d}_{lev}_{var}.grib2.bz2"

def fetch(run: dt.datetime, steps, pts=None):
    r = run.strftime("%Y%m%d%H"); jobs = []
    for s in steps:
        if s > META["max_step"]: continue
        jobs += [(v, "single-level", "2d", s) for v in SL] + [(v, "pressure-level", str(l), s) for v, l in PL]
    def one(j):
        v, kind, lev, s = j
        url = BASE.format(hh=run.hour, var=v, kind=kind, run=r, step=s, lev=lev)
        return get(url, RAW / "icon-d2" / r / f"{s:03d}_{lev}_{v}.grib2", decompress_bz2=True)
    return [p for p in parallel(one, jobs, 8) if p]
