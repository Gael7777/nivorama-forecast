"""Entry point. `new` runs without importing ecCodes (GDAL/rasterio and ecCodes segfault when loaded in one process)."""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
if len(sys.argv) > 1 and sys.argv[1] == "new":
    import argparse
    from nivo.builder import new
    ap = argparse.ArgumentParser(prog="nivo new"); ap.add_argument("cmd"); ap.add_argument("destination")
    ap.add_argument("--name", required=True); ap.add_argument("--lat", type=float, required=True); ap.add_argument("--lon", type=float, required=True)
    a = ap.parse_args()
    for line in new(a.destination, a.name, a.lat, a.lon): print(" ·", line)
    print(f"next: python tools/validate_packs.py; python terrain/scripts/build_terrain.py {a.destination} fetch; ... build; python packages/pipeline/run.py run {a.destination}")
else:
    from nivo.cli import main
    main()
