"""ECMWF IFS open data 0.25° (CC BY 4.0 + ECMWF terms) via the official ecmwf-opendata client (AWS mirror)."""
import datetime as dt
from ecmwf.opendata import Client
from ..common import RAW
META = {"id": "ecmwf-ifs", "name": "ECMWF IFS", "provider": "ECMWF", "res_km": 25, "licence": "CC BY 4.0",
        "attribution": "Copyright © ECMWF. Licence: CC BY 4.0 and ECMWF Terms of Use. Modified data (point extraction, derived freezing level).",
        "max_step": 144, "run_every": 12, "delay_h": 8}

def fetch(run: dt.datetime, steps, pts=None):
    c = Client(source="ecmwf", model="ifs", resol="0p25")
    c.retry_count = 3
    d = RAW / "ecmwf-ifs" / run.strftime("%Y%m%d%H"); d.mkdir(parents=True, exist_ok=True)
    st = [s for s in steps if s <= META["max_step"]]
    sfc, pl = d / "sfc.grib2", d / "pl.grib2"
    common = dict(date=run.strftime("%Y%m%d"), time=run.hour, type="fc", step=st)
    # download to *.part then rename: an interrupted download never leaves a truncated GRIB that later runs would reuse
    for tgt, kw in ((sfc, dict(levtype="sfc", param=["2t", "tp", "msl", "tcc", "lcc", "sd", "2d"])),
                    (pl, dict(levtype="pl", levelist=[1000, 925, 850, 700, 600, 500], param=["t", "gh", "u", "v"]))):
        if tgt.exists(): continue
        part = tgt.with_suffix(tgt.suffix + ".part"); c.retrieve(**common, **kw, target=str(part)); part.replace(tgt)
    return [sfc, pl]
