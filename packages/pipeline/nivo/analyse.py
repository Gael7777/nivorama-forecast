"""Divergence statistics, daily summaries, confidence, phenomena rules engine and the deterministic template verdict."""
import statistics as st, datetime as dt, zoneinfo
CONF = {"freezing_level": (250, 600)}     # spread thresholds (m) for high / medium confidence (config/confidence.yaml later)
OUTLIER_FL_M = 400

def stats(vals):
    v = [x for x in vals.values() if x is not None]
    if not v: return None
    med = st.median(v)
    out = {"median": round(med, 2), "min": round(min(v), 2), "max": round(max(v), 2), "spread": round(max(v) - min(v), 2), "n": len(v)}
    return out

def divergence(series, models, pts, steps, vars_):
    """series[model][point][step][var] -> div[point][var][step] = stats + per-model values + outliers."""
    div = {}
    for p in pts:
        div[p] = {}
        for var in vars_:
            div[p][var] = {}
            for s in steps:
                vals = {m: series[m].get(p, {}).get(s, {}).get(var) for m in models}
                sstat = stats(vals)
                if sstat and var == "freezing_level":
                    sstat["outliers"] = [m for m, x in vals.items() if x is not None and abs(x - sstat["median"]) > OUTLIER_FL_M]
                div[p][var][s] = {"values": vals, **(sstat or {})}
    return div

def _cond(series_m, c, s, fired):
    if "ref_phenomenon" in c: return fired.get(c["ref_phenomenon"], False)
    v = series_m.get(c["at"], {}).get(s, {}).get(c["var"])
    if v is None: return None
    if "ref" in c:
        r = series_m.get(c["ref"]["at"], {}).get(s, {}).get(c["ref"]["var"])
        if r is None: return None
        rhs = r + c.get("delta", 0)
    else: rhs = c["value"]
    op = c["op"]
    if op == "between": return rhs[0] <= v <= rhs[1]
    return {"<": v < rhs, "<=": v <= rhs, ">": v > rhs, ">=": v >= rhs}[op]

def rules(phenomena, series, models, steps):
    """For each phenomenon and step: share of models (with data) in which all conditions hold."""
    res = {}
    for s in steps:
        fired_by_model = {m: {} for m in models}
        for ph in phenomena:
            conds = ph["detect"].get("all", []); votes = []
            for m in models:
                r = [_cond(series[m], c, s, fired_by_model[m]) for c in conds]
                if any(x is None for x in r): continue
                ok = all(r); fired_by_model[m][ph["id"]] = ok; votes.append(ok)
            res.setdefault(ph["id"], {})[s] = {"agreement": round(sum(votes) / len(votes), 2) if votes else None, "n": len(votes)}
    return res

def daily(div, rule_res, run, steps, tz, bands):
    """Per local day: band facts + confidence + active phenomena."""
    z = zoneinfo.ZoneInfo(tz); days = {}
    for s in steps:
        if s == 0: continue
        day = (run + dt.timedelta(hours=s)).astimezone(z).date().isoformat(); days.setdefault(day, []).append(s)
    today = dt.datetime.now(z).date().isoformat()               # never label a past day as "Today"
    out = []
    for day, ss in [kv for kv in days.items() if kv[0] >= today][:3]:
        d = {"date": day, "bands": {}, "phenomena": []}
        for pid, band in bands.items():
            t = [div[pid]["t_best"][s].get("median") for s in ss]          # learned estimator + bias correction (corrections.py)
            t = [x for x in t if x is not None]
            sn = [div[pid]["snowfall"][s].get("median") for s in ss]
            snv = [x for x in sn if x is not None]
            d["bands"][band] = {"t_min": round(min(t), 1) if t else None, "t_max": round(max(t), 1) if t else None,
                                "new_snow_cm": round(sum(snv), 1) if snv else None}
        fl_med = [div["valley"]["freezing_level"][s].get("median") for s in ss]; fl_med = [x for x in fl_med if x is not None]
        spreads = [div["valley"]["freezing_level"][s].get("spread") for s in ss]; spreads = [x for x in spreads if x is not None]
        sp = st.median(spreads) if spreads else None
        d["freezing_level"] = {"min": round(min(fl_med)) if fl_med else None, "max": round(max(fl_med)) if fl_med else None,
                               "spread_median": round(sp) if sp is not None else None}
        d["confidence"] = None if sp is None else ("high" if sp < CONF["freezing_level"][0] else "medium" if sp < CONF["freezing_level"][1] else "low")
        # per-model daily figures for the agreement matrix
        models = list(div["valley"]["freezing_level"][ss[0]]["values"].keys())
        def agg(pid, var, fn):
            r = {}
            for m in models:
                v = [div[pid][var][s]["values"].get(m) for s in ss]; v = [x for x in v if x is not None]
                r[m] = round(fn(v), 1) if v else None
            return r
        d["by_model"] = {"freezing_level_mean": agg("valley", "freezing_level", lambda v: sum(v) / len(v)),
                         "snow_summit_cm": agg("summit", "snowfall", sum), "precip_valley_mm": agg("valley", "precip", sum),
                         "t_valley_min": agg("valley", "t_best", min), "t_valley_max": agg("valley", "t_best", max),
                         "wind_700_max": agg("summit", "wind_speed_700", max)}
        for ph, per in rule_res.items():
            ag = [per[s]["agreement"] for s in ss if per[s]["agreement"] is not None]
            if ag and max(ag) >= 0.5: d["phenomena"].append({"id": ph, "agreement_max": max(ag)})
        out.append(d)
    return out

