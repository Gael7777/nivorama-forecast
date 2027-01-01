"""Daily stories for social posts: reads every destination's latest/*.json and writes data/hub/highlights.json
(served at /data/hub/highlights.json). Numbers only, no prose: the site's /capture/<destination> page turns a story into
a title and a caption in EN / FR / DE, and tools/reels/render.mjs films it. Format: docs/social.md.

Every number covers an explicit window (`from` → `to`) that starts with the 3 h step in progress, so snow that has
already fallen earlier today never counts. Avalanche danger is left out on purpose: it is a safety bulletin, not a hook, and our French copy is a day old."""
import datetime as dt, json, zoneinfo
from .common import OUT, pack

VERSION = "highlights-v1"
WINDOW_H = 36            # ICON-D2 ends 48 h after its run: a longer window would silently drop our finest model
VALID_H = 14             # a story older than this must not be posted (`expires_at`)
SNOW_CM, FL_SPREAD_M, INV_DT, COLD_C = 15, 500, 4, -18      # entry thresholds
MAX_STORIES, MAX_PER_TYPE = 8, 3
PRESET = {"snow": "flyover", "models": "models", "inversion": "inversion", "cold": "flyover", "sun": "flyover"}


def _clamped(vals):
    """ICON's 0 °C height sticks to the model ground when the whole column is frozen: the same lowest value again and again.
    It is not a forecast of the 0 °C level, so those steps are ignored."""
    v = [x for x in vals if x is not None]
    lo = min(v, default=None)
    return lo if lo is not None and sum(x - lo < 3 for x in v) >= 3 else None


def stories_for(dest, name, country, tz, cond, div, vis, fc, now):
    z = zoneinfo.ZoneInfo(tz); times = [dt.datetime.fromisoformat(t) for t in vis["times"]]
    steps, end = fc["steps_h"], now + dt.timedelta(hours=WINDOW_H)
    win = [i for i, t in enumerate(times) if now < t <= end]
    if not win: return []
    iso = lambda i: times[i].isoformat()
    vote = [m["id"] for m in cond["models"] if m["status"] == "ok" and m.get("role") != "compare"]
    elev = {p["id"]: p["elev"] for p in fc["points"]}
    days = {d["date"]: d for d in cond["days"]}
    start = (times[win[0]] - dt.timedelta(hours=3)).isoformat()
    out = []

    def add(kind, score, at, **k):
        day = days.get(times[at].astimezone(z).date().isoformat()) or {}
        trust = (day.get("trust") or {}).get("score")
        out.append({"id": f"{now.astimezone(z).date().isoformat()}-{kind}-{dest}", "type": kind, "preset": PRESET[kind], "dest": dest, "name": name, "country": country,
                    "score": round(max(0, min(100, score)) * (1 if trust is None else .8 + .2 * trust / 100)), "trust": trust,
                    "from": start, "to": iso(win[-1]), "at": iso(at), **k,
                    "capture": f"/capture/{dest}?type={kind}", "page": f"/{dest}"})

    # 1. new snow, same medians as the site, plus what each model that covers the whole window says
    def snow(pid):
        s = [(div["points"].get(pid, {}).get("snowfall", {}).get(str(steps[i])) or {}).get("median") for i in win]
        return s if all(x is not None for x in s) else None
    s = snow("summit")
    if s and sum(s) >= SNOW_CM:
        per = {}
        for m in vote:
            v = [(fc["series"][m].get("summit", {}).get(str(steps[i])) or {}).get("snowfall") for i in win]
            if all(x is not None for x in v): per[m] = round(sum(v))
        mid = snow("mid")
        add("snow", 30 + .6 * sum(s), _daylight(win, times, z, key=lambda i: s[win.index(i)]), value=round(sum(s)), unit="cm", elev=elev.get("summit"),
            mid={"value": round(sum(mid)), "elev": elev.get("mid")} if mid else None,
            range=[min(per.values()), max(per.values())] if len(per) > 1 else None, models=per)

    # 2. models disagree on the 0 °C level, in daylight, where the relief can show it
    best = None; byfl = {m: a for m, a in vis["freezing_level"]["models"].items() if m in vote}; stuck = {m: _clamped(a) for m, a in byfl.items()}
    for i in win:
        if not 8 <= times[i].astimezone(z).hour <= 17: continue
        v = {m: round(a[i]) for m, a in byfl.items() if a[i] is not None and (stuck[m] is None or a[i] - stuck[m] >= 3)}
        if len(v) < 2 or max(v.values()) < (elev.get("valley") or 0) + 200 or max(v.values()) > (elev.get("summit") or 0): continue
        sp = max(v.values()) - min(v.values())
        if best is None or sp > best[0]: best = (sp, i, v)
    if best and best[0] >= FL_SPREAD_M:
        add("models", 35 + (best[0] - FL_SPREAD_M) / 20, best[1], value=best[0], unit="m", range=[min(best[2].values()), max(best[2].values())], models=best[2])

    # 3. warmer on the slopes than in the valley, 4. hard frost, 5. sunshine (so a quiet day still has something to show)
    first = lambda date, lo, hi: next((i for i in win if times[i].astimezone(z).date().isoformat() == date and lo <= times[i].astimezone(z).hour < hi), None)
    inv = cold = sun = None
    for date, d in days.items():
        for part, lo, hi in (("morning", 9, 12), ("afternoon", 12, 16)):
            p, i = (d.get("parts") or {}).get(part), first(date, lo, hi)
            if not p or i is None: continue
            tv, tm = p["t"].get("valley"), p["t"].get("mid")
            if tv is not None and tm is not None and tm - tv >= INV_DT and (inv is None or tm - tv > inv[0]): inv = (tm - tv, i, tv, tm, (p.get("low_cloud") or 0) >= 60)
            if part == "afternoon" and p.get("sky") == "clear" and sun is None and tm is not None: sun = (i, tm)
        i = first(date, 9, 13); t = d["bands"].get("valley", {}).get("t_min")
        if i is not None and t is not None and t <= COLD_C and (cold is None or t < cold[0]): cold = (t, i)
    if inv: add("inversion", 40 + 4 * inv[0], inv[1], value=round(inv[0]), unit="°C", valley=round(inv[2]), mid={"value": round(inv[3]), "elev": elev.get("mid")}, low_cloud=inv[4])
    if cold: add("cold", 40 + 3 * (COLD_C - cold[0]), cold[1], value=round(cold[0]), unit="°C", elev=elev.get("valley"))
    if sun: add("sun", 25, sun[0], value=round(sun[1]), unit="°C", elev=elev.get("mid"))
    return out


