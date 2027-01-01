# nivorama-forecast

Open-source multi-model Alpine weather parser, aggregator, and ground-station verification engine powering [nivorama.com](https://nivorama.com).

Instead of hiding forecast uncertainty behind a single icon, **nivorama-forecast** downloads open Numerical Weather Prediction (NWP) GRIB2 feeds, extracts vertical pressure-level profiles at valley, mid-mountain, and summit altitudes across 24 French and Swiss Alpine destinations, computes model agreement and error margins, scores every run hourly against official ground weather stations, and publishes lightweight JSON outputs.

---

## Weather Models & Open Data Sources

| Source | Type | Resolution / Scope | Horizon | Provider Licence |
|---|---|---|---|---|
| **DWD ICON-D2** | Physical NWP (icosahedral GRIB2) | 2.2 km (Alps / Central Europe) | 48 h (3-hourly) | CC BY 4.0 (DWD Open Data) |
| **ECMWF IFS** | Physical NWP (Open Data) | 0.25° global | 15 days (3–6 hourly) | CC BY 4.0 + ECMWF Terms |
| **ECMWF AIFS** | Machine-learning NWP (comparison only) | 0.25° global | 15 days (6-hourly) | CC BY 4.0 + ECMWF Terms |
| **NOAA GFS** | Physical NWP (NOMADS Alps crop) | 0.25° global | 16 days (3–6 hourly) | Public Domain (NOAA NCEP) |
| **Météo-France** | Hourly ground stations + BERA bulletins | French Alps | Real-time / 48 h | Etalab Open Licence 2.0 |
| **SLF / WSL & MeteoSwiss** | IMIS snow stations, SMN stations & SLF bulletins | Swiss Alps | Real-time / 48 h | CC BY 4.0 (Open Data) |

---

## Repository Layout

```text
destinations/<id>/destination.yaml   Forecast points, places, stations & provider bounds
destinations/<id>/phenomena.yaml     Local Alpine effects (foehn, inversions, retour d'est)
terrain/out/<id>/terrain.json        Survey/DEM summit and village elevations
config/                              Vertical cross-section layers and variable config
packages/pipeline/                   Python 3.12 + ecCodes extraction, derivation & verification engine
schemas/                             JSON schemas for destination packs and conditions.json
```

---

## Quick Start (Local)

Requires Python 3.12+ and `eccodes`:

```bash
pip install -r packages/pipeline/requirements.txt

# Run a single destination (writes data/chamonix/latest/*.json)
python packages/pipeline/run.py run chamonix

# Run all ready destinations in one single-pass GRIB decode + build data/alps-summary.json
python packages/pipeline/run.py run-all

# Run a subset of destinations in a single pass
python packages/pipeline/run.py run-all chamonix verbier zermatt

# Run unit tests
python -m pytest -q packages/pipeline/tests
```

---

## Published JSON Outputs (`https://nivorama.com/data/<id>/…`)

| File | Description |
|---|---|
| `latest/conditions.json` | Daily bands (valley/mid/summit), 0 °C isotherm, rain/snow limit, snow totals, per-model spread, Trust Score, 7–15 day outlook, official avalanche bulletin, narrative |
| `latest/visuals.json` | 3-hourly vertical temperature fields, freezing levels, clouds, wind & precipitation for 3D and chart rendering |
| `latest/stations.json` | Last 48 h hourly ground-station observations paired with per-model point forecasts and station MAE/bias scores |
| `latest/maps/maps.json` | ICON-D2 2.2 km 3-hourly precipitation and snowfall PNG frames georeferenced to each destination's bounding box |
| `verification/scores.json` | Rolling 14-day model MAE and warm/cold bias per weather station |
| `../alps-summary.json` | Compact hub summary across all 24 destinations |
| `../hub/highlights.json` | Stories of the day for social posts: numbers, window and model range, best first |

---

## Licences & Contact

- **Code:** [MIT License](./LICENSE) — Copyright © 2026 Nivorama Admin.
- **Derived forecast JSON:** [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) — cite *"Nivorama (nivorama.com)"* and the underlying NWP/station providers.
- **Official avalanche bulletins:** Quoted verbatim from Météo-France (BRA) and SLF, never altered or estimated.
- **Contact:** `contact@nivorama.com` · `info@nivorama.com`
