"""GRIB -> raw point values. Model-agnostic: nearest grid cell per point via eccodes, keyed by (shortName, typeOfLevel, level)."""
import collections, eccodes as ec

def extract(files, pts):
    """Returns {point_id: {(short, levtype, level): {end_step: value}}} and accumulations {(pid, key): [(start, end, value)]}."""
    inst = collections.defaultdict(lambda: collections.defaultdict(dict)); acc = collections.defaultdict(list)
    idx_cache = {}                                   # grid geometry -> nearest-cell index per point (search once, then read by index)
    for f in files:
        with open(f, "rb") as fh:
            while (g := ec.codes_grib_new_from_file(fh)) is not None:
                try:
                    key = (ec.codes_get(g, "shortName"), ec.codes_get(g, "typeOfLevel"), ec.codes_get(g, "level"))
                    st = ec.codes_get(g, "stepType")
                    ec.codes_set(g, "stepUnits", "m")                     # ICON-D2 mixes 15-min sub-steps: read minutes
                    m0, m1 = ec.codes_get(g, "startStep", ktype=int), ec.codes_get(g, "endStep", ktype=int)
                    if m0 % 60 or m1 % 60: continue                       # keep whole hours only
                    s0, s1 = m0 // 60, m1 // 60
                    miss = ec.codes_get(g, "missingValue")
                    geo = tuple(ec.codes_get(g, k) for k in ("gridType", "Ni", "Nj", "latitudeOfFirstGridPointInDegrees", "longitudeOfFirstGridPointInDegrees", "iDirectionIncrementInDegrees"))
                    if geo not in idx_cache:
                        idx_cache[geo] = [ec.codes_grib_find_nearest(g, p["lat"], p["lon"])[0]["index"] for p in pts]
                    vals = ec.codes_get_double_elements(g, "values", idx_cache[geo])
                    for p, v in zip(pts, vals):
                        v = None if v == miss or v >= 9.9e20 else float(v)
                        if st == "accum": acc[(p["id"], key)].append((s0, s1, v))
                        elif st == "instant": inst[p["id"]][key][s1] = v
                finally:
                    ec.codes_release(g)
    return inst, acc

def deaccumulate(rows, steps):
    """Accumulations with any bucket pattern (GFS 0-3/0-6 resets, IFS/ICON from 0) -> amount per interval ending at each step."""
    cum = {0: 0.0}
    for s0, s1, v in sorted(rows, key=lambda r: (r[1], r[0])):
        if v is None: continue
        if s0 == 0: cum[s1] = v
        elif s0 in cum: cum[s1] = cum[s0] + v
    out, prev = {}, 0
    for s in steps:
        if s == 0: continue
        out[s] = round(max(cum[s] - cum[prev], 0.0), 3) if s in cum and prev in cum else None
        prev = s
    return out
