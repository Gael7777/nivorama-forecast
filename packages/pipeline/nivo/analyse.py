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

def divergence(series, models, pts, steps, vars_, vote=None):
    """series[model][point][step][var] -> div[point][var][step] = stats + per-model values + outliers.
    `values` lists every model; median/spread/outliers use only `vote` (default: all). Compare-only models (the AI model
    until its track record here is measured) are shown next to the median, never inside it."""
    div = {}; vote = set(vote if vote is not None else models)
    for p in pts:
        div[p] = {}
        for var in vars_:
            div[p][var] = {}
            for s in steps:
                vals = {m: series[m].get(p, {}).get(s, {}).get(var) for m in models}
                sstat = stats({m: x for m, x in vals.items() if m in vote})
                if sstat and var == "freezing_level":
                    sstat["outliers"] = [m for m, x in vals.items() if m in vote and x is not None and abs(x - sstat["median"]) > OUTLIER_FL_M]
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

def daily(div, rule_res, run, steps, tz, bands, elev=None):
    """Per local day: band facts + confidence + active phenomena + morning / afternoon / evening (parts)."""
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
        d["parts"] = parts(div, run, steps, z, day, bands, elev or {})
        out.append(d)
    return out

# ---- morning / afternoon / evening (local time). Instantaneous values by valid time; amounts over a step (precip, new snow)
# by the middle of their interval, so the 06–09 h shower counts for the morning, not for the night before.
PARTS = (("morning", 6, 12), ("afternoon", 12, 18), ("evening", 18, 24))
PART_WET_MM = 0.4

def sky_code(precip_mm, snow_line, valley_elev, cloud, low_cloud, inversion):
    """One word for the sky at the valley point over a part of the day (the site draws the icon and words it)."""
    if precip_mm is not None and precip_mm >= PART_WET_MM:
        if snow_line is None or valley_elev is None: return "rain"
        return "snow" if snow_line <= valley_elev + 150 else "sleet" if snow_line <= valley_elev + 450 else "rain"
    if low_cloud is not None and low_cloud >= 70 and inversion: return "fog"
    if cloud is None: return None
    return "cloudy" if cloud >= 80 else "partly" if cloud >= 40 else "clear"

def parts(div, run, steps, z, day, bands, elev):
    def at(s, back=0): return (run + dt.timedelta(hours=s) - dt.timedelta(hours=back)).astimezone(z)
    med = lambda pid, var, ss: [x for x in (div.get(pid, {}).get(var, {}).get(s, {}).get("median") for s in ss) if x is not None]
    prev = {s: p for p, s in zip(steps, steps[1:])}
    out = {}
    for name, h0, h1 in PARTS:
        inst = [s for s in steps if s > 0 and at(s).date().isoformat() == day and h0 <= at(s).hour < h1]
        amt = [s for s in steps if s > 0 and (lambda t: t.date().isoformat() == day and h0 <= t.hour + t.minute / 60 < h1)(at(s, (s - prev.get(s, s - 3)) / 2))]
        if not inst and not amt: continue
        r = {"t": {}, "new_snow_cm": {}}
        for pid, band in bands.items():
            t = med(pid, "t_best", inst); sn = med(pid, "snowfall", amt)
            r["t"][band] = round(sum(t) / len(t), 1) if t else None
            r["new_snow_cm"][band] = round(sum(sn), 1) if sn else None
        fl = med("valley", "freezing_level", inst); sl = med("valley", "snow_line", inst)
        pr = med("valley", "precip", amt); cl = med("valley", "total_cloud", inst); lc = med("valley", "low_cloud", inst)
        r["freezing_level"] = round(sum(fl) / len(fl), -1) if fl else None
        r["snow_line"] = round(min(sl), -1) if sl else None
        r["precip_mm"] = round(sum(pr), 1) if pr else None
        r["cloud"] = round(sum(cl) / len(cl)) if cl else None
        r["low_cloud"] = round(sum(lc) / len(lc)) if lc else None
        tv, tm = r["t"].get("valley"), r["t"].get("mid")
        r["inversion"] = tv is not None and tm is not None and tm - tv >= 1.0
        r["sky"] = sky_code(r["precip_mm"], r["snow_line"], elev.get("valley"), r["cloud"], r["low_cloud"], r["inversion"])
        r["hours"] = [at(s).strftime("%H:%M") for s in inst]
        out[name] = r
    return out

