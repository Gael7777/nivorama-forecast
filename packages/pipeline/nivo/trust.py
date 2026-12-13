"""Trust score per day (0–100), fully explained on the page. Three measured ingredients, no guess:
  agreement (60 %): how close the models are (shrunk toward 0.6 when only 2 or 3 models cover the day). Freezing level: median spread ≤150 m → 1, ≥800 m → 0 (linear);
                    new snow up high: range between models 0 cm → 1, ≥10 cm → 0. Weighted 0.7 / 0.3.
  track record (25 %): verified temperature error of these models here (next-24 h MAE vs ground stations, best estimator):
                    ≤1 °C → 1, ≥5 °C → 0.2. Fewer than 200 checks → 0.6 and flagged "learning".
  lead time (15 %): today 1.0, then −0.15 per day (floor 0.4) — forecasts get less precise further out.
Level: ≥75 high, 50–74 fair, <50 low."""

def _lin(x, good, bad, lo=0.0):
    if x is None: return None
    return round(max(lo, min(1.0, 1 - (x - good) / (bad - good) * (1 - lo))), 3)

def skill(scores, models):
    if not scores: return None, 0
    num = den = 0
    for m in models:
        e = (scores.get("summary_t") or {}).get(m) or {}
        best = min((v for v in e.values() if v.get("n")), key=lambda v: v["mae"], default=None)
        if best: num += best["mae"] * best["n"]; den += best["n"]
    return (round(num / den, 2) if den else None), den

def score(days, models, scores):
    mae, n = skill(scores, models)
    K = _lin(mae, 1.0, 5.0, lo=0.2) if mae is not None and n >= 200 else 0.6
    for i, d in enumerate(days):
        fl = _lin((d.get("freezing_level") or {}).get("spread_median"), 150, 800)
        sn = [v for v in ((d.get("by_model") or {}).get("snow_summit_cm") or {}).values() if v is not None]
        snA = _lin(max(sn) - min(sn), 0, 10) if len(sn) > 1 else None
        parts = [(x, w) for x, w in ((fl, .7), (snA, .3)) if x is not None]
        A = round(sum(x * w for x, w in parts) / sum(w for _, w in parts), 3) if parts else None
        L = max(0.4, round(1 - 0.15 * i, 2))
        # models that actually cover this day (ICON-D2 stops at 48 h; a run can miss a model)
        nm = max((len([v for k, v in (x or {}).items() if v is not None and k in models]) for x in (d.get("by_model") or {}).values()), default=len(models))
        if A is None or len(models) < 2 or nm < 2:
            d["trust"] = {"score": None, "reason": "single-model"}; continue
        # two models agreeing is weak evidence (they can share the same error): pull agreement toward neutral 0.6
        A = round(0.6 + (A - 0.6) * {2: 0.6, 3: 0.85}.get(nm, 1.0), 3)
        s = round(100 * (0.6 * A + 0.25 * K + 0.15 * L))
        d["trust"] = {"score": s, "level": "high" if s >= 75 else "fair" if s >= 50 else "low",
                      "parts": {"agreement": A, "track_record": K, "lead": L}, "mae_c": mae, "checks": n, "learning": n < 200, "models": nm}
    return days
