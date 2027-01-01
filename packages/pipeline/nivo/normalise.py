"""Per-model mapping from GRIB keys to canonical variables (config/variables.yaml), per point and step."""
from .extract import deaccumulate
from .derive import below_ground, freezing_level, isotherm_level, profile_value_at, wind, snowfall_cm, SNOW_LINE_BELOW_FL_M
G = 9.80665
K = lambda x: None if x is None else x - 273.15

def _get(d, key, s): return d.get(key, {}).get(s)

def normalise(model_id, inst, acc, pts, steps):
    out = {}
    for p in pts:
        d = inst.get(p["id"], {}); series = {}
        precip = deaccumulate(acc.get((p["id"], ("tp", "surface", 0)), []), steps)
        scale_tp = 1000.0 if model_id == "ecmwf-ifs" else 1.0          # IFS tp in m, others kg m-2 (= mm)
        for s in steps:
            row = {}
            row["t2m"] = K(_get(d, ("2t", "heightAboveGround", 2), s))
            levels = [1000, 950, 925, 850, 700, 600, 500]
            prof_t = []
            for L in levels:
                t = K(_get(d, ("t", "isobaricInhPa", L), s))
                h = _get(d, ("gh", "isobaricInhPa", L), s)
                if h is None and _get(d, ("z", "isobaricInhPa", L), s) is not None: h = _get(d, ("z", "isobaricInhPa", L), s) / G
                if model_id == "icon-d2" and h is None and _get(d, ("FI", "isobaricInhPa", L), s) is not None: h = _get(d, ("FI", "isobaricInhPa", L), s) / G
                if t is not None and h is not None: prof_t.append((h, t))
            if model_id == "icon-d2":
                fl = _get(d, ("HZEROCL", "unknown", 0), s); sl = _get(d, ("SNOWLMT", "unknown", 0), s); sl_src = "native"
                if below_ground(fl, row["t2m"], prof_t): fl, sl, sl_src = freezing_level(prof_t), None, "derived"
                row["total_cloud"] = _get(d, ("CLCT", "surface", 0), s); row["low_cloud"] = _get(d, ("CLCL", "unknown", 800), s)
                row["mslp"] = _get(d, ("prmsl", "meanSea", 0), s); row["snow_depth"] = _get(d, ("sde", "surface", 0), s)
            elif model_id == "gfs":
                # highest freezing level (same definition as ICON HZEROCL and our IFS derivation); the 0C_isotherm field is the LOWEST
                # crossing and drops to the valley floor under inversions -> kept separately as an inversion hint
                fl = _get(d, ("gh", "highestTroposphericFreezing", 0), s); sl, sl_src = None, "derived"
                row["freezing_level_lowest"] = _get(d, ("gh", "isothermZero", 0), s)
                row["total_cloud"] = _get(d, ("tcc", "atmosphere", 0), s); row["low_cloud"] = _get(d, ("lcc", "lowCloudLayer", 0), s)
                row["mslp"] = _get(d, ("prmsl", "meanSea", 0), s); row["snow_depth"] = _get(d, ("sde", "surface", 0), s)
            else:  # ecmwf-ifs, ecmwf-aifs (same ECMWF open-data encoding, except cloud cover)
                fl = freezing_level(prof_t); sl, sl_src = None, "derived"
                row["total_cloud"] = _get(d, ("tcc", "entireAtmosphere", 0), s)
                row["low_cloud"] = _get(d, ("lcc", "surface", 0), s)
                if row["low_cloud"] is None: row["low_cloud"] = _get(d, ("lcc", "lowCloudLayer", 0), s)   # AIFS
                row["mslp"] = _get(d, ("msl", "meanSea", 0), s); row["snow_depth"] = None   # IFS open-data sd is water equivalent: not shown
                if model_id == "ecmwf-ifs":                                # IFS open data: cloud cover as 0–1 fraction (AIFS: already %)
                    for c in ("total_cloud", "low_cloud"):
                        if row[c] is not None and row[c] <= 1.0: row[c] *= 100
            if row["mslp"] is not None: row["mslp"] /= 100.0
            if row["snow_depth"] is not None: row["snow_depth"] *= 100.0
            row["freezing_level"] = fl
            row["isotherm_m10"] = isotherm_level(prof_t, -10.0)
            row["snow_line"] = sl if sl is not None else (max(0.0, fl - SNOW_LINE_BELOW_FL_M) if fl is not None else None)
            row["snow_line_source"] = sl_src if sl is not None else "derived"
            row["t_at_elev"] = profile_value_at(p["elev"], prof_t) if p["elev"] else None   # free-atmosphere T at the point altitude
            if p["id"] == "valley": row["t_profile"] = [[round(h), round(t, 1)] for h, t in sorted(prof_t)] or None   # vertical column for the cross-section
            for L in (850, 700, 600, 500):
                ws, wd = wind(_get(d, ("u", "isobaricInhPa", L), s), _get(d, ("v", "isobaricInhPa", L), s))
                if L == 700 or ws is not None:
                    row[f"wind_speed_{L}"], row[f"wind_dir_{L}"] = ws, wd
            row["precip"] = None if s == 0 or precip.get(s) is None else round(precip[s] * scale_tp, 2)
            row["snowfall"] = snowfall_cm(row["precip"], row["snow_line"], p["elev"], t_c=row["t_at_elev"])
            series[s] = {k: (round(v, 2) if isinstance(v, float) else v) for k, v in row.items()}
        out[p["id"]] = series
    return out
