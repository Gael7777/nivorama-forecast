"""Ground truth. meteofrance-hor: Météo-France 'Données climatologiques de base - horaires' (Licence Ouverte v2, data.gouv.fr),
one gz CSV per département, updated daily (≈1 day lag). Streamed and filtered to the pack's stations; stored per station,
merged across runs, kept forever (tiny). Units out: °C, mm/h, km/h, cm. Times: UTC ISO hour."""
import csv, gzip, io, json, urllib.request
from .common import OUT, RAW, UA, get
DATASET = "https://www.data.gouv.fr/api/1/datasets/donnees-climatologiques-de-base-horaires/"
ATTR = "Météo-France, données climatologiques de base horaires (Licence Ouverte v2.0)"

def _num(x, k=1.0):
    try: return round(float(x.replace(",", ".")) * k, 2)
    except (ValueError, AttributeError): return None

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
            store = OUT / dest / "obs" / f"{s['id']}.json"; store.parent.mkdir(parents=True, exist_ok=True)
            old = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {"station": s, "attribution": ATTR, "hours": {}}
            old["hours"].update(rows[c]); old["station"] = s
            store.write_text(json.dumps(old, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            out[s["id"]] = len(old["hours"])
    return out

def fetch(dest, pack):
    sts = [s for s in pack.get("observation_stations", []) if s.get("provider") == "meteofrance-hor"]
    return meteofrance_hor(dest, sts) if sts else {}
