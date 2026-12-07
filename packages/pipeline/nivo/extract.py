"""GRIB -> raw point values. Model-agnostic: nearest grid cell per point via eccodes, keyed by (shortName, typeOfLevel, level)."""
import collections, math, eccodes as ec

# Unstructured (icosahedral) grids carry no coordinates: the model adapter registers the cell centres (degrees) per grid size
# (ICON-D2 open data since late 2026: CLAT/CLON files). Nearest cell = smallest great-circle distance, searched once per grid.
UNSTRUCTURED = {}          # numberOfValues -> (lats, lons)

def register_grid(lats, lons):
    UNSTRUCTURED[len(lats)] = (lats, lons)

def _nearest_unstructured(n, pts):
    if n not in UNSTRUCTURED: raise RuntimeError(f"unstructured grid with {n} cells and no registered coordinates")
    import numpy as np
    la, lo = (np.radians(np.asarray(a, dtype=float)) for a in UNSTRUCTURED[n]); out = []
    for p in pts:
        y, x = math.radians(p["lat"]), math.radians(p["lon"])
        d = np.sin((la - y) / 2) ** 2 + math.cos(y) * np.cos(la) * np.sin((lo - x) / 2) ** 2
        out.append(int(np.argmin(d)))
    return out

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
                    if ec.codes_get(g, "gridType") == "unstructured_grid":
                        geo = ("unstructured", ec.codes_get(g, "numberOfDataPoints"))   # numberOfValues excludes bitmap-masked cells
                        if geo not in idx_cache: idx_cache[geo] = _nearest_unstructured(geo[1], pts)
                    else:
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
