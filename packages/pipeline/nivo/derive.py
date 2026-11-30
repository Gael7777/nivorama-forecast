"""Deterministic derivations (documented on /methodology, version DERIVE_VERSION). Never invents values: missing in -> None out."""
import math
DERIVE_VERSION = "0.1"
SNOW_LINE_BELOW_FL_M = 300      # derived snow line = freezing level - 300 m when the model has no native snow line (methodology v0.1)
SNOW_RATIO_CM_PER_MM = 1.0      # 10:1 snow-to-liquid ratio (methodology v0.1)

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
