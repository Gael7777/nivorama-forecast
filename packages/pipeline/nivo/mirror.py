"""ECMWF open data through its official Google Cloud mirror (same files, CC BY 4.0), many small range requests at once.
data.ecmwf.int is slow around 18-21 UTC, when everybody downloads the new run: three evening cycles in a row (29-31 Dec 2026) ran into the
50 min limit there and published nothing. A file's .index lists every field with its byte range, so only the wanted fields travel."""
import json, threading, time, urllib.request
from .common import UA, parallel

BASE = "https://storage.googleapis.com/ecmwf-open-data"
WORKERS = 12


def _get(url, rng=None, tries=4, timeout=40):
    for i in range(tries):
        try:
            h = dict(UA, **({"Range": f"bytes={rng[0]}-{rng[0] + rng[1] - 1}"} if rng else {}))
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r: b = r.read()
            if rng and len(b) != rng[1]: raise IOError(f"{len(b)} bytes instead of {rng[1]}")
            return b
        except Exception as e:
            if getattr(e, "code", None) == 404 or i == tries - 1: raise
            time.sleep(2 ** i)


def url(run, model, resol, stream, step, kind, suffix=""):
    return f"{BASE}/{run:%Y%m%d}/{run:%H}z/{model}/{resol}/{stream}/{run:%Y%m%d%H}0000-{step}h-{stream}-{kind}{suffix}"


def fields(run, model, steps, want, resol="0p25", stream=None, kind="fc", suffix="", use=None, budget_s=600):
    """Every GRIB message whose index entry passes `want(entry)`, for all `steps`: [(entry, use(bytes))] in index order.
    `use` runs in the download threads (decode and crop there: a global field is 50 MB once unpacked). Raises when a field is missing or time is up."""
    stream = stream or ("oper" if run.hour in (0, 12) or model != "ifs" else "scda"); end = time.time() + budget_s; stop = threading.Event()
    def index(s):
        u = url(run, model, resol, stream, s, kind, suffix)
        return [(u + ".grib2", e) for e in map(json.loads, _get(u + ".index").decode().splitlines()) if want(e)]
    jobs = [j for js in parallel(index, steps, WORKERS) for j in js]
    def one(j):
        if stop.is_set(): return None
        if time.time() > end: stop.set(); raise TimeoutError(f"ECMWF mirror: more than {budget_s} s")
        try: b = _get(j[0], (j[1]["_offset"], j[1]["_length"]))
        except Exception: stop.set(); raise
        return j[1], (use(b) if use else b)
    return parallel(one, jobs, WORKERS)


def retrieve(run, model, steps, levtype, param, target, levelist=None):
    """Like ecmwf.opendata's Client.retrieve for one 0.25 degree forecast: writes all fields into one GRIB file. Every step after 0 must hold the same fields."""
    lev = {str(x) for x in levelist or []}
    got = fields(run, model, steps, lambda e: e["levtype"] == levtype and e["param"] in param and (not lev or e.get("levelist") in lev))
    have = {}
    for e, _ in got: have[e["step"]] = have.get(e["step"], 0) + 1
    if not got or len(have) < len(set(steps)) or len({n for st, n in have.items() if int(st)}) > 1: raise RuntimeError(f"ECMWF mirror: incomplete run ({len(have)}/{len(steps)} steps)")
    with open(target, "wb") as f:
        for _, b in got: f.write(b)


def limited(fn, seconds):
    """Runs fn() for at most `seconds`: one slow server must cost one model, not the whole cycle. The abandoned thread ends with the process."""
    out = {}
    def go():
        try: out["v"] = fn()
        except Exception as e: out["e"] = e
    t = threading.Thread(target=go, daemon=True); t.start(); t.join(seconds)
    if t.is_alive(): raise TimeoutError(f"more than {seconds} s")
    if "e" in out: raise out["e"]
    return out["v"]
