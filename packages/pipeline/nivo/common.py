"""Shared helpers: repo paths, destination pack loading, HTTP with retries, run-time selection."""
import os, pathlib, time, urllib.request, datetime as dt, yaml, bz2, concurrent.futures as cf
ROOT = pathlib.Path(__file__).resolve().parents[3]
RAW = pathlib.Path(os.environ.get("NIVO_RAW", ROOT / "data" / "raw"))   # short-lived GRIB cache (gitignored); NIVO_RAW keeps it outside the repo
OUT = ROOT / "data"                  # data/<dest>/latest/*.json and data/<dest>/archive/<run>/
UA = {"User-Agent": "nivorama-pipeline/0.1 (+https://nivorama.com; contact@nivorama.com)"}

def pack(dest):
    d = ROOT / "destinations" / dest
    p = yaml.safe_load((d / "destination.yaml").read_text(encoding="utf-8"))
    p["phenomena"] = yaml.safe_load((d / "phenomena.yaml").read_text(encoding="utf-8")) or []
    ov = d / "overrides.json"                      # admin edits (summaries, indicator thresholds) win over the YAML
    if ov.exists():
        import json
        o = json.loads(ov.read_text(encoding="utf-8")).get("phenomena", {})
        for ph in p["phenomena"]:
            x = o.get(ph["id"]) or {}
            if x.get("summary"): ph["summary"] = {**(ph.get("summary") or {}), **x["summary"]}
            if x.get("levels") and ph.get("indicator"): ph["indicator"]["levels"] = x["levels"]
    return p

def points(p):
    """Forecast points with lat/lon/elev resolved from places (official elev for summits)."""
    places = {x["id"]: x for x in p["places"]}
    out = []
    for fp in p["forecast_points"]:
        src = places.get(fp.get("place"), {})
        out.append({"id": fp["id"], "band": fp["band"], "lat": fp.get("lat", src.get("lat")), "lon": fp.get("lon", src.get("lon")),
                    "elev": fp.get("elev", src.get("elev_official", src.get("elev")))})
    return out

def get(url, path, decompress_bz2=False, tries=4):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 0: return path
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=90) as r: data = r.read()
            part = path.with_name(path.name + ".part"); part.write_bytes(bz2.decompress(data) if decompress_bz2 else data); part.replace(path); return path   # atomic
        except Exception as e:
            if getattr(e, "code", None) == 404: return None
            time.sleep(2 * (i + 1))
    return None

def parallel(fn, items, workers=6):
    with cf.ThreadPoolExecutor(workers) as ex: return list(ex.map(fn, items))

def latest_run(step_hours, delay_h, now=None):
    """Most recent synoptic run that should be published (run every `step_hours`, available ~`delay_h` later)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    t = now - dt.timedelta(hours=delay_h)
    return t.replace(hour=t.hour - t.hour % step_hours, minute=0, second=0, microsecond=0)