def verdict(days, names, n_models):
    """Deterministic EN template (FR/DE in agent/templates later). Uses only numbers from `days`."""
    lines = []
    for i, d in enumerate(days):
        when = ["Today", "Tomorrow", "Day 3"][i] if i < 3 else d["date"]
        fl = d["freezing_level"]; top = d["bands"].get("summit", {}); val = d["bands"].get("valley", {})
        parts = []
        if fl["min"] is not None: parts.append(f"freezing level {fl['min']:,}–{fl['max']:,} m ({d['confidence']} agreement across {n_models} models)")
        if top.get("new_snow_cm") is not None:
            parts.append(f"{top['new_snow_cm']:.0f} cm new snow up high" if top["new_snow_cm"] >= 1 else "no significant snow up high")
        if val.get("t_min") is not None: parts.append(f"valley {val['t_min']:.0f} to {val['t_max']:.0f} °C")
        ph = [names[p["id"]] for p in d["phenomena"]]
        if ph: parts.append("watch: " + ", ".join(ph).lower())
        lines.append(f"{when}: " + "; ".join(parts) + ".")
    return {"headline": lines[0] if lines else "No model data available.", "days": lines, "template": "en-v0.1", "llm": False}


SEV = ["none", "low", "moderate", "high"]
def _level(value, thresholds):
    """thresholds = [low, moderate, high] ascending."""
    if value is None: return None
    return SEV[sum(value >= t for t in thresholds)]

def indicators(phenomena, div, rule_res, run, steps, tz):
    """Per phenomenon and local day: a measurable indicator + severity (levels in phenomena.yaml `indicator`)."""
    z = zoneinfo.ZoneInfo(tz); today = dt.datetime.now(z).date().isoformat(); days = {}
    for s in steps:
        if s == 0: continue
        d = (run + dt.timedelta(hours=s)).astimezone(z).date().isoformat()
        if d >= today: days.setdefault(d, []).append(s)
    out = []
    for ph in phenomena:
        ind = ph.get("indicator") or {}; typ = ind.get("type"); rows = []
        for day, ss in list(days.items())[:3]:
            v = None
            if typ == "inversion_dT":                       # mid minus valley (best estimates); > 0 = inversion strength
                a = [(div["mid"]["t_best"][s].get("median"), div["valley"]["t_best"][s].get("median")) for s in ss]
                a = [m - v_ for m, v_ in a if m is not None and v_ is not None]; v = round(max(a), 1) if a else None
            elif typ == "wind_sector":                      # max wind at 700 hPa while blowing from the sector
                lo, hi = ind["sector"]
                a = [div["summit"]["wind_speed_700"][s].get("median") for s in ss if (div["summit"]["wind_dir_700"][s].get("median") or -1) >= lo and (div["summit"]["wind_dir_700"][s].get("median") or 999) <= hi]
                a = [x for x in a if x is not None]; v = round(max(a)) if a else 0
            elif typ == "precip_sector":
                lo, hi = ind["sector"]; pt = ind.get("at", "valley")
                a = [div[pt]["precip"][s].get("median") or 0 for s in ss if lo <= (div["summit"]["wind_dir_700"][s].get("median") or -1) <= hi]
                v = round(sum(a), 1)
            elif typ == "agreement":
                a = [rule_res[ph["id"]][s]["agreement"] for s in ss if rule_res.get(ph["id"], {}).get(s, {}).get("agreement") is not None]
                v = round(max(a) * 100) if a else None
            rows.append({"date": day, "value": v, "level": _level(v, ind.get("levels", [1e9, 1e9, 1e9]))})
        out.append({"id": ph["id"], "unit": ind.get("unit", ""), "label": ind.get("label", ""), "days": rows})
    return out
