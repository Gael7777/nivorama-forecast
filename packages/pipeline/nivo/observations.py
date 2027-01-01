"""Ground truth observations:
  - meteofrance-hor: Météo-France 'Données climatologiques de base - horaires' (Licence Ouverte v2, data.gouv.fr)
  - slf-imis: WSL SLF IMIS automatic snow/wind stations in Switzerland (CC BY 4.0, measurement-api.slf.ch)
  - meteoswiss-smn: MeteoSwiss SwissMetNet OGD automatic stations (CC BY 4.0, data.geo.admin.ch)
Merged across runs, stored per station in data/<dest>/obs/<id>.json. Units: °C, mm/h, km/h, cm, %. Times: UTC ISO hour."""
import csv, datetime as dt, gzip, io, json, sys, urllib.request
from .common import OUT, RAW, UA, get
DATASET = "https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-horaires/"
ATTR_MF = "Météo-France, données climatologiques de base horaires (Licence Ouverte v2.0)"
ATTR_SLF = "WSL Institute for Snow and Avalanche Research SLF, IMIS (CC BY 4.0)"
ATTR_MS = "Source: MeteoSwiss, SwissMetNet OGD (CC BY 4.0)"
SLF_IMIS_API = "https://measurement-api.slf.ch/public/api/imis/station/{code}/measurements"
MS_SMN_CSV = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-smn/{code}/ogd-smn_{code}_h_now.csv"

def _num(x, k=1.0):
    try:
        if x is None or x == "" or str(x).strip() in ("-", "null", "NaN"): return None
        return round(float(str(x).replace(",", ".")) * k, 2)
    except (ValueError, AttributeError): return None

