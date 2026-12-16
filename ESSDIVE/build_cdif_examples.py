#!/usr/bin/env python3
"""
build_cdif_examples.py - Convert ESSDIVE/examples/ to CDIF and validate them.

Converts every package in examples/ with essdive_to_cdif.py, reading its FLMD, data
dictionaries and table headers from the folder of the same name, writes one CDIF
record per package to cdifJSON-LD/, and checks each against every profile it claims:
the profile's resolvedSchema.json and its SHACL bundle, both from the
metadataBuildingBlocks checkout beside this repository (the same check as
NIAID/build_cdif_examples.py, whose resolver it reuses).

cdifJSON-LD/INDEX.json records the claims and the results. examples/ is written by
harvesters/harvest_essdive_examples.py.

Usage:
    python ESSDIVE/build_cdif_examples.py
"""

import importlib.util
import json
import sys
import warnings
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "NIAID"))       # NIAID's build imports its converter
sys.path.insert(0, str(ROOT / "validation"))

import essdive_to_cdif as essdive  # noqa: E402
import ConformanceValidate as cv  # noqa: E402

# NIAID's build has the same module name as this one, so load it by path.
_spec = importlib.util.spec_from_file_location("niaid_build", ROOT / "NIAID" / "build_cdif_examples.py")
_niaid = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_niaid)
BB, FRAME, BuildingBlockResolver = _niaid.BB, _niaid.FRAME, _niaid.BuildingBlockResolver
error_text, profile_name = _niaid.error_text, _niaid.profile_name

EXAMPLES = HERE / "examples"
OUT = HERE / "cdifJSON-LD"


def main():
    warnings.filterwarnings("ignore")
    if not BB.is_dir():
        sys.exit(f"metadataBuildingBlocks not found at {BB}")
    resolver = BuildingBlockResolver(BB)
    frame = json.loads(FRAME.read_text(encoding="utf-8"))
    rows = essdive.load_table()
    OUT.mkdir(parents=True, exist_ok=True)
    index, passed, claims = [], 0, Counter()
    for src in sorted(EXAMPLES.glob("*.json")):
        if src.name == "INDEX.json":
            continue
        pkg = essdive.load_json(str(src))
        if not essdive.is_package(pkg):
            index.append({"file": None, "source": src.name, "passed": False,
                          "error": "not an ESS-DIVE package"})
            continue
        folder = EXAMPLES / src.stem
        doc, changes = essdive.convert_essdive_to_cdif(
            pkg, rows, files_dir=folder if folder.is_dir() else None)
        name = src.stem + ".jsonld"
        (OUT / name).write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                                encoding="utf-8", newline="\n")
        result = cv.run_conformance(doc, resolver, do_schema=True, do_shacl=True, frame=frame)
        profiles = {}
        for p in result["profiles"]:
            entry = {}
            for check in ("schema", "shacl"):
                res = p.get(check) or {}
                entry[check] = {"status": res.get("status")}
                if res.get("errors"):
                    entry[check]["errors"] = sorted(error_text(e) for e in res["errors"])[:5]
            profiles[profile_name(p["uri"])] = entry
        ok = bool(profiles) and all(c["status"] == "passed"
                                    for p in profiles.values() for c in p.values())
        passed += ok
        claims["+".join(sorted(profiles))] += 1
        index.append({"file": name, "source": src.name, "@id": doc.get("@id"), "passed": ok,
                      "tables": sum("cdi:TabularTextDataSet" in f["@type"]
                                    for f in doc.get("schema:distribution", [])),
                      "variables": len(doc.get("schema:variableMeasured", [])),
                      "notes": [c for c in changes if "->" not in c],
                      "profiles": profiles})
    (OUT / "INDEX.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n",
                                    encoding="utf-8", newline="\n")
    print(f"{len(index)} records written to {OUT}; {passed} pass every claimed profile "
          "(JSON Schema and SHACL)")
    for claim, n in sorted(claims.items()):
        print(f"  {n:3d}  {claim}")
    for entry in index:
        if not entry["passed"]:
            if "error" in entry:
                print(f"  {entry['source']}: {entry['error']}")
                continue
            bad = [f"{k} {check}: {res.get('errors', [res['status']])[0]}"
                   for k, v in entry["profiles"].items() for check, res in v.items()
                   if res["status"] != "passed"]
            print(f"  {entry['file']}: {'; '.join(bad)[:400]}")


if __name__ == "__main__":
    main()
