"""Deterministic derivations (documented on /methodology, version DERIVE_VERSION). Never invents values: missing in -> None out."""
import math
DERIVE_VERSION = "0.1"
SNOW_LINE_BELOW_FL_M = 300      # derived snow line = freezing level - 300 m when the model has no native snow line (methodology v0.1)
SNOW_RATIO_CM_PER_MM = 1.0      # 10:1 snow-to-liquid ratio (methodology v0.1)
GROUND_SNOW_MIN_CM = 5          # "snow on the ground" = model snow depth >= 5 cm (thin cover is patchy)

def profile_value_at(height, prof):
    """Linear interpolation of a quantity in height. prof = [(height_m, value)], any order. None outside the profile."""
    pr = sorted((h, v) for h, v in prof if h is not None and v is not None)
    for (h0, v0), (h1, v1) in zip(pr, pr[1:]):
        if h0 <= height <= h1: return v0 + (v1 - v0) * (height - h0) / (h1 - h0)
    return None

def freezing_level(prof_t):
    """Highest height where T crosses 0 °C (profile of (height_m, T_C)). None if the whole profile is below 0 or above 0."""
    pr = sorted((h, t) for h, t in prof_t if h is not None and t is not None)
    best = None
    for (h0, t0), (h1, t1) in zip(pr, pr[1:]):
        if (t0 >= 0 > t1) or (t0 > 0 >= t1): best = h0 + (h1 - h0) * t0 / (t0 - t1)
    return best

def wind(u, v):
    if u is None or v is None: return None, None
    return math.hypot(u, v) * 3.6, (math.degrees(math.atan2(-u, -v)) + 360) % 360   # km/h, direction the wind comes FROM

def snowfall_cm(precip_mm, snow_line, elev):
    """New snow at `elev`: full above snow line + 100 m, none below snow line - 100 m, linear in between."""
    if precip_mm is None or snow_line is None or elev is None: return None
    frac = min(max((elev - (snow_line - 100)) / 200, 0), 1)
    return round(precip_mm * frac * SNOW_RATIO_CM_PER_MM, 2)

def ground_snow_line(bands):
    """Snow line ON THE GROUND (limite d'enneigement): lowest altitude with snow lying, from model snow depth at the
    forecast points. bands = [(elev_m, depth_cm)]. Not the rain/snow limit (that is where precipitation turns to snow).
    Linear in depth between the highest snow-free point and the lowest snowy point above it.
    Returns (line_m, state): state "below" = snow down to the lowest point, "above" = no snow even at the highest point."""
    pr = sorted((e, d) for e, d in bands if e is not None and d is not None)
    if not pr: return None, None
    if pr[0][1] >= GROUND_SNOW_MIN_CM: return pr[0][0], "below"
    for k, ((e0, d0), (e1, d1)) in enumerate(zip(pr, pr[1:])):
        if d0 < GROUND_SNOW_MIN_CM <= d1:
            # snow depth grows roughly linearly with altitude above the snow line: when a higher snowy point exists, extend
            # that depth gradient down (a snow-free point only says "the line is above me"); else interpolate linearly
            if k + 2 < len(pr) and pr[k + 2][1] > d1:
                e2, d2 = pr[k + 2]; g = (d2 - d1) / (e2 - e1)
                return round(min(e1, max(e0, e1 - (d1 - GROUND_SNOW_MIN_CM) / g))), "between"
            return round(e0 + (e1 - e0) * (GROUND_SNOW_MIN_CM - d0) / (d1 - d0)), "between"
    return pr[-1][0], "above"
