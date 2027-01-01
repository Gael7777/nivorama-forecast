"""MeteoSwiss ICON-CH2-EPS (2.1 km, 120 h, control + 20 members, every 6 h; CC BY 4.0, "Source: MeteoSwiss") for the Alps map.
One small GRIB file per variable, hour and control / members, found through the STAC search. Files stay online for 24 h. Snow = SNOW_GSP (no convective snow)."""
import datetime as dt, json, urllib.request
import numpy as np, eccodes as ec
from ..common import RAW, UA, get, latest_run, parallel
API, COLL = "https://data.geo.admin.ch/api/stac/v1/", "ch.meteoschweiz.ogd-forecasting-icon-ch2"
META = {"id": "icon-ch2", "name": "ICON-CH2-EPS", "res_km": 2.1, "max_step": 120, "members": 21, "attribution": "Source: MeteoSwiss, ICON-CH2-EPS, CC BY 4.0"}


def _json(path, body=None):
    r = urllib.request.Request(API + path, data=json.dumps(body).encode() if body else None, headers={**UA, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=40) as f: return json.load(f)

def _href(run, var, step, members):
    fs = _json("search", {"collections": [COLL], "forecast:reference_datetime": run.strftime("%Y-%m-%dT%H:%M:%SZ"), "forecast:variable": var,
                          "forecast:perturbed": members, "forecast:horizon": f"P{step // 24}DT{step % 24:02d}H00M00S"})["features"]
    return next(iter(fs[0]["assets"].values()))["href"] if fs else None

def file(run, var, step, members=False):
    p = RAW / "icon-ch2" / run.strftime("%Y%m%d%H") / f"{step:03d}_{var.lower()}{'_eps' if members else ''}.grib2"
    if p.exists(): return p
    for _ in range(3):
        try: u = _href(run, var, step, members)
        except Exception: continue
        return get(u, p) if u else None
    return None

def messages(path):
    """All fields of a file, (n, cells)."""
    out = []
    with open(path, "rb") as fh:
        while (g := ec.codes_grib_new_from_file(fh)) is not None:
            try: out.append((ec.codes_get(g, "shortName"), ec.codes_get_values(g)))
            finally: ec.codes_release(g)
    return out

def latest(now=None):
    """Newest run whose last hour is online (a run appears about 3.5 h after its start, hour by hour)."""
    r = latest_run(6, 3, now)
    for k in range(3):
        run = r - dt.timedelta(hours=6 * k)
        if file(run, "SNOW_GSP", META["max_step"]): return run
    raise RuntimeError("ICON-CH2: no complete run online")

def coords():
    a = next(x for x in _json(f"collections/{COLL}/assets")["assets"] if "horizontal" in x["id"])
    v = dict(messages(get(a["href"], RAW / "obs" / "icon-ch2-grid.grib2")))
    return v["tlat"], v["tlon"]

def accumulated(run, steps, members=False, variables=("TOT_PREC", "SNOW_GSP")):
    """{step: [field or (20, cells) array per variable]} since the run started, in mm of water; a step with a missing file is left out."""
    jobs = [(s, v) for s in steps for v in variables if s]
    got = dict(zip(jobs, parallel(lambda j: file(run, j[1], j[0], members), jobs, 8))); out = {}
    for s in steps:
        if s and all(got[s, v] for v in variables):
            out[s] = [np.array([x for _, x in messages(got[s, v])]) for v in variables]
            if not members: out[s] = [x[0] for x in out[s]]
    return out
