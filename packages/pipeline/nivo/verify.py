"""Verification ('inaccuracy detection'): pair every archived forecast with ground truth at the same station and hour.

Temperature is scored with two estimators per model:
  t2m        — the model's own 2 m temperature at its nearest grid cell (sits at the MODEL's terrain height)
  t_at_elev  — free-air temperature from the model's pressure levels at the STATION's real altitude
The difference between the two scores is the orography / inversion error the spec worries about.
Output: data/<dest>/verification/scores.json — bias (forecast − observed), MAE, n, by model × station × estimator × lead bucket,
plus a per-model summary and a 'yesterday' table. Corrections are only applied downstream once n ≥ MIN_PAIRS."""
import json, datetime as dt, statistics as st, pathlib
from .common import OUT
LEADS = [(0, 24), (24, 48), (48, 72)]
MIN_PAIRS = 40
WINDOW_DAYS = 30

def _load_obs(dest):
    obs = {}
    for f in (OUT / dest / "obs").glob("*.json"):
        d = json.loads(f.read_text(encoding="utf-8")); obs[d["station"]["id"]] = d
    return obs

def verify(dest):
    obs = _load_obs(dest)
    if not obs: return {"status": "no observations"}
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=WINDOW_DAYS)
    pairs = []                                    # (model, station, var, estimator, lead, fc, ob, valid_time)
    runs = 0
    for run_dir in sorted((OUT / dest / "archive").glob("*")):
        fj = run_dir / "forecast.json"
        if not fj.exists(): fj = run_dir / "stations.json"          # pruned run: compact station series
        if not fj.exists(): continue
        fc = json.loads(fj.read_text(encoding="utf-8"))
        ref = dt.datetime.fromisoformat(fc["reference_run"])
        if ref < since: continue
        runs += 1
        for m, by_pt in fc["series"].items():
            for sid, ser in by_pt.items():
                if sid not in obs: continue
                hours = obs[sid]["hours"]
                for s, row in ser.items():
                    s = int(s); vt = ref + dt.timedelta(hours=s); key = vt.isoformat()
                    o = hours.get(key)
                    if not o: continue
                    if o.get("t") is not None:
                        for est in ("t2m", "t_at_elev"):
                            if row.get(est) is not None: pairs.append((m, sid, "t", est, s, row[est], o["t"], key))
                    if row.get("precip") is not None and s >= 3:       # 3 h sums
                        acc = [hours.get((vt - dt.timedelta(hours=h)).isoformat(), {}).get("precip") for h in range(3)]
                        if all(a is not None for a in acc): pairs.append((m, sid, "precip3h", "model", s, row["precip"], round(sum(acc), 2), key))
                    if row.get("snow_depth") is not None and o.get("snow_depth") is not None:
                        pairs.append((m, sid, "snow_depth", "model", s, row["snow_depth"], o["snow_depth"], key))
    table, groups = [], {}
    for p in pairs:
        lb = next((f"{a}-{b}h" for a, b in LEADS if a <= p[4] < b), None)
        if lb: groups.setdefault((p[0], p[1], p[2], p[3], lb), []).append(p[5] - p[6])
    for (m, sid, var, est, lb), errs in sorted(groups.items()):
        table.append({"model": m, "station": sid, "var": var, "estimator": est, "lead": lb, "n": len(errs),
                      "bias": round(st.mean(errs), 2), "mae": round(st.mean(abs(e) for e in errs), 2)})
    summary = {}
    for r in table:
        if r["var"] != "t": continue
        s = summary.setdefault(r["model"], {}).setdefault(r["estimator"], {"n": 0, "abs": 0.0, "sum": 0.0})
        s["n"] += r["n"]; s["abs"] += r["mae"] * r["n"]; s["sum"] += r["bias"] * r["n"]
    summary = {m: {e: {"n": v["n"], "mae": round(v["abs"] / v["n"], 2), "bias": round(v["sum"] / v["n"], 2)} for e, v in es.items() if v["n"]} for m, es in summary.items()}
    latest_obs = max((max(d["hours"]) for d in obs.values() if d["hours"]), default=None)
    out = {"destination": dest, "generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "window_days": WINDOW_DAYS,
           "runs_considered": runs, "pairs": len(pairs), "min_pairs_for_correction": MIN_PAIRS, "latest_observation": latest_obs,
           "status": "learning" if len(pairs) < MIN_PAIRS else "active", "summary_t": summary, "table": table,
           "attribution": next(iter(obs.values()))["attribution"]}
    d = OUT / dest / "verification"; d.mkdir(parents=True, exist_ok=True)
    (d / "scores.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return {k: out[k] for k in ("status", "runs_considered", "pairs", "latest_observation")}

def observed_profile(dest):
    """Latest hour with most stations reporting T: altitude profile + observed inversion (for the site)."""
    obs = _load_obs(dest)
    counts = {}
    for d in obs.values():
        for h, v in d["hours"].items():
            if v.get("t") is not None: counts[h] = counts.get(h, 0) + 1
    if not counts: return None
    best = max(counts, key=lambda h: (counts[h], h))
    best = max((h for h, c in counts.items() if c >= max(counts.values()) - 1), default=best)
    rows = sorted(({"id": d["station"]["id"], "station": d["station"]["name"], "elev": d["station"]["elev"], **{k: d["hours"].get(best, {}).get(k) for k in ("t", "snow_depth", "wind")}}
                   for d in obs.values() if d["hours"].get(best, {}).get("t") is not None), key=lambda r: r["elev"])
    low = [r for r in rows if r["elev"] < 1400]; high = [r for r in rows if 1400 <= r["elev"] < 3000]
    inv = bool(low and high and min(r["t"] for r in low) < max(r["t"] for r in high))
    return {"time": best, "stations": rows, "inversion_observed": inv, "attribution": next(iter(obs.values()))["attribution"]}

def observed_daily(dest, station_id, tz, days=7):
    """Daily observed min/max temperature (local days) at one station — ground truth for the 'Your call' game."""
    import zoneinfo
    f = OUT / dest / "obs" / f"{station_id}.json"
    if not f.exists(): return None
    d = json.loads(f.read_text(encoding="utf-8")); z = zoneinfo.ZoneInfo(tz); by = {}
    for h, v in d["hours"].items():
        if v.get("t") is None: continue
        day = dt.datetime.fromisoformat(h).astimezone(z).date().isoformat(); by.setdefault(day, []).append(v["t"])
    keep = sorted(k for k, v in by.items() if len(v) >= 20)[-days:]
    return {"station": d["station"]["name"], "elev": d["station"]["elev"], "days": [{"date": k, "t_min": min(by[k]), "t_max": max(by[k])} for k in keep]}


def station_sheets(dest, pack, aligned, ref, hours=48):
    """Per ground station: identity, last `hours` of observations, model values at the station for every forecast step,
    and its verification scores — everything the 3D station panel and the profile chart need."""
    obs = _load_obs(dest)
    if not obs: return None
    sf = OUT / dest / "verification" / "scores.json"
    sc = json.loads(sf.read_text(encoding="utf-8"))["table"] if sf.exists() else []
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "reference_run": ref.isoformat(), "stations": []}
    for s in pack.get("observation_stations", []):
        d = obs.get(s["id"])
        if not d: continue
        hrs = sorted(d["hours"])[-hours:]
        fc = {m: {str(k): {x: row.get(x) for x in ("t_best", "t_at_elev", "t2m", "precip", "wind_speed_700", "snow_depth")} for k, row in ser.get(s["id"], {}).items()} for m, ser in aligned.items()}
        out["stations"].append({"id": s["id"], "name": s["name"], "elev": s["elev"], "lat": s.get("lat"), "lon": s.get("lon"),
                                "obs": [{"time": h, **d["hours"][h]} for h in hrs], "forecast": fc,
                                "scores": [r for r in sc if r["station"] == s["id"] and r["var"] == "t" and r["lead"] == "0-24h"]})
    out["attribution"] = next(iter(obs.values()))["attribution"]
    return out
