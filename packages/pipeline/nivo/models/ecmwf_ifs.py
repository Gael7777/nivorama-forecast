"""ECMWF IFS open data 0.25° (CC BY 4.0 + ECMWF terms) via the official ecmwf-opendata client (AWS mirror)."""
import datetime as dt, os
from ecmwf.opendata import Client
from ..common import RAW
META = {"id": "ecmwf-ifs", "name": "ECMWF IFS", "provider": "ECMWF", "res_km": 25, "licence": "CC BY 4.0",
        "attribution": "Copyright © ECMWF. Licence: CC BY 4.0 and ECMWF Terms of Use. Modified data (point extraction, derived freezing level).",
        "max_step": 360, "run_every": 12, "delay_h": 8}

DETAIL_H = 72                    # full parameter set up to here; beyond (outlook days 4–15) only what the outlook uses
SOURCE = os.environ.get("NIVO_ECMWF_SOURCE", "ecmwf")      # "aws" = the official AWS mirror (same files)

def fetch(run: dt.datetime, steps, pts=None):
    c = Client(source=SOURCE, model="ifs", resol="0p25")
    c.retry_count = 3
    d = RAW / "ecmwf-ifs" / run.strftime("%Y%m%d%H"); d.mkdir(parents=True, exist_ok=True)
    # 00/12 UTC runs go to 360 h (3-hourly to 144 h, then 6-hourly); 06/18 UTC runs stop at 144 h
    mx = META["max_step"] if run.hour in (0, 12) else 144
    st = [s for s in steps if s <= mx and (s <= 144 or s % 6 == 0)]
    det, ext = [s for s in st if s <= DETAIL_H], [s for s in st if s > DETAIL_H]
    jobs = [(d / "sfc.grib2", det, dict(levtype="sfc", param=["2t", "tp", "msl", "tcc", "lcc", "sd", "2d"])),
            (d / "pl.grib2", det, dict(levtype="pl", levelist=[1000, 925, 850, 700, 600, 500], param=["t", "gh", "u", "v"])),
            (d / "sfc_ext.grib2", ext, dict(levtype="sfc", param=["2t", "tp", "tcc"])),
            (d / "pl_ext.grib2", ext, dict(levtype="pl", levelist=[1000, 925, 850, 700, 600, 500], param=["t", "gh"]))]
    out = []
    for tgt, ss, kw in jobs:
        if not ss: continue
        # download to *.part then rename: an interrupted download never leaves a truncated GRIB that later runs would reuse
        if not tgt.exists():
            part = tgt.with_suffix(tgt.suffix + ".part")
            c.retrieve(date=run.strftime("%Y%m%d"), time=run.hour, type="fc", step=ss, **kw, target=str(part)); part.replace(tgt)
        out.append(tgt)
    return out
