"""Cross-section layers from the registry config/cross_section.yaml (see its header for the kinds).
Pure aggregation of model output at the valley column: median across models per step; never fills gaps (None stays None)."""
import math, statistics, pathlib, yaml
from .derive import profile_value_at
ROOT = pathlib.Path(__file__).resolve().parents[3]

def _med(xs):
    xs = [x for x in xs if x is not None]; return round(statistics.median(xs), 1) if xs else None

def _circ(degs):
    degs = [d for d in degs if d is not None]
    if not degs: return None
    s, c = sum(math.sin(math.radians(d)) for d in degs), sum(math.cos(math.radians(d)) for d in degs)
    return round((math.degrees(math.atan2(s, c)) + 360) % 360)

def build(aligned, models, steps, point="valley"):
    reg = yaml.safe_load((ROOT / "config" / "cross_section.yaml").read_text(encoding="utf-8"))
    a = reg["alts"]; alts = list(range(a["from"], a["to"] + 1, a["step"]))
    row = lambda m, s: aligned[m].get(point, {}).get(s, {})
    out = {"version": "layers-v1", "point": point, "alts": alts, "items": []}
    for L in reg["layers"]:
        it = {k: v for k, v in L.items() if k != "var"}; k = L["kind"]
        if k == "level":
            it["median"] = [_med([row(m, s).get(L["var"]) for m in models]) for s in steps]
            if L.get("per_model"): it["models"] = {m: [row(m, s).get(L["var"]) for s in steps] for m in models}
        elif k == "field":
            it["values"] = [[_med([profile_value_at(z, row(m, s).get(L["var"]) or []) for m in models]) for z in alts] for s in steps]
            it["models_used"] = [m for m in models if any(row(m, s).get(L["var"]) for s in steps)]
        elif k == "cover":
            it["series"] = {v: [_med([row(m, s).get(v) for m in models]) for s in steps] for v in L["var"]}
        elif k == "precip":
            it["amount"] = [_med([row(m, s).get(L["var"]) for m in models]) for s in steps]
            it["snow_line"] = [_med([row(m, s).get(L["snow_var"]) for m in models]) for s in steps]
        elif k == "wind":
            sp, dr = L["var"]
            it["speed"] = [_med([row(m, s).get(sp) for m in models]) for s in steps]
            it["dir"] = [_circ([row(m, s).get(dr) for m in models]) for s in steps]
            if L.get("per_model"): it["models"] = {m: {"speed": [row(m, s).get(sp) for s in steps], "dir": [row(m, s).get(dr) for s in steps]} for m in models}
        else:
            raise ValueError(f"unknown layer kind {k} ({L['id']})")
        if any(x is not None for x in (it.get("median") or it.get("amount") or it.get("speed") or [v for r in it.get("values", []) for v in r] or [v for ser in it.get("series", {}).values() for v in ser])):
            out["items"].append(it)
    return out
