"""ECMWF AIFS Single (the ECMWF machine-learning model) open data 0.25° (CC BY 4.0 + ECMWF terms), official ecmwf-opendata client.
Same server and licence as IFS. 6-hourly steps to 360 h, every run (00/06/12/18 UTC).
Role "compare": shown next to the physical models (and scored by verification), but not part of the median until its own
track record here is measured (providers.VOTING decides)."""
import datetime as dt, os, sys
from ecmwf.opendata import Client
from ..common import RAW
from .. import mirror
META = {"id": "ecmwf-aifs", "name": "ECMWF AIFS (AI)", "provider": "ECMWF", "res_km": 28, "licence": "CC BY 4.0", "kind": "ai",
        "attribution": "Copyright © ECMWF. AIFS Single. Licence: CC BY 4.0 and ECMWF Terms of Use. Modified data (point extraction, derived freezing level).",
        "max_step": 360, "step_h": 6, "run_every": 12, "delay_h": 8}
DETAIL_H = 72                    # full parameter set up to here; beyond (outlook) only what the outlook uses
SOURCE = os.environ.get("NIVO_ECMWF_SOURCE", "ecmwf")      # "aws" = the official AWS mirror (same files)

def fetch(run: dt.datetime, steps, pts=None):
    c = Client(source=SOURCE, model="aifs-single", resol="0p25"); c.retry_count = 3
    d = RAW / "ecmwf-aifs" / run.strftime("%Y%m%d%H"); d.mkdir(parents=True, exist_ok=True)
    st = [s for s in steps if s <= META["max_step"] and s % META["step_h"] == 0]
    det, ext = [s for s in st if s <= DETAIL_H], [s for s in st if s > DETAIL_H]
    jobs = [(d / "sfc.grib2", det, dict(levtype="sfc", param=["2t", "tp", "msl", "tcc", "lcc", "2d"])),
            (d / "pl.grib2", det, dict(levtype="pl", levelist=[1000, 925, 850, 700, 600, 500], param=["t", "gh", "u", "v"])),
            (d / "sfc_ext.grib2", ext, dict(levtype="sfc", param=["2t", "tp", "tcc"])),
            (d / "pl_ext.grib2", ext, dict(levtype="pl", levelist=[1000, 925, 850, 700, 600, 500], param=["t", "gh"]))]
    out = []
    for tgt, ss, kw in jobs:
        if not ss: continue
        if not tgt.exists():   # *.part then rename: an interrupted download never leaves a truncated GRIB that later runs would reuse
            part = tgt.with_suffix(tgt.suffix + ".part")
            try: mirror.retrieve(run, "aifs-single", ss, target=part, **kw)                     # fast mirror first, the official client when it fails
            except Exception as e:
                print(f"ecmwf mirror failed: {str(e)[:160]}", file=sys.stderr)
                mirror.limited(lambda: c.retrieve(date=run.strftime("%Y%m%d"), time=run.hour, type="fc", step=ss, **kw, target=str(part)), 420)
            part.replace(tgt)
        out.append(tgt)
    return out