# ---- days 4–15: trend (days 4–7, daily) and outlook (days 8–15, two periods). Models do not share a time grid this far out
# (GFS runs every 6 h, ECMWF every 12 h), so each model is first summarised per local day, then the models are compared.
OUTLOOK_FIRST = 3          # index of the first day after the detailed 3 (0 = today)
OUTLOOK_DAYS = 15
PERIODS = ((7, 9), (10, 14))   # day indexes (0 = today) -> "days 8–10", "days 11–15"

def _lin(x, good, bad):
    return None if x is None else max(0.0, min(1.0, 1 - (x - good) / (bad - good)))

def outlook(aligned, voters, models, ref, tz, bands):
    z = zoneinfo.ZoneInfo(tz); today = dt.datetime.now(z).date()
    perday = {}                                     # (model, date) -> list of (step, row-by-band)
    for m in models:
        ss = sorted({s for pid in aligned[m] for s in aligned[m][pid]})
        prev = {s: p for p, s in zip(ss, ss[1:])}
        for s in ss:
            if s == 0: continue
            t = ref + dt.timedelta(hours=s)
            back = (s - prev.get(s, s)) / 2
            perday.setdefault((m, (t - dt.timedelta(hours=back)).astimezone(z).date(), "amt"), []).append(s)
            perday.setdefault((m, t.astimezone(z).date(), "inst"), []).append(s)
    def model_day(m, day):
        inst = perday.get((m, day, "inst"), []); amt = perday.get((m, day, "amt"), [])
        if len(inst) < 3: return None                  # a model that covers only part of the day is left out of that day
        A = aligned[m]
        g = lambda pid, var, ss: [x for x in (A.get(pid, {}).get(s, {}).get(var) for s in ss) if x is not None]
        fl = g("valley", "freezing_level", inst); pr = g("valley", "precip", amt); cl = g("valley", "total_cloud", inst)
        r = {"fl": round(sum(fl) / len(fl)) if fl else None, "fl_max": round(max(fl)) if fl else None, "fl_min": round(min(fl)) if fl else None,
             "precip_mm": round(sum(pr), 1) if len(pr) >= 2 else None, "cloud": round(sum(cl) / len(cl)) if cl else None, "bands": {}}
        for pid, band in bands.items():
            t = g(pid, "t_best", inst); sn = g(pid, "snowfall", amt)
            r["bands"][band] = {"t_min": round(min(t), 1) if t else None, "t_max": round(max(t), 1) if t else None,
                                "new_snow_cm": round(sum(sn), 1) if len(sn) >= 2 else None}
        return r
    def med(xs):
        xs = [x for x in xs if x is not None]; return st.median(xs) if xs else None
    days = []
    for i in range(OUTLOOK_FIRST, OUTLOOK_DAYS):
        day = today + dt.timedelta(days=i)
        per = {m: model_day(m, day) for m in models}; per = {m: v for m, v in per.items() if v}
        vote = {m: v for m, v in per.items() if m in voters}
        if not vote: continue
        fl = [v["fl"] for v in vote.values() if v["fl"] is not None]
        flmed = med(fl); spread = (max(fl) - min(fl)) if len(fl) >= 2 else None
        pr = [v["precip_mm"] for v in vote.values()]
        d = {"date": day.isoformat(), "day_index": i, "n": len(vote),
             "freezing_level": {"median": None if flmed is None else round(flmed, -1),
                                "min": None if not vote else (lambda x: round(min(x), -1) if x else None)([v["fl_min"] for v in vote.values() if v["fl_min"] is not None]),
                                "max": None if not vote else (lambda x: round(max(x), -1) if x else None)([v["fl_max"] for v in vote.values() if v["fl_max"] is not None]),
                                "spread": None if spread is None else round(spread)},
             "precip_mm": None if med(pr) is None else round(med(pr), 1),
             "cloud": None if med([v["cloud"] for v in vote.values()]) is None else round(med([v["cloud"] for v in vote.values()])),
             "bands": {}, "by_model": {m: {"fl": v["fl"], "precip_mm": v["precip_mm"], "snow_summit_cm": v["bands"].get("summit", {}).get("new_snow_cm")} for m, v in per.items()}}
        for band in bands.values():
            def bm(k, fn=med):
                x = [v["bands"].get(band, {}).get(k) for v in vote.values()]; r = fn([y for y in x if y is not None]) if any(y is not None for y in x) else None
                return None if r is None else round(r, 1)
            d["bands"][band] = {"t_min": bm("t_min"), "t_max": bm("t_max"), "new_snow_cm": bm("new_snow_cm")}
        snow = [v["bands"].get("summit", {}).get("new_snow_cm") for v in vote.values()]; snow = [x for x in snow if x is not None]
        # confidence 0–100: how close the models are (0 °C level, precipitation) and how far ahead the day is
        a_fl = _lin(spread, 200, 1200); a_pr = _lin((max(pr) - min(pr)) if len([x for x in pr if x is not None]) >= 2 and None not in pr else None, 1, 15)
        A = [x for x in (a_fl, a_pr) if x is not None]
        A = (sum(A) / len(A)) if A else 0.5
        if len(vote) < 2: A = min(A, 0.4)              # one model alone: no agreement to measure
        L = max(0.2, 1 - 0.07 * i)
        c = round(100 * (0.55 * A + 0.45 * L))
        d["confidence"] = {"score": c, "level": "high" if c >= 70 else "fair" if c >= 45 else "low", "agreement": round(A, 2), "lead": round(L, 2)}
        d["signals"] = signals(d)
        d["sky"] = "wet" if (d["precip_mm"] or 0) >= 2 else sky_code(None, None, None, d["cloud"], None, False)
        ai = [m for m in per if m not in voters]
        if ai and flmed is not None and per[ai[0]]["fl"] is not None: d["ai_fl_delta"] = round(per[ai[0]]["fl"] - flmed, -1) + 0.0
        days.append(d)
    used = {m for d in days for m in d["by_model"]}
    out = {"version": "outlook-v1", "models": [m for m in models if m in voters and m in used], "compare": [m for m in models if m not in voters and m in used],
           "trend": [d for d in days if d["day_index"] < PERIODS[0][0]], "days": days, "periods": []}
    for a, b in PERIODS:
        ds = [d for d in days if a <= d["day_index"] <= b]
        if len(ds) < 2: continue
        fls = [d["freezing_level"]["median"] for d in ds if d["freezing_level"]["median"] is not None]
        prs = [d["precip_mm"] for d in ds if d["precip_mm"] is not None]
        sns = [d["bands"].get("summit", {}).get("new_snow_cm") for d in ds]; sns = [x for x in sns if x is not None]
        snv = [d["bands"].get("valley", {}).get("new_snow_cm") for d in ds]; snv = [x for x in snv if x is not None]
        p = {"from": ds[0]["date"], "to": ds[-1]["date"], "day_from": a + 1, "day_to": ds[-1]["day_index"] + 1, "days": len(ds),
             "freezing_level": {"min": min(fls) if fls else None, "max": max(fls) if fls else None, "first": fls[0] if fls else None, "last": fls[-1] if fls else None},
             "precip_mm": round(sum(prs), 1) if prs else None, "wet_days": sum(1 for x in prs if x >= 2),
             "new_snow_cm": {"summit": round(sum(sns)) if sns else None, "valley": round(sum(snv)) if snv else None},
             "confidence": {"score": round(sum(d["confidence"]["score"] for d in ds) / len(ds))}}
        p["confidence"]["level"] = "high" if p["confidence"]["score"] >= 70 else "fair" if p["confidence"]["score"] >= 45 else "low"
        p["signals"] = signals({"freezing_level": {"median": p["freezing_level"]["max"]}, "precip_mm": (p["precip_mm"] or 0) / max(1, len(ds)),
                                "bands": {"summit": {"new_snow_cm": p["new_snow_cm"]["summit"]}, "valley": {"new_snow_cm": p["new_snow_cm"]["valley"]}}})
        if fls and len(fls) >= 2: p["fl_trend"] = "rising" if fls[-1] - fls[0] >= 400 else "falling" if fls[0] - fls[-1] >= 400 else "steady"
        out["periods"].append(p)
    return out

def signals(d):
    """Language-neutral tags for a day or a period (the site words them): snow up high / in the valley, wet, dry, mild, cold."""
    s = []; fl = (d.get("freezing_level") or {}).get("median"); pr = d.get("precip_mm"); b = d.get("bands") or {}
    if (b.get("valley") or {}).get("new_snow_cm") is not None and b["valley"]["new_snow_cm"] >= 2: s.append("snow_valley")
    elif (b.get("summit") or {}).get("new_snow_cm") is not None and b["summit"]["new_snow_cm"] >= 5: s.append("snow_high")
    if pr is not None: s.append("wet" if pr >= 5 else "dry" if pr < 0.5 else "showers")
    if fl is not None: s += ["mild"] if fl >= 2800 else ["cold"] if fl <= 800 else []
    return s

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
