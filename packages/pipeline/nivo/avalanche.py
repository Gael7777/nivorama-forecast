"""Official avalanche bulletins. Values are copied, never altered or paraphrased (spec §1.3.3).
slf: SLF CAAML JSON (CC BY 4.0, credit "WSL Institute for Snow and Avalanche Research SLF").
meteofrance-bra: link only until the Météo-France API key exists (task #858)."""
import json, re, urllib.request, urllib.parse, datetime as dt, xml.etree.ElementTree as ET, zoneinfo
from .common import UA
LEVEL = {"low": 1, "moderate": 2, "considerable": 3, "high": 4, "very_high": 5}

def fetch(cfg, lang="en"):
    now = dt.datetime.now(dt.timezone.utc)
    if cfg["provider"] == "slf":
        base = {"provider": "slf", "region": cfg["region"], "region_name": cfg.get("region_name"),
                "url": "https://www.slf.ch/en/avalanche-bulletin-and-snow-situation/",
                "attribution": "WSL Institute for Snow and Avalanche Research SLF (CC BY 4.0)"}
        try:
            with urllib.request.urlopen(urllib.request.Request(f"https://aws.slf.ch/api/bulletin/caaml/{lang}/json", headers=UA), timeout=30) as r:
                data = json.load(r)
        except Exception as e:
            return {**base, "status": "unavailable", "error": str(e)[:120]}
        for b in data["bulletins"]:
            if any(x["regionID"] == cfg["region"] for x in b["regions"]):
                vt = b["validTime"]; end = dt.datetime.fromisoformat(vt["endTime"].replace("Z", "+00:00"))
                ratings = [{"value": d["mainValue"], "level": LEVEL.get(d["mainValue"]), "elevation": d.get("elevation"), "period": d.get("validTimePeriod")} for d in b.get("dangerRatings", [])]
                lvls = [r["level"] for r in ratings if r.get("level") is not None]
                return {**base, "status": "stale" if now > end else "current", "max_level": max(lvls) if lvls else None,
                        "issued": b.get("publicationTime"), "ratings": ratings,
                        "problems": [p.get("problemType") for p in b.get("avalancheProblems", [])],
                        "valid_from": vt["startTime"], "valid_to": vt["endTime"], "published": b.get("publicationTime"), "next_update": b.get("nextUpdate"),
                        "bulletin_id": b.get("bulletinID")}
        return {**base, "status": "region-not-found"}
    if cfg["provider"] == "meteofrance-bra":
        return bra(cfg, now)
    return {"provider": cfg["provider"], "status": "unsupported"}


BRA_ROOT = "https://files.data.gouv.fr/meteofrance/data/BULLETIN/BRA"
ASPECTS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]

def _ls(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
        return re.findall(r'href="([^"]+)"', r.read().decode("utf-8", "replace"))

def bra(cfg, now):
    """Météo-France BRA from the open archive (data.gouv.fr, Licence Ouverte v2.0): XML for the data, PDF for the link.
    Newest bulletin for the massif among today / yesterday. Fields copied verbatim."""
    massif = cfg["massif"]; base = {"provider": "meteofrance-bra", "massif": massif, "attribution": "Météo-France — Bulletin d'estimation du risque d'avalanche (Licence Ouverte v2.0)",
                                    "page": "https://meteofrance.com/meteo-montagne/alpes-du-nord/risques-avalanche"}
    key = re.sub(r"[^a-z]", "", massif.lower())
    for d in (now, now - dt.timedelta(days=1), now - dt.timedelta(days=2)):
        day = f"{BRA_ROOT}/{d:%Y/%m/%d}"
        try: xs = [h for h in _ls(day + "/xml/") if re.sub(r"[^a-z]", "", urllib.parse.unquote(h.rsplit("/", 1)[-1].split("_")[0]).lower()) == key]
        except Exception: continue
        if not xs: continue
        xml_url = "https://files.data.gouv.fr" + sorted(xs)[-1]
        try: pdfs = [h for h in _ls(day + "/pdf/") if re.sub(r"[^a-z]", "", h.rsplit("/", 1)[-1].split("_")[0].lower()) == key]
        except Exception: pdfs = []
        with urllib.request.urlopen(urllib.request.Request(xml_url, headers=UA), timeout=30) as r: root = ET.fromstring(r.read())
        a = root.attrib; risk = root.find(".//CARTOUCHERISQUE/RISQUE"); ra = risk.attrib if risk is not None else {}
        lv = lambda x: int(x) if x and x.isdigit() else None
        ratings = []
        if ra.get("RISQUE1"): ratings.append({"level": lv(ra["RISQUE1"]), "trend_to": lv(ra.get("EVOLURISQUE1")), "where": ra.get("LOC1") or "all altitudes"})
        if ra.get("RISQUE2"): ratings.append({"level": lv(ra["RISQUE2"]), "trend_to": lv(ra.get("EVOLURISQUE2")), "where": ra.get("LOC2")})
        pente = root.find(".//CARTOUCHERISQUE/PENTE"); slopes = [k for k in ASPECTS if pente is not None and pente.attrib.get(k) == "true"]
        txt = lambda p: (root.findtext(p) or "").strip()
        snow = [{"alt": int(n.attrib["ALTI"]), "north_cm": lv(n.attrib.get("N")), "south_cm": lv(n.attrib.get("S"))} for n in root.findall("./ENNEIGEMENT/NIVEAU")]
        fresh = [{"date": n.attrib["DATE"][:10], "min_cm": lv(n.attrib.get("SS24Min")), "max_cm": lv(n.attrib.get("SS24Max"))} for n in root.findall("./NEIGEFRAICHE/NEIGE24H")]
        end = dt.datetime.fromisoformat(a["DATEVALIDITE"]).replace(tzinfo=zoneinfo.ZoneInfo("Europe/Paris"))
        return {**base, "status": "stale" if now > end else "current", "issued": a.get("DATEBULLETIN"), "valid_to": a.get("DATEVALIDITE"),
                "max_level": lv(ra.get("RISQUEMAXI")), "ratings": ratings, "split_altitude": lv(ra.get("ALTITUDE")), "comment": ra.get("COMMENTAIRE"),
                "tomorrow_max": lv(ra.get("RISQUEMAXIJ2")), "headline": txt(".//CARTOUCHERISQUE/AVIS"), "slopes": slopes,
                "accidental": txt(".//CARTOUCHERISQUE/ACCIDENTEL"), "natural": txt(".//CARTOUCHERISQUE/NATUREL"),
                "snowpack": {"date": (root.find("ENNEIGEMENT").attrib.get("DATE", "")[:10] if root.find("ENNEIGEMENT") is not None else None),
                             "limit_north_m": lv((root.find("ENNEIGEMENT").attrib if root.find("ENNEIGEMENT") is not None else {}).get("LimiteNord")),
                             "limit_south_m": lv((root.find("ENNEIGEMENT").attrib if root.find("ENNEIGEMENT") is not None else {}).get("LimiteSud")),
                             "levels": snow, "fresh_snow_alt": lv((root.find("NEIGEFRAICHE").attrib if root.find("NEIGEFRAICHE") is not None else {}).get("ALTITUDESS")), "fresh": fresh},
                "xml_url": xml_url, "pdf_url": ("https://files.data.gouv.fr" + sorted(pdfs)[-1]) if pdfs else None}
    return {**base, "status": "unavailable"}
