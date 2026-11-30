# nivorama-forecast

The open forecast engine behind [nivorama.com](https://nivorama.com): mountain weather for Alpine ski resorts and regions
(freezing level, new snow, valley temperatures, avalanche bulletins, model agreement).

Every 6 hours a GitHub Actions run downloads open model data (ECMWF IFS open data, DWD ICON-D2, NOAA GFS), extracts each
destination's points at valley, mid-mountain and summit altitude, compares the models, and publishes small JSON files.
The website reads those files directly; it is built separately.

```
destinations/<id>/destination.yaml   forecast points, places, providers of a destination
destinations/<id>/phenomena.yaml     local effects (foehn, inversions, …) and their indicators
terrain/out/<id>/terrain.json        place list with altitudes from the terrain build
config/                              cross-section layers, variables
packages/pipeline/                   the pipeline (Python 3.12, ecCodes)
schemas/                             JSON schemas of a pack and of conditions.json
```

Run it locally:

```bash
pip install -r packages/pipeline/requirements.txt
python packages/pipeline/run.py run chamonix      # → data/chamonix/latest/conditions.json, visuals.json, …
python -m pytest -q packages/pipeline/tests
```

## Output (public, at `https://nivorama.com/data/<id>/…`)

| File | Content |
|---|---|
| `latest/conditions.json` | days, altitude bands, freezing level, per-model values, agreement, avalanche, narrative |
| `latest/visuals.json` | 3-hourly fields for the 3D map and timelines |
| `latest/stations.json` | recent station observations |
| `verification/scores.json` | how each model scored against observations |

Derived data: CC BY 4.0, cite "Nivorama (nivorama.com)" and the model providers. Model data remain under their providers'
licences (ECMWF open data CC BY 4.0, DWD open data, NOAA public domain).
