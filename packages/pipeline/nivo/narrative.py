"""Forecaster-style bulletin as LANGUAGE-NEUTRAL messages: each section is a list of {"k": message key, "p": params}.
The site renders keys with its locale files (site/i18n/locales/*.json), so adding a language never touches the pipeline.
Deterministic, every number comes from the facts passed in. Official texts (avalanche) are passed through with their language."""
import datetime as dt, zoneinfo, statistics as st

def _med(div, pid, var, steps):
    v = [div[pid][var][s].get("median") for s in steps if s in div.get(pid, {}).get(var, {})]
    return [x for x in v if x is not None]

def _sky(cloud):
    return "clear" if cloud < 20 else "sunny" if cloud < 45 else "mixed" if cloud < 75 else "grey"

def build(div, days, indicators, ref, steps, tz, names, n_models, avalanche=None):
    z = zoneinfo.ZoneInfo(tz); now = dt.datetime.now(z)
    local = {s: (ref + dt.timedelta(hours=s)).astimezone(z) for s in steps}
    today = [s for s in steps if local[s].date() == now.date() and 8 <= local[s].hour <= 18 and s > 0]
    night = [s for s in steps if (local[s].date() == now.date() and local[s].hour >= 20) or (local[s].date() == now.date() + dt.timedelta(days=1) and local[s].hour <= 7)]
    M = lambda k, **p: {"k": k, "p": p}
    out = {"version": "narrative-keys-v1"}
    p = _med(div, "valley", "mslp", steps[:9]); pr = sum(_med(div, "valley", "precip", steps[1:17]))
    if len(p) >= 2:
        d = p[-1] - p[0]
        k = "sit.high" if p[0] > 1022 and d > -3 else "sit.falling" if d < -4 else "sit.rising" if d > 4 else "sit.slack"
        out["situation"] = [M(k), M("sit.dry48") if pr < 1 else M("sit.precip48", mm=round(pr))]
    if today:
        s = []
        cl = _med(div, "summit", "total_cloud", today); fl = _med(div, "valley", "freezing_level", today)
        if cl: s.append(M(f"today.sky.{_sky(st.mean(cl))}"))
        if fl: s.append(M("today.fl", m=int(round(st.mean(fl), -2))))
        tv = next((d for d in days if d["date"] == now.date().isoformat()), None)
        if tv and tv["bands"].get("summit", {}).get("t_max") is not None:
            b = tv["bands"]
            s.append(M("today.temps", hi=round(b["summit"]["t_max"]), lo=round(b["valley"]["t_max"])) if b.get("valley", {}).get("t_max") is not None else M("today.temps_high", hi=round(b["summit"]["t_max"])))
        out["today"] = s
    if night:
        s = []
        tv = _med(div, "valley", "t_best", night); tm = _med(div, "mid", "t_best", night); cl = _med(div, "valley", "low_cloud", night)
        if tv: s.append(M("night.valley_min", t=round(min(tv))))
        if tv and tm and st.mean(tm) - st.mean(tv) > 1.5: s.append(M("night.cold_pool"))
        if cl and st.mean(cl) > 60: s.append(M("night.fog"))
        pn = sum(_med(div, "valley", "precip", night))
        if pn >= 1:
            sl = _med(div, "valley", "snow_line", night)
            s.append(M("night.precip_snow", mm=round(pn), m=int(round(min(sl), -2))) if sl else M("night.precip", mm=round(pn)))
        out["tonight"] = s or [M("night.quiet")]
    if len(days) > 1:
        d1 = days[1] if days[0]["date"] == now.date().isoformat() else days[0]
        fl = d1["freezing_level"]; sn = d1["bands"].get("summit", {}).get("new_snow_cm")
        out["tomorrow"] = ([M("tom.fl", a=fl["min"], b=fl["max"])] if fl["min"] is not None else []) + [M("tom.snow", cm=round(sn)) if sn and sn >= 2 else M("tom.nosnow")]
    conf = [d["confidence"] for d in days if d.get("confidence")]
    if conf: out["reliability"] = [M("rel.line", today=conf[0], tomorrow=conf[1] if len(conf) > 1 else conf[0], n=n_models)]
    if avalanche and avalanche.get("max_level") and avalanche.get("status") == "current":
        out["avalanche"] = [M("aval.line", level=avalanche["max_level"], date=(avalanche.get("issued") or "")[:10], headline=avalanche.get("headline") or "", headline_lang="fr" if avalanche.get("provider") == "meteofrance-bra" else "en")]
    return out
