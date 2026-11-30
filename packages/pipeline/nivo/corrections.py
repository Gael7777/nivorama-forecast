"""Apply what verification learned (data/<dest>/verification/scores.json) to the live forecast.
For each model × band point mapped to a verification station (forecast_points[].verify_station):
  1. estimator: the one with the lower MAE for that model/station/lead (needs n ≥ MIN_PAIRS); default t_at_elev, else t2m
     (default justified by our own scores: 1.1 °C vs 4.5 °C MAE for GFS over 8 stations, 23 Nov 2026),
     except valley points on grids ≤ 3 km (ICON-D2), whose own 2 m value resolves the cold pool
  2. bias: subtract the measured mean error for that model/station/estimator/lead when n ≥ MIN_PAIRS
Writes row["t_best"] and row["t_best_info"] = {estimator, bias_removed, n}. Nothing is invented: no data -> no correction."""
import json
from .common import OUT
from .verify import MIN_PAIRS, LEADS

def load(dest):
    f = OUT / dest / "verification" / "scores.json"
    if not f.exists(): return {}
    idx = {}
    for r in json.loads(f.read_text(encoding="utf-8"))["table"]:
        if r["var"] == "t": idx[(r["model"], r["station"], r["estimator"], r["lead"])] = r
    return idx

def apply(dest, pack, series, res_km=None):
    res_km = res_km or {}
    idx = load(dest); vmap = {fp["id"]: fp.get("verify_station") for fp in pack["forecast_points"]}
    vmap_band = {fp["id"]: fp["band"] for fp in pack["forecast_points"]}
    stats = {"corrected": 0, "estimator_only": 0}
    for m, by_pt in series.items():
        for pid, ser in by_pt.items():
            st = vmap.get(pid)
            if pid not in vmap: continue
            for s, row in ser.items():
                lead = next((f"{a}-{b}h" for a, b in LEADS if a <= int(s) < b), None)
                cands = [e for e in ("t_at_elev", "t2m") if row.get(e) is not None]
                if not cands: row["t_best"] = None; continue
                scored = [idx.get((m, st, e, lead)) for e in cands] if st and lead else [None] * len(cands)
                good = [(sc["mae"], e, sc) for e, sc in zip(cands, scored) if sc and sc["n"] >= MIN_PAIRS]
                if good:
                    _, e, sc = min(good); row["t_best"] = round(row[e] - sc["bias"], 2)
                    row["t_best_info"] = {"estimator": e, "bias_removed": sc["bias"], "n": sc["n"], "station": st}; stats["corrected"] += 1
                else:
                    # no history yet: a fine grid (≤ 3 km) resolves the valley floor -> its own 2 m value; coarse grids -> free-air profile
                    valley = vmap_band.get(pid) == "valley"
                    if valley and res_km.get(m, 99) > 3:
                        # unverified coarse grid at a valley floor: own 2 m sits on smoothed terrain (too cold/warm), free air misses the
                        # cold pool (too warm in inversions) -> no vote until verification has scored it here
                        row["t_best"] = None; row["t_best_info"] = {"estimator": None, "excluded": "coarse-unverified-valley"}; stats["excluded"] = stats.get("excluded", 0) + 1
                        continue
                    pref = "t2m" if valley else "t_at_elev"
                    e = pref if row.get(pref) is not None else cands[0]; row["t_best"] = row[e]; row["t_best_info"] = {"estimator": e, "bias_removed": 0, "n": 0}; stats["estimator_only"] += 1
    return stats
