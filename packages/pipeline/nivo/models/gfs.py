"""NOAA GFS 0.25° (public domain) via the NOMADS grib filter, sub-region only (tiny files)."""
import datetime as dt, urllib.parse
from ..common import RAW, get, parallel
META = {"id": "gfs", "name": "GFS", "provider": "NOAA NCEP", "res_km": 25, "licence": "Public domain",
        "attribution": "Source: NOAA/NCEP Global Forecast System (public domain)", "max_step": 384, "run_every": 6, "delay_h": 5}
VARS = ["TMP", "APCP", "TCDC", "LCDC", "HGT", "UGRD", "VGRD", "PRMSL", "SNOD"]
ALPS = {"bottomlat": 43.0, "toplat": 49.0, "leftlon": 4.0, "rightlon": 12.5}   # Grenoble … Davos/St. Moritz, 1° margin
LEVS = ["2_m_above_ground", "surface", "entire_atmosphere", "low_cloud_layer", "0C_isotherm", "highest_tropospheric_freezing_level", "1000_mb", "925_mb", "850_mb", "700_mb", "600_mb", "500_mb", "mean_sea_level"]

def fetch(run: dt.datetime, steps, pts):
    lats = [p["lat"] for p in pts]; lons = [p["lon"] for p in pts]
    crop = {"toplat": max(lats) + 1, "bottomlat": min(lats) - 1, "leftlon": min(lons) - 1, "rightlon": max(lons) + 1}
    # One shared Alps crop for every destination inside it: downloaded once per run (~130 small files), then reused from the
    # cache. A per-destination crop costs ~4 min of NOMADS requests per destination. Outside the Alps: its own crop.
    if ALPS["bottomlat"] <= crop["bottomlat"] and crop["toplat"] <= ALPS["toplat"] and ALPS["leftlon"] <= crop["leftlon"] and crop["rightlon"] <= ALPS["rightlon"]:
        crop = ALPS
    q0 = {"dir": f"/gfs.{run:%Y%m%d}/{run:%H}/atmos", "subregion": "", **crop}
    # the cache is keyed by the crop, so a destination never reuses a crop that does not cover it
    box = "{bottomlat:.2f}_{toplat:.2f}_{leftlon:.2f}_{rightlon:.2f}".format(**crop)
    def one(s):
        q = dict(q0, file=f"gfs.t{run:%H}z.pgrb2.0p25.f{s:03d}", **{f"var_{v}": "on" for v in VARS}, **{f"lev_{l}": "on" for l in LEVS})
        return get("https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl?" + urllib.parse.urlencode(q), RAW / "gfs" / run.strftime("%Y%m%d%H") / box / f"v3_f{s:03d}.grib2")
    return [p for p in parallel(one, [s for s in steps if s <= META["max_step"]], 3) if p]
