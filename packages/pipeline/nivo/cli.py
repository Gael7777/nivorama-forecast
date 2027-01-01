"""nivo CLI:  python -m nivo run <destination> [--models icon-d2,ecmwf-ifs,gfs] [--hours 72]
Fetch (cached) -> extract -> normalise -> divergence -> rules -> daily + verdict -> data/<dest>/latest/*.json + archive."""
import argparse, json, datetime as dt, time, shutil, importlib, pathlib
from .common import pack, points, latest_run, OUT, ROOT, RAW
from .extract import extract
from .normalise import normalise
from .analyse import divergence, rules, daily, verdict, indicators, outlook
from . import narrative, providers
from .derive import DERIVE_VERSION
from . import avalanche, observations
from .verify import verify, observed_profile, observed_daily
from . import corrections
EXTRACT_VERSION = 3                 # bump when levels/variables change so backfills are redone
MODELS = {"icon-d2": "icon_d2", "ecmwf-ifs": "ecmwf_ifs", "ecmwf-aifs": "ecmwf_aifs", "gfs": "gfs"}   # module names; availability per destination: providers.select()
VARS = ["t2m", "t_at_elev", "freezing_level", "isotherm_m10", "snow_line", "precip", "snowfall", "total_cloud", "low_cloud",
        "wind_speed_850", "wind_dir_850", "wind_speed_700", "wind_dir_700", "wind_speed_600", "wind_dir_600", "wind_speed_500", "wind_dir_500", "mslp", "snow_depth"]

def _dest_points(dest):
    p = pack(dest)
    tj = ROOT / "terrain" / "out" / dest / "terrain.json"
    dem = {x["id"]: x["elev"] for x in json.loads(tj.read_text(encoding="utf-8"))["places"]} if tj.exists() else {}
    pts = points(p)
    for pt in pts:
        fp = next(f for f in p["forecast_points"] if f["id"] == pt["id"])
        if pt["elev"] is None and fp.get("place") in dem: pt["elev"] = dem[fp["place"]]
    for o in p.get("observation_stations", []):
        if o.get("lat") is not None: pts.append({"id": o["id"], "band": "station", "lat": o["lat"], "lon": o["lon"], "elev": o["elev"]})
    return p, pts


