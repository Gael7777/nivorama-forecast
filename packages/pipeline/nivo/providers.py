"""Provider registry — the single place that knows which data sources exist, what they cover and what they deliver.
A destination pack can pin providers (`providers:` block); otherwise every provider whose coverage contains the destination
is selected automatically. Adding a provider = one module + one line here. Kinds: model, observations, avalanche, terrain."""
from .models import icon_d2, ecmwf_ifs, ecmwf_aifs, gfs

MODEL = {m.META["id"]: m for m in (icon_d2, ecmwf_ifs, ecmwf_aifs, gfs)}
# Shown and verified, but not in the median: the AI model until its track record here is measured (then move it out of here).
COMPARE_ONLY = {"ecmwf-aifs"}
COVERAGE = {   # lon_min, lat_min, lon_max, lat_max ; None = global
    "icon-d2": (-3.94, 43.18, 20.34, 58.08), "ecmwf-ifs": None, "ecmwf-aifs": None, "gfs": None,
}
OBSERVATIONS = {"meteofrance-hor": {"countries": ["FR"], "licence": "Licence Ouverte v2.0", "status": "active"},
                "slf-imis": {"countries": ["CH"], "licence": "CC BY 4.0", "status": "active"},
                "meteoswiss-smn": {"countries": ["CH"], "licence": "CC BY 4.0", "status": "active"}}
AVALANCHE = {"meteofrance-bra": {"countries": ["FR"], "licence": "Licence Ouverte v2.0"},
             "slf": {"countries": ["CH"], "licence": "CC BY 4.0"}}
TERRAIN = {"FR": {"dem": ["ign-rgealti", "swissaltiregio", "copernicus-glo30"], "ortho": ["ign-ortho", "swissimage"]},
           "CH": {"dem": ["swissaltiregio", "copernicus-glo30"], "ortho": ["swissimage"]},
           "IT": {"dem": ["swissaltiregio", "copernicus-glo30"], "ortho": []},
           "*":  {"dem": ["copernicus-glo30"], "ortho": []}}

def _inside(bbox, lon, lat): return bbox is None or (bbox[0] <= lon <= bbox[2] and bbox[1] <= lat <= bbox[3])

def select(pack):
    """Resolve providers for a pack: explicit pins win, else auto by coverage. Returns {kind: [ids]}."""
    pin = pack.get("providers", {}); c = pack["terrain"]["center"]
    return {
        "model": pin.get("models") or [k for k in MODEL if _inside(COVERAGE.get(k), c["lon"], c["lat"])],
        "observations": pin.get("observations") or sorted({s["provider"] for s in pack.get("observation_stations", [])} & set(OBSERVATIONS)),
        "avalanche": [pack["avalanche"]["provider"]] if pack.get("avalanche") else [],
    }

def capabilities(pack, meta, conditions, scores):
    """What this destination can show right now — the site renders sections from this, never from assumptions."""
    ok = [m["id"] for m in meta if m["status"] == "ok"]
    av = (conditions or {}).get("avalanche") or {}
    return {"models_ok": ok, "models_missing": [m["id"] for m in meta if m["status"] != "ok"],
            "multi_model": len(ok) >= 2, "observations": bool((conditions or {}).get("observed")),
            "verification": (scores or {}).get("status"), "avalanche": av.get("status"), "avalanche_provider": av.get("provider"),
            "snowpack": bool(av.get("snowpack")), "phenomena": len(pack.get("phenomena", [])),
            "terrain": pack["terrain"]["dem_sources"]}
