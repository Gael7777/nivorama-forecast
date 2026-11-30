"""`nivo new <id> --name "Les Arcs" --lat 45.57 --lon 6.83` — scaffold a destination pack from coordinates alone.

Auto-discovers, per country (providers.py):
  terrain sources · avalanche bulletin (FR: massif by point-in-polygon on Météo-France massif outlines; CH: SLF region by name)
  ground stations (FR: Météo-France hourly stations within 15 km with temperature; CH: SLF IMIS within 15 km)
  forecast points (valley = the town; summit = highest ground within 6 km; mid = ground closest to the mid altitude) from GLO-30
Writes destinations/<id>/destination.yaml + phenomena.yaml (generic rules), everything `status: draft` for human review.
Never invents an official height: auto summits are `kind: point` until a human adds the surveyed value."""
import json, math, gzip, csv, io, urllib.request, urllib.parse, yaml
import numpy as np, rasterio
from rasterio.windows import from_bounds
from .common import ROOT, RAW, UA, get
from .providers import TERRAIN

MASSIFS = "https://static.data.gouv.fr/resources/archive-des-bulletins-avalanches/20260805-132200/donnees-expertisees-metadata-massifs-20240215.geojson"

def _json(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r: return json.load(r)

def _km(a, b, c, d): return 6371 * math.hypot(math.radians(c - a) * math.cos(math.radians((b + d) / 2)), math.radians(d - b))

def _in_poly(lon, lat, ring):
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < x1 + (lat - y1) * (x2 - x1) / (y2 - y1): inside = not inside
    return inside

def country_of(lat, lon):
    try:
        c = _json(f"https://geo.api.gouv.fr/communes?lat={lat}&lon={lon}&fields=nom,codeDepartement")
        if c: return "FR", c[0]["codeDepartement"], c[0]["nom"]
    except Exception: pass
    if 45.8 <= lat <= 47.85 and 5.9 <= lon <= 10.5: return "CH", None, None    # coarse; VERIFY for border towns
    return "*", None, None

def massif_of(lat, lon):
    for f in _json(MASSIFS)["features"]:
        polys = f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon" else [f["geometry"]["coordinates"]]
        if any(_in_poly(lon, lat, [tuple(p) for p in poly[0]]) for poly in polys): return f["properties"]["title"]
    return None

def slf_region(name):
    data = _json("https://aws.slf.ch/api/bulletin/caaml/en/json")
    for b in data["bulletins"]:
        for r in b["regions"]:
            if name.lower().split()[0] in r["name"].lower(): return r["regionID"], r["name"]
    return None, None

def mf_stations(dept, lat, lon, radius_km=15):
    url = next(x["url"] for x in _json("https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-horaires/")["resources"] if f"H_{dept}_latest" in x["url"])
    p = get(url, RAW / "obs" / url.rsplit("/", 1)[-1]); seen = {}
    f = csv.reader(io.TextIOWrapper(gzip.open(p), "utf-8"), delimiter=";"); h = next(f); ix = {k: i for i, k in enumerate(h)}
    for r in f:
        c = r[ix["NUM_POSTE"]]
        if c not in seen: seen[c] = {"name": r[ix["NOM_USUEL"]].title(), "elev": int(float(r[ix["ALTI"]])), "lat": float(r[ix["LAT"]]), "lon": float(r[ix["LON"]]), "t": 0}
        if r[ix["T"]].strip(): seen[c]["t"] += 1
    out = [{"id": f"mf-{c}", "provider": "meteofrance-hor", "code": c, "dept": dept, **{k: v[k] for k in ("name", "elev")}, "lat": round(v["lat"], 4), "lon": round(v["lon"], 4)}
           for c, v in seen.items() if v["t"] > 1000 and _km(lon, lat, v["lon"], v["lat"]) <= radius_km]
    return sorted(out, key=lambda s: s["elev"])

def slf_stations(lat, lon, radius_km=15):
    st = _json("https://measurement-api.slf.ch/public/api/imis/stations")
    return [{"id": f"slf-{s['code']}", "provider": "slf-imis", "code": s["code"], "name": s["label"], "elev": int(s["elevation"]), "lat": round(s["lat"], 4), "lon": round(s["lon"], 4), "type": s["type"].lower()}
            for s in st if _km(lon, lat, s["lon"], s["lat"]) <= radius_km]

def auto_points(lat, lon):
    """valley = the town; summit = highest GLO-30 cell within 6 km; mid = cell within 4 km closest to the midpoint altitude."""
    n = f"Copernicus_DSM_COG_10_N{math.floor(lat):02d}_00_E{math.floor(lon):03d}_00_DEM"
    with rasterio.open(f"https://copernicus-dem-30m.s3.amazonaws.com/{n}/{n}.tif") as s:
        dl, dk = 6 / 111, 6 / (111 * math.cos(math.radians(lat)))
        win = from_bounds(lon - dk, lat - dl, lon + dk, lat + dl, s.transform); a = s.read(1, window=win).astype(float); tr = s.window_transform(win)
    rr, cc = np.indices(a.shape); xs, ys = rasterio.transform.xy(tr, rr.ravel(), cc.ravel()); xs, ys = np.array(xs).reshape(a.shape), np.array(ys).reshape(a.shape)
    dist = np.hypot((xs - lon) * 111 * math.cos(math.radians(lat)), (ys - lat) * 111)
    r0, c0 = np.unravel_index(np.argmin(dist), dist.shape); valley = a[r0, c0]
    m6 = np.where(dist <= 6, a, -1); rs, cs = np.unravel_index(np.argmax(m6), a.shape); summit = a[rs, cs]
    target = (valley + summit) / 2; m4 = np.where(dist <= 4, np.abs(a - target), 1e9); rm, cm = np.unravel_index(np.argmin(m4), a.shape)
    pt = lambda r, c: {"lat": round(float(ys[r, c]), 4), "lon": round(float(xs[r, c]), 4), "elev": int(round(a[r, c]))}
    return pt(r0, c0), pt(rm, cm), pt(rs, cs)

GENERIC_PHENOMENA = [
    {"id": "valley-inversion", "name": {"en": "Valley temperature inversion", "fr": "Inversion de température", "de": "Temperaturinversion"},
     "summary": {"en": "Cold air pools on the valley floor; the slopes above are milder."},
     "detect": {"all": [{"var": "t2m", "at": "valley", "op": "<", "ref": {"var": "t_at_elev", "at": "mid"}, "delta": -1.0}]},
     "indicator": {"type": "inversion_dT", "label": "mid-slope minus valley", "unit": "°C", "levels": [1, 3, 6]}, "visual": "cold-pool", "status": "draft"},
    {"id": "sea-of-clouds", "name": {"en": "Sea of clouds", "fr": "Mer de nuages", "de": "Nebelmeer"},
     "summary": {"en": "Low stratus fills the valleys while the summits are in the sun."},
     "detect": {"all": [{"ref_phenomenon": "valley-inversion"}, {"var": "low_cloud", "at": "valley", "op": ">=", "value": 70}, {"var": "total_cloud", "at": "summit", "op": "<=", "value": 30}]},
     "indicator": {"type": "agreement", "label": "models showing it", "unit": "%", "levels": [34, 50, 75]}, "visual": "cloud-sea", "status": "draft"},
]

def new(dest, name, lat, lon):
    d = ROOT / "destinations" / dest
    if (d / "destination.yaml").exists(): raise SystemExit(f"{dest} exists — edit destinations/{dest}/ instead")
    country, dept, commune = country_of(lat, lon); log = [f"country {country}" + (f", département {dept}" if dept else "")]
    tsrc = TERRAIN.get(country, TERRAIN["*"])
    valley, mid, summit = auto_points(lat, lon); log.append(f"auto points: valley {valley['elev']} m, mid {mid['elev']} m, summit {summit['elev']} m (GLO-30)")
    aval = None
    if country == "FR":
        m = massif_of(lat, lon); aval = {"provider": "meteofrance-bra", "massif": m} if m else None; log.append(f"avalanche massif: {m}")
        stations = mf_stations(dept, lat, lon)
    elif country == "CH":
        rid, rname = slf_region(name); aval = {"provider": "slf", "region": rid, "region_name": rname} if rid else None; log.append(f"SLF region: {rname}")
        stations = slf_stations(lat, lon)
    else: stations = []
    log.append(f"{len(stations)} ground stations within 15 km")
    pack = {"id": dest, "name": name, "subdomain": dest, "country": country if country != "*" else "IT",
            "timezone": "Europe/Zurich" if country == "CH" else "Europe/Rome" if country == "IT" else "Europe/Paris", "locales": ["en", "fr", "de"],
            "terrain": {"crs": "EPSG:32632", "center": {"lon": round(lon, 4), "lat": round(lat, 4)}, "size_m": 40000, "master_res_m": 10, "web_grid": 1025,
                        "texture_px": 3000, "dem_sources": tsrc["dem"], "ortho_sources": tsrc["ortho"]},
            "camera": {"from": "town", "look_at": "auto-summit", "toward": "auto-summit"},
            "places": [{"id": "town", "name": commune or name, "kind": "town", "lon": round(lon, 4), "lat": round(lat, 4), "status": "draft"},
                       {"id": "auto-summit", "name": "Summit (auto)", "kind": "point", **{k: summit[k] for k in ("lon", "lat")}, "status": "draft"},
                       {"id": "auto-mid", "name": "Mid-slope (auto)", "kind": "point", **{k: mid[k] for k in ("lon", "lat")}, "status": "draft"}],
            "forecast_points": [{"id": "valley", "place": "town", "band": "valley"}, {"id": "mid", "place": "auto-mid", "band": "mid", "elev": mid["elev"]},
                                {"id": "summit", "place": "auto-summit", "band": "summit", "elev": summit["elev"]}],
            "observation_stations": stations,
            "profile_lines": [{"id": "town-summit", "from": "town", "to": "auto-summit", "samples": 300, "sides": [commune or name, "Summit"]}]}
    if aval: pack["avalanche"] = aval
    if stations:   # verification station per band: nearest in altitude
        for fp, e in (("valley", valley["elev"]), ("mid", mid["elev"]), ("summit", summit["elev"])):
            s = min(stations, key=lambda s: abs(s["elev"] - e))
            if abs(s["elev"] - e) < 400 and s["provider"] == "meteofrance-hor": next(x for x in pack["forecast_points"] if x["id"] == fp)["verify_station"] = s["id"]
    d.mkdir(parents=True)
    head = f"# Destination pack — generated by `nivo new` from ({lat}, {lon}). Everything is draft: review places, heights, stations.\n"
    (d / "destination.yaml").write_text(head + yaml.safe_dump(pack, sort_keys=False, allow_unicode=True, width=160), encoding="utf-8")
    (d / "phenomena.yaml").write_text("# Generic phenomena — add local winds (foehn, stau…) with their own points.\n" + yaml.safe_dump(GENERIC_PHENOMENA, sort_keys=False, allow_unicode=True, width=160), encoding="utf-8")
    return log