def _finalize_dest(dest, p, pts, series, meta, hours, steps, t0, do_prune_raw=True):
    ok = [m["id"] for m in meta if m["status"] == "ok"]
    if not ok: raise RuntimeError(f"no model succeeded for {dest}")
    ref = min(dt.datetime.fromisoformat(m["run"]) for m in meta if m["status"] == "ok")   # common time axis = oldest run
    aligned = {}
    for m in meta:
        if m["status"] != "ok": continue
        off = int((dt.datetime.fromisoformat(m["run"]) - ref).total_seconds() // 3600)
        aligned[m["id"]] = {pid: {s + off: v for s, v in ser.items()} for pid, ser in series[m["id"]].items()}
    corr = corrections.apply(dest, p, aligned, {m['id']: m['res_km'] for m in meta})
    vote = [m for m in ok if m not in providers.COMPARE_ONLY] or ok   # compare-only (AI) model: shown, not in the median
    div = divergence(aligned, ok, [x["id"] for x in pts], steps, VARS + ["t_best"], vote=vote)
    rr = rules(p["phenomena"], aligned, vote, steps)
    bands = {x["id"]: x["band"] for x in pts if x["id"] in ("valley", "mid", "summit")}
    days = daily(div, rr, ref, steps, p["timezone"], bands, {x["id"]: x["elev"] for x in pts})
    from . import trust, layers
    sf = OUT / dest / "verification" / "scores.json"
    trust.score(days, vote, json.loads(sf.read_text(encoding="utf-8")) if sf.exists() else None)
    try: ext = outlook(aligned, vote, ok, ref, p["timezone"], bands)
    except Exception as e: ext = {"error": str(e)[:200]}
    names = {ph["id"]: ph["name"]["en"] for ph in p["phenomena"]}
    v = verdict(days, names, len(vote))
    ind = indicators(p["phenomena"], div, rr, ref, steps, p["timezone"])
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    times = [(ref + dt.timedelta(hours=s)).isoformat() for s in steps]
    forecast = {"destination": dest, "generated_at": now, "derive_version": DERIVE_VERSION, "reference_run": ref.isoformat(), "steps_h": steps, "times": times,
                "points": pts, "models": meta, "series": {m: {pid: {s: v for s, v in ser.items() if s <= hours} for pid, ser in by.items()} for m, by in aligned.items()}}
    conditions = {"destination": dest, "generated_at": now, "valid_from": times[0], "valid_to": times[-1],
                  "phenomena": [{"id": k, "timeline": {str(s): x for s, x in per.items()}} for k, per in rr.items()], "days": days, "verdict": v,
                  "models": [{**{k: m[k] for k in ("id", "name", "provider", "res_km", "licence", "attribution", "run", "status")}, **{k: m[k] for k in ("role", "kind") if k in m}} for m in meta],
                  "outlook": ext,
                  "avalanche": avalanche.fetch(p["avalanche"]) if p.get("avalanche") else None, "corrections": corr}
    visuals = {"destination": dest, "generated_at": now, "times": times,
               "freezing_level": {"median": [div["valley"]["freezing_level"][s].get("median") for s in steps],
                                  "models": {m: [aligned[m]["valley"].get(s, {}).get("freezing_level") for s in steps] for m in ok}},
               "snow_line": [div["valley"]["snow_line"][s].get("median") for s in steps],
               "low_cloud": [div["valley"]["low_cloud"][s].get("median") for s in steps],
               "ground_snow": ground_snow(aligned, meta, pts, steps),
               "layers": layers.build(aligned, vote, steps)}
    agree = {"times": times, "points": {pid: {var: {str(s): {k: x[k] for k in x if k != "values"} for s, x in div[pid][var].items()} for var in ("freezing_level", "t2m", "precip", "snowfall", "wind_speed_700")} for pid in div}}
    conditions["indicators"] = ind
    conditions["yesterday"] = yesterday(dest, ref, days)
    try:
        obs_info = observations.fetch(dest, p); ver = verify(dest); conditions["observed"] = observed_profile(dest)
        vs = next((f.get("verify_station") for f in p["forecast_points"] if f["id"] == "valley"), None)
        conditions["observed_daily"] = observed_daily(dest, vs, p["timezone"]) if vs else None
    except Exception as e: obs_info, ver = {"error": str(e)[:200]}, {"status": "error"}
    conditions["verification"] = ver
    try:
        chk = yesterday_check(dest, ref, p["timezone"], conditions.get("observed_daily"))
        if chk: conditions["yesterday"] = {**(conditions.get("yesterday") or {}), "check": chk}
    except Exception as e: print("yesterday check skipped:", str(e)[:120])
    conditions["narrative"] = narrative.build(div, days, ind, ref, steps, p["timezone"], names, len(vote), conditions.get("avalanche"))
    scores_f = OUT / dest / "verification" / "scores.json"
    conditions["capabilities"] = providers.capabilities(p, meta, conditions, json.loads(scores_f.read_text(encoding="utf-8")) if scores_f.exists() else None)
    out = OUT / dest / "latest"; out.mkdir(parents=True, exist_ok=True)
    try:
        from .verify import station_sheets
        sheets = station_sheets(dest, p, aligned, ref)
        if sheets: (out / "stations.json").write_text(json.dumps(sheets, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    except Exception as e: print("stations sheet skipped:", str(e)[:120])
    d2 = next((m for m in meta if m["id"] == "icon-d2" and m["status"] == "ok"), None)
    if d2:
        try:
            import sys
            from . import maps
            from .models import icon_d2
            print("maps:", maps.render(dest, dt.datetime.fromisoformat(d2["run"]), steps, icon_d2.COORDS, out), file=sys.stderr)
            conditions["capabilities"]["maps"] = (out / "maps" / "maps.json").exists()
        except Exception as e: print("maps skipped:", str(e)[:120], file=sys.stderr)
        try:                                   # clouds, snow cover and levels cell by cell for the 3D map; without it the map draws the medians of visuals.json
            from . import scene
            from .models import icon_d2
            r0 = dt.datetime.fromisoformat(d2["run"]); icon_d2.fetch_scene(r0, steps)
            print("scene:", dest, scene.render(dest, r0, steps, icon_d2.COORDS, out), flush=True)
            conditions["capabilities"]["scene"] = True
        except Exception as e: print(f"scene {dest} failed: {str(e)[:160]}", file=sys.stderr)
    for name, obj in (("forecast", forecast), ("conditions", conditions), ("visuals", visuals), ("divergence", agree)):
        (out / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    arch = OUT / dest / "archive" / ref.strftime("%Y%m%d%H"); arch.mkdir(parents=True, exist_ok=True)
    for f in out.iterdir():
        if not f.is_file(): continue
        try: shutil.copy2(f, arch / f.name)
        except OSError as e: print("archive copy skipped:", f.name, str(e)[:80])
    in_use = {dt.datetime.fromisoformat(m["run"]).strftime("%Y%m%d%H") for m in meta if m.get("run")}
    pruned = prune(dest)
    if do_prune_raw: pruned["raw_runs_deleted"] = prune_raw(keep_runs=in_use)
    summary_line = {"destination": dest, "models": {m["id"]: m["status"] for m in meta}, "ref": ref.isoformat(), "seconds": round(time.time() - t0),
                    "model_seconds": {m["id"]: m.get("seconds") for m in meta}, "headline": v["headline"],
                    "obs": obs_info, "verification": ver, "pruned": pruned}
    print(json.dumps(summary_line, ensure_ascii=False), flush=True)
    return in_use


def run(dest, models, hours, outlook_h=360):
    t0 = time.time(); p, pts = _dest_points(dest)
    steps = list(range(0, hours + 1, 3)); series, meta = {}, []
    steps_all = steps + [s for s in range(6 * (hours // 6 + 1), outlook_h + 1, 6)]
    models = [m for m in models if m in providers.select(p)["model"]] or models
    for mid in models:
        mod = importlib.import_module(f".models.{MODELS[mid]}", __package__); m = dict(mod.META)
        r = latest_run(m["run_every"], m["delay_h"]); tm = time.time()
        try:
            files = mod.fetch(r, steps_all, pts)
            if not files: raise RuntimeError("no files")
            inst, acc = extract(files, pts)
            series[mid] = normalise(mid, inst, acc, pts, [s for s in steps_all if s <= m["max_step"] and s % m.get("step_h", 3) == 0])
            m.update(run=r.isoformat(), status="ok", files=len(files))
            if mid in providers.COMPARE_ONLY: m["role"] = "compare"
        except Exception as e:
            m.update(run=r.isoformat(), status="missing", error=str(e)[:200])
        m["seconds"] = round(time.time() - tm)
        meta.append(m)
    _finalize_dest(dest, p, pts, series, meta, hours, steps, t0, do_prune_raw=True)


def run_all(dests, models, hours, outlook_h=360):
    """Batched single-pass multi-destination runner: fetches and decodes every GRIB2 file ONCE across all
    destinations instead of repeating ~400 GRIB decodes per destination (~10x faster in CI)."""
    import sys
    t_all = time.time()
    dest_dir = ROOT / "destinations"
    if not dests:
        dests = sorted(d.name for d in dest_dir.iterdir() if d.is_dir() and (ROOT / "terrain" / "out" / d.name / "terrain.json").exists())
    else:
        dests = [d for d in dests if (ROOT / "terrain" / "out" / d / "terrain.json").exists()]
    if not dests:
        print(json.dumps({"status": "empty", "destinations": 0})); return

    steps = list(range(0, hours + 1, 3))
    steps_all = steps + [s for s in range(6 * (hours // 6 + 1), outlook_h + 1, 6)]
    packs, pts_by_dest, allowed_by_dest = {}, {}, {}
    for d in dests:
        p, pts = _dest_points(d)
        packs[d], pts_by_dest[d] = p, pts
        allowed_by_dest[d] = set(providers.select(p)["model"])

    series_by_dest = {d: {} for d in dests}
    meta_by_dest = {d: [] for d in dests}
    all_in_use = set()

    for mid in models:
        elig = [d for d in dests if mid in allowed_by_dest[d]]
        if not elig: continue
        mod = importlib.import_module(f".models.{MODELS[mid]}", __package__); base_meta = dict(mod.META)
        r = latest_run(base_meta["run_every"], base_meta["delay_h"]); tm = time.time()
        all_in_use.add(r.strftime("%Y%m%d%H"))
        # Prefix point IDs with "<dest>::" so extract() decodes every GRIB once for all destinations
        prefixed_pts = [{**pt, "id": f"{d}::{pt['id']}"} for d in elig for pt in pts_by_dest[d]]
        try:
            files = mod.fetch(r, steps_all, prefixed_pts)
            if not files: raise RuntimeError("no files")
            inst_all, acc_all = extract(files, prefixed_pts)
            valid_steps = [s for s in steps_all if s <= base_meta["max_step"] and s % base_meta.get("step_h", 3) == 0]
            # Partition extracted values back per destination
            inst_part = {d: {} for d in elig}
            acc_part = {d: {} for d in elig}
            for pref_id, v in inst_all.items():
                d, pid = pref_id.split("::", 1)
                inst_part[d][pid] = v
            for (pref_id, key), rows in acc_all.items():
                d, pid = pref_id.split("::", 1)
                acc_part[d][(pid, key)] = rows
            secs = round(time.time() - tm)
            for d in elig:
                m = dict(base_meta)
                series_by_dest[d][mid] = normalise(mid, inst_part[d], acc_part[d], pts_by_dest[d], valid_steps)
                m.update(run=r.isoformat(), status="ok", files=len(files), seconds=secs)
                if mid in providers.COMPARE_ONLY: m["role"] = "compare"
                meta_by_dest[d].append(m)
        except Exception as e:
            secs = round(time.time() - tm)
            for d in elig:
                m = dict(base_meta)
                m.update(run=r.isoformat(), status="missing", error=str(e)[:200], seconds=secs)
                meta_by_dest[d].append(m)

    ok_count, fail_count = 0, 0
    for d in dests:
        td = time.time()
        try:
            _finalize_dest(d, packs[d], pts_by_dest[d], series_by_dest[d], meta_by_dest[d], hours, steps, td, do_prune_raw=False)
            ok_count += 1
        except Exception as e:
            fail_count += 1
            print(f"destination {d} failed: {str(e)[:160]}", file=sys.stderr, flush=True)

    from . import scene; scene.clear()

    # Alps-wide animated map (hourly rain/snow, accumulated snow, wind): best effort, the previous run's map stays online when it fails
    alps_info = "skipped"
    if "icon-d2" in models:
        try:
            from . import alps
            from .models import icon_d2
            m0 = next((m for ms in meta_by_dest.values() for m in ms if m["id"] == "icon-d2" and m["status"] == "ok"), None)
            if m0:
                r0 = dt.datetime.fromisoformat(m0["run"]); icon_d2.fetch_hourly(r0); alps_info = alps.render(r0, icon_d2.COORDS, OUT)
        except Exception as e: alps_info = f"failed: {str(e)[:160]}"
    try:
        from . import alps_outlook, mirror
        outlook_info = mirror.limited(lambda: alps_outlook.render(OUT), 600)       # snow chances day by day for two weeks
    except Exception as e: outlook_info = f"failed: {str(e)[:160]}"

    prune_raw(keep_runs=all_in_use)
    hub = build_alps_summary()
    try:                                       # stories for social posts: a failure here never costs the forecast
        from . import highlights; social = highlights.build()
    except Exception as e: social = f"failed: {str(e)[:160]}"
    print(json.dumps({"batch": "run-all", "ok": ok_count, "failed": fail_count, "seconds": round(time.time() - t_all), "summary": hub, "alps_map": alps_info, "alps_outlook": outlook_info, "highlights": social}, ensure_ascii=False), flush=True)

GROUND_SNOW_MAX_RES_KM = 4      # snow depth only from km-scale models: a 13-25 km cell (GFS, IFS) has ONE depth for valley and summit

def ground_snow(aligned, meta, pts, steps):
    from .derive import ground_snow_line
    import statistics as st
    hires = [m["id"] for m in meta if m.get("status") == "ok" and (m.get("res_km") or 99) <= GROUND_SNOW_MAX_RES_KM and m["id"] in aligned]
    el = {x["id"]: x["elev"] for x in pts if x["id"] in ("valley", "mid", "summit")}
    def med(pid, s):
        v = [aligned[m].get(pid, {}).get(s, {}).get("snow_depth") for m in hires]; v = [x for x in v if x is not None]
        return st.median(v) if v else None
    depth = {pid: [med(pid, s) for s in steps] for pid in el}
    line = [ground_snow_line([(el[pid], depth[pid][i]) for pid in el]) for i in range(len(steps))]
    return {"min_depth_cm": 5, "models": hires, "line": [x[0] for x in line], "state": [x[1] for x in line],
            "points": {pid: {"elev": el[pid], "depth_cm": [None if v is None else round(v) for v in depth[pid]]} for pid in el}}

def main():
    ap = argparse.ArgumentParser(prog="nivo"); sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("destination"); r.add_argument("--models", default="icon-d2,ecmwf-ifs,ecmwf-aifs,gfs"); r.add_argument("--hours", type=int, default=72); r.add_argument("--outlook", type=int, default=360)
    ra = sub.add_parser("run-all"); ra.add_argument("destinations", nargs="*"); ra.add_argument("--models", default="icon-d2,ecmwf-ifs,ecmwf-aifs,gfs"); ra.add_argument("--hours", type=int, default=72); ra.add_argument("--outlook", type=int, default=360)
    v = sub.add_parser("verify"); v.add_argument("destination")
    n = sub.add_parser("new"); n.add_argument("destination"); n.add_argument("--name", required=True); n.add_argument("--lat", type=float, required=True); n.add_argument("--lon", type=float, required=True)
    b = sub.add_parser("backfill"); b.add_argument("destination"); b.add_argument("--model", default="gfs"); b.add_argument("--days", type=int, default=8)
    sub.add_parser("summary"); sub.add_parser("highlights")
    a = ap.parse_args()
    if a.cmd == "run": run(a.destination, a.models.split(","), a.hours, a.outlook)
    if a.cmd == "run-all": run_all(a.destinations, a.models.split(","), a.hours, a.outlook)
    if a.cmd == "summary": print(json.dumps(build_alps_summary(), ensure_ascii=False))
    if a.cmd == "highlights":
        from . import highlights; print(json.dumps(highlights.build(), ensure_ascii=False))
    if a.cmd == "new":
        from .builder import new
        for line in new(a.destination, a.name, a.lat, a.lon): print(" ·", line)
        print(f"next: python tools/validate_packs.py && python terrain/scripts/build_terrain.py {a.destination} fetch && ... build && python packages/pipeline/run.py run {a.destination}")
    if a.cmd == "backfill": print("backfilled", backfill(a.destination, a.model, a.days)); print(verify(a.destination))
    if a.cmd == "verify": p = pack(a.destination); print(observations.fetch(a.destination, p)); print(verify(a.destination))


def yesterday(dest, ref, days):
    """Compare today's days with the forecast issued ~24 h earlier (same dates): what changed since yesterday."""
    best = None
    for d in (OUT / dest / "archive").glob("*"):
        cj = d / "conditions.json"
        if not cj.exists() or "-" in d.name: continue
        r = dt.datetime.strptime(d.name, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc); age = (ref - r).total_seconds() / 3600
        if 12 <= age <= 36 and (best is None or abs(age - 24) < abs(best[0] - 24)): best = (age, cj)
    if not best: return None
    old = {x["date"]: x for x in json.loads(best[1].read_text(encoding="utf-8"))["days"]}
    rows = []
    for d in days:
        o = old.get(d["date"])
        if not o: continue
        dl = lambda a, b: None if a is None or b is None else round(a - b, 1)
        rows.append({"date": d["date"], "fl_max_then": o["freezing_level"]["max"], "fl_max_now": d["freezing_level"]["max"],
                     "fl_max_delta": dl(d["freezing_level"]["max"], o["freezing_level"]["max"]),
                     "snow_summit_then": o["bands"].get("summit", {}).get("new_snow_cm"), "snow_summit_now": d["bands"].get("summit", {}).get("new_snow_cm"),
                     "snow_delta": dl(d["bands"].get("summit", {}).get("new_snow_cm"), o["bands"].get("summit", {}).get("new_snow_cm"))})
    return {"run_hours_ago": round(best[0]), "days": rows}

def yesterday_check(dest, ref, tz, obs_daily):
    """Yesterday, forecast vs measured: the latest archived run issued before yesterday started (local time) and what the
    valley station measured. Shown as 'what we said yesterday' on the Today dashboard. Only real archived numbers."""
    from zoneinfo import ZoneInfo
    z = ZoneInfo(tz); yday = (dt.datetime.now(z) - dt.timedelta(days=1)).date(); start = dt.datetime.combine(yday, dt.time(0), z).astimezone(dt.timezone.utc)
    best = None
    for d in (OUT / dest / "archive").glob("*"):
        cj = d / "conditions.json"
        if not cj.exists() or "-" in d.name: continue
        r = dt.datetime.strptime(d.name, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
        if r <= start + dt.timedelta(hours=7) and (start - r).total_seconds() <= 36 * 3600 and (best is None or r > best[0]): best = (r, cj)
    if not best: return None
    day = next((x for x in json.loads(best[1].read_text(encoding="utf-8"))["days"] if x["date"] == yday.isoformat()), None)
    if not day: return None
    o = next((x for x in (obs_daily or {}).get("days", []) if x["date"] == yday.isoformat()), None)
    v = day["bands"].get("valley", {})
    return {"date": yday.isoformat(), "run": best[0].isoformat(), "station": (obs_daily or {}).get("station"),
            "forecast": {"t_min": v.get("t_min"), "t_max": v.get("t_max"), "fl_max": day["freezing_level"]["max"], "snow_summit": day["bands"].get("summit", {}).get("new_snow_cm")},
            # the whole day as forecast then (same shape as days[]), so the page can show a "Yesterday" card next to today
            "day": {k: day.get(k) for k in ("date", "bands", "phenomena", "freezing_level", "confidence", "trust")},
            "observed": {"t_min": o.get("t_min"), "t_max": o.get("t_max")} if o else None}

def prune(dest, keep_hours=48):
    """Keep full runs for today + yesterday only. Older runs are compacted to stations.json (what verification needs),
    then their full JSON is deleted. Returns counts; deletion errors (e.g. no delete permission) are reported, not raised."""
    now = dt.datetime.now(dt.timezone.utc); stats = {"compacted": 0, "deleted": 0, "errors": 0}
    for d in (OUT / dest / "archive").glob("*"):
        fj = d / "forecast.json"
        if not fj.exists(): continue
        try: r = dt.datetime.strptime(d.name.split("-")[0], "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
        except ValueError: continue
        if (now - r).total_seconds() / 3600 <= keep_hours: continue
        fc = json.loads(fj.read_text(encoding="utf-8"))
        st = {m: {pid: ser for pid, ser in by.items() if pid.startswith(("mf-", "slf-", "ms-"))} for m, by in fc["series"].items()}
        (d / "stations.json").write_text(json.dumps({"reference_run": fc["reference_run"], "series": st}, separators=(",", ":")), encoding="utf-8")
        stats["compacted"] += 1
        for f in list(d.glob("*.json")):
            if f.name == "stations.json": continue
            try: f.unlink(); stats["deleted"] += 1
            except OSError: stats["errors"] += 1
    return stats

def prune_raw(keep_hours=12, raw=None, now=None, keep_runs=()):
    """Delete downloaded GRIB run folders (RAW/<model>/<YYYYMMDDHH>/) older than keep_hours. Extracted values already live in
    data/<dest>/latest + archive, so raw files are only a cache shared by destinations of the same refresh (~800 MB per ICON-D2 run).
    Without this the cache grew ~19 GB in a few days and filled the VPS disk. Other entries (e.g. RAW/obs) are left alone."""
    raw = pathlib.Path(raw or RAW); now = now or dt.datetime.now(dt.timezone.utc); deleted = 0
    for d in raw.glob("*/*"):
        if not d.is_dir() or len(d.name) != 10 or not d.name.isdigit(): continue
        try: r = dt.datetime.strptime(d.name, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
        except ValueError: continue
        if (now - r).total_seconds() / 3600 <= keep_hours or d.name in keep_runs: continue
        shutil.rmtree(d, ignore_errors=True); deleted += 1
    return deleted

def backfill(dest, model_id, days, every_h=12, hours=72):
    """Re-run past model cycles (where the provider still serves them) into data/<dest>/archive/<run>-<model>/ for verification."""
    p = pack(dest); pts = points(p)
    for o in p.get("observation_stations", []):
        if o.get("lat") is not None: pts.append({"id": o["id"], "band": "station", "lat": o["lat"], "lon": o["lon"], "elev": o["elev"]})
    mod = importlib.import_module(f".models.{MODELS[model_id]}", __package__); steps = list(range(0, hours + 1, 3))
    now = latest_run(every_h, mod.META["delay_h"]); done = 0
    for k in range(1, days * 24 // every_h + 1):
        r = now - dt.timedelta(hours=every_h * k)
        d = OUT / dest / "archive" / f"{r:%Y%m%d%H}-{model_id}"
        if (d / "forecast.json").exists() and json.loads((d / "forecast.json").read_text(encoding="utf-8")).get("extract_version") == EXTRACT_VERSION: continue
        try:
            files = mod.fetch(r, steps, pts)
            if not files: continue
            inst, acc = extract(files, pts); ser = normalise(model_id, inst, acc, pts, steps)
            d.mkdir(parents=True, exist_ok=True)
            (d / "forecast.json").write_text(json.dumps({"destination": dest, "reference_run": r.isoformat(), "backfill": True, "extract_version": EXTRACT_VERSION, "series": {model_id: ser}}, separators=(",", ":")), encoding="utf-8")
            done += 1
        except Exception as e:
            print("skip", r, str(e)[:80])
    return done


def build_alps_summary(out_root=None):
    """Aggregate all destinations' latest/conditions.json into one compact data/alps-summary.json (~4 KB)
    so the hub page loads one file instead of 24 parallel conditions.json fetches."""
    base = pathlib.Path(out_root or OUT)
    items = {}
    for cj in sorted(base.glob("*/latest/conditions.json")):
        dest = cj.parents[1].name
        try: c = json.loads(cj.read_text(encoding="utf-8"))
        except Exception: continue
        days = c.get("days") or []
        d0 = days[0] if days else None
        snow72 = round(sum((x.get("bands", {}).get("summit", {}).get("new_snow_cm") or 0) for x in days[:3]), 1) if days else None
        snow72_v = round(sum((x.get("bands", {}).get("valley", {}).get("new_snow_cm") or 0) for x in days[:3]), 1) if days else None
        av = c.get("avalanche") or {}
        av_max = av.get("max_level") if av.get("status") == "current" else None      # an expired level must never look like today's
        if av_max is None and av.get("ratings") and av.get("status") == "current":
            lvls = [r.get("level") for r in av["ratings"] if r.get("level") is not None]
            av_max = max(lvls) if lvls else None
        inv_ind = next((x.get("days", [{}])[0] for x in (c.get("indicators") or []) if x.get("id") == "valley-inversion"), None)
        ok_models = [m["id"] for m in (c.get("models") or []) if m.get("status") == "ok"]
        fl = d0.get("freezing_level") if d0 else None
        items[dest] = {
            "id": dest,
            "generated_at": c.get("generated_at"),
            "models_ok": ok_models,
            "date": d0.get("date") if d0 else None,
            "freezing_level": fl,
            "fl_min": fl.get("min") if isinstance(fl, dict) else None,
            "fl_max": fl.get("max") if isinstance(fl, dict) else None,
            "confidence": d0.get("confidence") if d0 else None,
            "trust": (d0.get("trust") or {}).get("score") if d0 else None,
            "valley": d0.get("bands", {}).get("valley") if d0 else None,
            "summit": d0.get("bands", {}).get("summit") if d0 else None,
            "snow72_summit_cm": snow72,
            "snow_72h_cm": snow72,
            "snow72_valley_cm": snow72_v,
            "avalanche": {"status": av.get("status"), "max_level": av_max, "valid_to": av.get("valid_to"), "url": av.get("url") or av.get("page")} if av else None,
            "avalanche_level": av_max,
            "effects_count": len(d0.get("phenomena") or []) if d0 else 0,
            "inversion": {"value": inv_ind.get("value"), "level": inv_ind.get("level")} if inv_ind else None,
        }
    payload = {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "count": len(items), "destinations": items}
    base.mkdir(parents=True, exist_ok=True)
    (base / "alps-summary.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {"destinations": len(items), "path": str(base / "alps-summary.json")}


if __name__ == "__main__": main()