def _daylight(win, times, z, key):
    """Step to film: the daylight step with the largest value (a night frame is a dark blue block)."""
    d = [i for i in win if 9 <= times[i].astimezone(z).hour <= 15] or win
    return max(d, key=key)


def rank(stories):
    """Best first; one story per destination and at most MAX_PER_TYPE of a kind, so the day's list is never eight times the same post."""
    out, dests, kinds = [], set(), {}
    for s in sorted(stories, key=lambda s: (-s["score"], s["id"])):
        if s["dest"] in dests or kinds.get(s["type"], 0) >= MAX_PER_TYPE: continue
        out.append(s); dests.add(s["dest"]); kinds[s["type"]] = kinds.get(s["type"], 0) + 1
    return out[:MAX_STORIES]


def build(out_root=None, now=None):
    base = out_root or OUT; now = now or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    found, failed, used = [], {}, {}
    for cj in sorted(base.glob("*/latest/conditions.json")):
        dest = cj.parents[1].name
        try:
            rd = lambda f: json.loads((cj.parent / f).read_text(encoding="utf-8"))
            cond = rd("conditions.json"); made = dt.datetime.fromisoformat(cond["generated_at"])
            if now - made > dt.timedelta(hours=VALID_H): failed[dest] = "old forecast"; continue
            p = pack(dest)
            found += stories_for(dest, p["name"], p["country"], p["timezone"], cond, rd("divergence.json"), rd("visuals.json"), rd("forecast.json"), now)
            for m in cond["models"]:
                if m["status"] == "ok": used[m["id"]] = {"id": m["id"], "name": m["name"], "attribution": m["attribution"]}
        except Exception as e: failed[dest] = f"{type(e).__name__}: {e}"[:160]
    snow = sorted((s for s in found if s["type"] == "snow"), key=lambda s: -s["value"])[:5]
    doc = {"version": VERSION, "generated_at": now.isoformat(), "expires_at": (now + dt.timedelta(hours=VALID_H)).isoformat(), "stories": rank(found),
           "top_snow": [{k: s[k] for k in ("dest", "name", "value", "elev", "range", "from", "to")} for s in snow],
           "sources": list(used.values()), "skipped": failed}
    (base / "hub").mkdir(parents=True, exist_ok=True)
    (base / "hub" / "highlights.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"stories": len(doc["stories"]), "skipped": len(failed)}
