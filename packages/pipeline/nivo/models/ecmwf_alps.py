"""ECMWF IFS fields over the Alps map, cropped while downloading (mirror.py): 0.1 degree forecast and 51-member ensemble (open since 20 Oct 2026, CC BY 4.0)."""
import datetime as dt
import numpy as np, eccodes as ec
from .. import mirror
from ..common import latest_run
META = {"id": "ecmwf-ens", "name": "ECMWF ENS", "res_km": 9, "members": 51, "attribution": "Copyright © ECMWF, IFS ensemble, CC BY 4.0 and ECMWF Terms of Use, modified"}


def cropper(bbox, pad=.5):
    """bytes of one global field -> (lats north to south, lons, values) around bbox."""
    x0, y0, x1, y1 = bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad
    def crop(b):
        g = ec.codes_new_from_message(b)
        try:
            ni, nj, d = ec.codes_get(g, "Ni"), ec.codes_get(g, "Nj"), ec.codes_get(g, "iDirectionIncrementInDegrees")
            la0, lo0 = ec.codes_get(g, "latitudeOfFirstGridPointInDegrees"), ec.codes_get(g, "longitudeOfFirstGridPointInDegrees")
            j = np.arange(int(np.ceil((la0 - y1) / d)), int((la0 - y0) / d) + 1); lon = np.arange(np.ceil(x0 / d), np.floor(x1 / d) + 1) * d
            i = np.round((lon - lo0) % 360 / d).astype(int) % ni
            return la0 - j * d, lon, ec.codes_get_values(g).reshape(nj, ni)[np.ix_(j, i)].astype(np.float32)
        finally: ec.codes_release(g)
    return crop

def bilinear(field, lat, lon):
    """(lats, lons, values[..., y, x]) at every pixel."""
    la, lo, v = field; d = lo[1] - lo[0]
    y, x = (la[0] - lat) / d, (lon - lo[0]) / d
    j, i = np.clip(y.astype(int), 0, len(la) - 2), np.clip(x.astype(int), 0, len(lo) - 2); fy, fx = y - j, x - i
    return v[..., j, i] * (1 - fy) * (1 - fx) + v[..., j, i + 1] * (1 - fy) * fx + v[..., j + 1, i] * fy * (1 - fx) + v[..., j + 1, i + 1] * fy * fx

def latest(stream, last, now=None):
    """Newest 00 / 12 UTC run whose last step is online. The 0.1 degree ensemble reaches the mirror 10-13 h after the run."""
    r = latest_run(12, 8, now); resol, kind, suffix = {"oper": ("0p1", "fc", "-sfc"), "enfo": ("0p1", "ef", "-sfc"), "wind": ("0p25", "fc", "")}[stream]
    for k in range(3):
        run = r - dt.timedelta(hours=12 * k)
        try: mirror._get(mirror.url(run, "ifs", resol, "enfo" if stream == "enfo" else "oper", last, kind, suffix) + ".index", tries=2); return run
        except Exception: continue
    raise RuntimeError(f"ECMWF {stream}: no complete run on the mirror")

def accumulated(run, steps, bbox):
    """{step: (precipitation, snow)} since the run started, mm of water, from the 0.1 degree forecast."""
    got = mirror.fields(run, "ifs", steps, lambda e: e["param"] in ("tp", "sf"), "0p1", suffix="-sfc", use=cropper(bbox)); out = {}
    for e, (la, lo, v) in got: out.setdefault(int(e["step"]), {})[e["param"]] = (la, lo, v * 1000)
    return {s: (f["tp"], f["sf"]) for s, f in out.items() if len(f) == 2}

def wind700(run, steps, bbox):
    got = mirror.fields(run, "ifs", steps, lambda e: e.get("levelist") == "700" and e["param"] in ("u", "v"), use=cropper(bbox)); out = {}
    for e, f in got: out.setdefault(int(e["step"]), {})[e["param"]] = f
    return {s: (f["u"], f["v"]) for s, f in out.items() if len(f) == 2}

def snow_members(run, steps, bbox):
    """{step: (lats, lons, (51, y, x))} snow since the run started, mm of water: the forecast as control plus 50 members, always in the same order."""
    want, use = lambda e: e["param"] == "sf", cropper(bbox)
    got = mirror.fields(run, "ifs", steps, want, "0p1", stream="enfo", kind="ef", suffix="-sfc", use=use) + mirror.fields(run, "ifs", steps, want, "0p1", suffix="-sfc", use=use)
    by = {}
    for e, f in got: by.setdefault(int(e["step"]), {})[int(e.get("number") or 0)] = f
    out = {}
    for s, m in by.items():
        if len(m) < 51: raise RuntimeError(f"ECMWF ensemble: {len(m)} of 51 members at {s} h")
        la, lo, _ = m[0]; out[s] = (la, lo, np.array([m[k][2] for k in sorted(m)]) * 1000)
    return out
