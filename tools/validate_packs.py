"""Validate every destinations/<id>/destination.yaml against schemas/destination.schema.json (+ cross-checks)."""
import json, pathlib, sys, yaml, jsonschema
root = pathlib.Path(__file__).resolve().parents[1]
schema = json.loads((root / "schemas/destination.schema.json").read_text(encoding="utf-8"))
variables = yaml.safe_load((root / "config/variables.yaml").read_text(encoding="utf-8"))
bad = 0
for d in sorted((root / "destinations").iterdir()):
    pack = yaml.safe_load((d / "destination.yaml").read_text(encoding="utf-8"))
    errs = [e.message for e in jsonschema.Draft7Validator(schema).iter_errors(pack)]
    ids = {p["id"] for p in pack["places"]}; pts = {p["id"] for p in pack["forecast_points"]}
    errs += [f"forecast point {p['id']} -> unknown place {p['place']}" for p in pack["forecast_points"] if "place" in p and p["place"] not in ids]
    for ph in yaml.safe_load((d / "phenomena.yaml").read_text(encoding="utf-8")) or []:
        for c in ph["detect"].get("all", []) + ph["detect"].get("any", []):
            for v, at in [(c.get("var"), c.get("at")), ((c.get("ref") or {}).get("var"), (c.get("ref") or {}).get("at"))]:
                if v and v not in variables: errs.append(f"{ph['id']}: unknown var {v}")
                if at and at not in pts: errs.append(f"{ph['id']}: unknown point {at}")
    drafts = sum(p["status"] == "draft" for p in pack["places"])
    print(f"{d.name}: {'OK' if not errs else 'FAIL'}  ({drafts} places still draft)"); [print("  -", e) for e in errs]
    bad += bool(errs)
sys.exit(bad)
