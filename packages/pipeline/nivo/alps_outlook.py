"""Snow day by day for the next two weeks over the whole Alps: what ALL members of two ensembles say, never one run.
Days 1 to 5: MeteoSwiss ICON-CH2-EPS (2.1 km, 21 members) where it covers the whole day, then ECMWF ENS (9 km, 51 members) to its end (15 days).
Two weeks is the honest limit: later than that, snow amounts from any model are no better than the average for the season.

data/alps-outlook/   days are 00-24 UTC (01-25 h Swiss time), PNGs carry numbers like alps.py, same bbox and Web Mercator rows
  p-DD.png   R, G, B = share of members with at least 5 / 10 / 30 cm of fresh snow in the day: byte / 255
  d-DD.png   R, G, B = 10th, 50th, 90th percentile of the snow of the day (cm):                   (byte / 255)^2 * scale.day
  c-DD.png   R, G, B = the same percentiles of the snow since the first day (cm):                (byte / 255)^2 * scale.sum
  outlook.json  days [{date, model, p, d, c}], runs, scales. Fresh snow at 1 mm water = 1 cm, like the map."""
import datetime as dt, json, os, shutil, sys
import numpy as np
from .alps import BBOX, grid, sample, weights
from .maps import write_rgb

W, LIMITS, Q = 300, (5, 10, 30), (10, 50, 90)
SCALE = {"day": 100.0, "sum": 300.0}
N = 51                                                                  # members of the combined ensemble
DAY = dt.timedelta(days=1)

def pack(v, scale, n=128): return np.round(np.round(np.sqrt(np.clip(v, 0, scale) / scale) * n) / n * 255).astype(np.uint8)

def plan(now, ch2, ens):
    """[(day start, 'ch2' | 'ens', first step, last step)] from today; a day no run covers from its start is left out."""
    d = now.replace(hour=0, minute=0, second=0, microsecond=0); out = []
    for k in range(16):
        a = d + k * DAY
        for name, run, last in (("ch2", ch2, 120), ("ens", ens, 360)):
            if run is None: continue
            s0 = int((a - run).total_seconds() // 3600)
            if s0 >= 0 and s0 + 24 <= last: out.append((a, name, s0, s0 + 24)); break
    return out

def combine(days):
    """Snow per day and member (each day an array (members, y, x), 21 or 51 of them) -> daily and running percentiles and chances.
    The two ensembles are independent: for the running total every ECMWF member continues one of the ICON members."""
    total = 0
    for v in days:
        total = total + v[np.arange(N) % len(v)]
        yield np.array([(v >= lim - .05).mean(axis=0) for lim in LIMITS]), np.percentile(v, Q, axis=0), np.percentile(total, Q, axis=0)

def load(now):
    """(plan, {name: meta}, function day -> (members, y, x))"""
    from .models import ecmwf_alps, icon_ch2
    lat, lon = grid(W); runs = {}
    for name, f in (("ch2", icon_ch2.latest), ("ens", lambda n: ecmwf_alps.latest("enfo", 360, n))):
        try: runs[name] = f(now)
        except Exception as e: print(f"alps outlook {name} failed: {str(e)[:160]}", file=sys.stderr)
    acc = {}
    def fetch(name, days):
        steps = sorted({s for _, n, a, b in days if n == name for s in (a, b)} - {0})
        if name == "ch2":
            wts = weights(*icon_ch2.coords(), lat, lon)
            members = icon_ch2.accumulated(runs["ch2"], steps, True, ("SNOW_GSP",)); control = icon_ch2.accumulated(runs["ch2"], steps, False, ("SNOW_GSP",))
            if set(members) & set(control) != set(steps): raise RuntimeError("steps missing")
            return {s: np.array([sample(x, wts, lat.shape) for x in (control[s][0], *members[s][0])]) for s in steps}
        return {s: ecmwf_alps.bilinear(f, lat, lon) for s, f in ecmwf_alps.snow_members(runs["ens"], steps, BBOX).items()}
    days = plan(now, runs.get("ch2"), runs.get("ens"))
    for name in ("ch2", "ens"):
        if name not in {d[1] for d in days}: continue
        try: acc[name] = fetch(name, days)
        except Exception as e:
            print(f"alps outlook {name} failed: {str(e)[:160]}", file=sys.stderr); runs.pop(name)
            days = plan(now, runs.get("ch2"), runs.get("ens"))          # the other ensemble takes these days over
    meta = {"ch2": icon_ch2.META, "ens": ecmwf_alps.META}
    return days, {k: {**{x: meta[k][x] for x in ("name", "res_km", "members", "attribution")}, "run": r.isoformat()} for k, r in runs.items()}, \
        lambda d: np.clip(acc[d[1]][d[3]] - (acc[d[1]][d[2]] if d[2] else 0), 0, None)

def render(out_root, now=None, source=load):
    """Writes out_root/alps-outlook/ (built aside, then swapped in). Returns a short summary."""
    days, runs, snow = source(now or dt.datetime.now(dt.timezone.utc))
    gap = next((i for i in range(1, len(days)) if days[i][0] - days[i - 1][0] != DAY), None)
    days = days[:gap]                                                   # a running total cannot jump over a day
    if len(days) < 5: raise RuntimeError(f"only {len(days)} days")
    tmp, out = out_root / ".alps-outlook.new", out_root / "alps-outlook"; shutil.rmtree(tmp, ignore_errors=True); tmp.mkdir(parents=True)
    rows, size, shape = [], 0, None
    for k, (d, (p, day, tot)) in enumerate(zip(days, combine(snow(x) for x in days))):
        f = {"p": np.round(p * 255).astype(np.uint8), "d": pack(day, SCALE["day"]), "c": pack(tot, SCALE["sum"])}; row = {"date": d[0].date().isoformat(), "model": d[1]}
        for key, px in f.items(): row[key] = f"{key}-{k:02d}.png"; write_rgb(tmp / row[key], np.moveaxis(px, 0, -1)); size += (tmp / row[key]).stat().st_size
        rows.append(row); shape = p.shape
    (tmp / "outlook.json").write_text(json.dumps({"made": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat(), "bbox": BBOX, "px": [shape[2], shape[1]], "limits": LIMITS,
        "percentiles": Q, "scale": SCALE, "models": {k: v for k, v in runs.items() if k in {r["model"] for r in rows}}, "days": rows}, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(out, ignore_errors=True); os.replace(tmp, out)
    return f"{len(rows)} days ({sum(r['model'] == 'ch2' for r in rows)} at 2 km), {round(size / 1024)} KB"