def _merge_station(dest, s, attr, new_hours):
    store = OUT / dest / "obs" / f"{s['id']}.json"; store.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {"station": s, "attribution": attr, "hours": {}}
    old["hours"].update(new_hours); old["station"] = s; old["attribution"] = attr
    store.write_text(json.dumps(old, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(old["hours"])

def meteofrance_hor(dest, stations):
    by_dept = {}
    for s in stations: by_dept.setdefault(s["dept"], []).append(s)
    with urllib.request.urlopen(urllib.request.Request(DATASET, headers=UA), timeout=60) as r: res = json.load(r)["resources"]
    out = {}
    for dept, sts in by_dept.items():
        url = next(x["url"] for x in res if f"H_{dept}_latest" in x["url"])
        path = RAW / "obs" / url.rsplit("/", 1)[-1]
        if path.exists(): path.unlink()                       # daily file: always refresh
        get(url, path)
        want = {s["code"]: s for s in sts}; rows = {c: {} for c in want}
        f = csv.reader(io.TextIOWrapper(gzip.open(path), "utf-8"), delimiter=";"); h = next(f); ix = {k: i for i, k in enumerate(h)}
        for r in f:
            c = r[ix["NUM_POSTE"]]
            if c not in want: continue
            t = r[ix["AAAAMMJJHH"]]; iso = f"{t[:4]}-{t[4:6]}-{t[6:8]}T{t[8:10]}:00:00+00:00"
            rows[c][iso] = {"t": _num(r[ix["T"]]), "precip": _num(r[ix["RR1"]]), "wind": _num(r[ix["FF"]], 3.6), "gust": _num(r[ix["FXI"]], 3.6),
                            "wind_dir": _num(r[ix["DD"]]), "rh": _num(r[ix["U"]]), "snow_depth": _num(r[ix["NEIGETOT"]])}
        for c, s in want.items():
            out[s["id"]] = _merge_station(dest, s, ATTR_MF, rows[c])
    return out

def slf_imis(dest, stations):
    """Fetch last ~7 days of 30-min/hourly measurements from SLF IMIS public JSON API, downsampled to whole UTC hours."""
    out = {}
    for s in stations:
        code = str(s["code"]).upper()
        try:
            req = urllib.request.Request(SLF_IMIS_API.format(code=code), headers={**UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=20) as r: payload = json.load(r)
        except Exception as e:
            print(f"station {s['id']} failed: {str(e)[:120]}", file=sys.stderr); continue
        rows = payload if isinstance(payload, list) else payload.get("data", []) if isinstance(payload, dict) else []
        hrs = {}
        for row in rows:
            ts = row.get("measure_date") or row.get("timestamp") or row.get("time")
            if not ts: continue
            try:
                t_dt = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(dt.timezone.utc)
            except ValueError: continue
            if t_dt.minute != 0: continue                                  # keep whole UTC hours to align with models
            iso = t_dt.replace(second=0, microsecond=0).isoformat()
            t_air = _num(row.get("TA_30MIN_MEAN") if "TA_30MIN_MEAN" in row else row.get("TA"))
            hs = _num(row.get("HS"))
            vw = _num(row.get("VW_30MIN_MEAN") if "VW_30MIN_MEAN" in row else row.get("VW"), 3.6)
            vw_max = _num(row.get("VW_30MIN_MAX") if "VW_30MIN_MAX" in row else row.get("VW_MAX"), 3.6)
            dw = _num(row.get("DW_30MIN_MEAN") if "DW_30MIN_MEAN" in row else row.get("DW"))
            rh = _num(row.get("RH_30MIN_MEAN") if "RH_30MIN_MEAN" in row else row.get("RH"))
            if all(v is None for v in (t_air, hs, vw, rh)): continue
            hrs[iso] = {"t": t_air, "precip": None, "wind": vw, "gust": vw_max, "wind_dir": dw, "rh": rh, "snow_depth": hs}
        if hrs: out[s["id"]] = _merge_station(dest, s, ATTR_SLF, hrs)
    return out

def meteoswiss_smn(dest, stations):
    """Fetch current-day/recent hourly SwissMetNet OGD CSVs (CC BY 4.0) from data.geo.admin.ch."""
    out = {}
    for s in stations:
        code = str(s["code"]).lower()
        try:
            req = urllib.request.Request(MS_SMN_CSV.format(code=code), headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r: text = r.read().decode("utf-8", "replace")
        except Exception as e:
            print(f"station {s['id']} failed: {str(e)[:120]}", file=sys.stderr); continue
        f = csv.reader(io.StringIO(text), delimiter=";")
        h = next(f, None)
        if not h: continue
        ix = {k.strip(): i for i, k in enumerate(h)}
        tcol = next((k for k in ("reference_timestamp", "time", "Date") if k in ix), None)
        if not tcol: continue
        g = lambda r, k, mult=1.0: _num(r[ix[k]], mult) if k in ix and ix[k] < len(r) else None
        hrs = {}
        for r in f:
            if not r or ix[tcol] >= len(r): continue
            raw_t = r[ix[tcol]].strip()
            try:
                if "." in raw_t and ":" in raw_t:   # DD.MM.YYYY HH:MM (MeteoSwiss OGD CSV)
                    t_dt = dt.datetime.strptime(raw_t, "%d.%m.%Y %H:%M").replace(tzinfo=dt.timezone.utc)
                else:
                    t_dt = dt.datetime.fromisoformat(raw_t.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
            except ValueError: continue
            iso = t_dt.replace(minute=0, second=0, microsecond=0).isoformat()
            # MeteoSwiss OGD hourly short names: tre200h0 (T °C), rre150h0 (precip mm), fkl010h0 (wind m/s -> km/h),
            # fkl010h1 (gust m/s -> km/h), dkl010h0 (dir deg), ure200h0 (RH %), hto000h0 (snow cm), prestah0 (pressure hPa)
            t_air = g(r, "tre200h0")
            pr = g(r, "rre150h0")
            w = g(r, "fkl010h0", 3.6)
            gust = g(r, "fkl010h1", 3.6)
            wd = g(r, "dkl010h0")
            rh = g(r, "ure200h0")
            sd = g(r, "hto000h0")
            if all(v is None for v in (t_air, pr, w, rh, sd)): continue
            hrs[iso] = {"t": t_air, "precip": pr, "wind": w, "gust": gust, "wind_dir": wd, "rh": rh, "snow_depth": sd}
        if hrs: out[s["id"]] = _merge_station(dest, s, ATTR_MS, hrs)
    return out

def fetch(dest, pack):
    out = {}
    sts = pack.get("observation_stations", [])
    mf = [s for s in sts if s.get("provider") == "meteofrance-hor"]
    if mf: out.update(meteofrance_hor(dest, mf))
    imis = [s for s in sts if s.get("provider") == "slf-imis"]
    if imis: out.update(slf_imis(dest, imis))
    smn = [s for s in sts if s.get("provider") == "meteoswiss-smn"]
    if smn: out.update(meteoswiss_smn(dest, smn))
    return out
