#!/usr/bin/env python3
"""
harvest_essdive_examples.py - Fetch a varied sample of public ESS-DIVE packages for ESSDIVE/examples/.

Runs a list of searches against the ESS-DIVE Dataset API, each chosen to reach a
different kind of package (one per reporting format, the oldest and the newest
packages, file formats that are not tables), and keeps the first few results of each
that are not already taken and whose project is not already well represented.

For each package it writes, under ESSDIVE/examples/:
    <slug>.json     the API response (the dataset JSON-LD and its envelope)
    <slug>/         the package's own files that the converter reads: its *_flmd.csv
                    and *_dd.csv whole, and the first lines of each CSV or TSV file
                    (the header, not the data; at most 40 tables per package)
INDEX.json records where each came from and which search picked it.

Usage:
    python harvesters/harvest_essdive_examples.py             # about 60 packages
    python harvesters/harvest_essdive_examples.py --per 2     # fewer per search
"""

import argparse
import datetime
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

ESSDIVE = Path(__file__).resolve().parent.parent / "ESSDIVE"
sys.path.insert(0, str(ESSDIVE))
import essdive_to_cdif as essdive  # noqa: E402

API = "https://api.ess-dive.lbl.gov/packages"
EXAMPLES = ESSDIVE / "examples"
HEAD_LINES, HEAD_BYTES = 12, 16384     # how much of a data file is kept
MAX_TABLES = 40                        # per package
MAX_PER_PROJECT = 5

# (what the search is for, query parameters)
SEARCHES = [
    ("newest", {}),
    ("oldest", {"sort": "dateUploaded:asc"}),
    ("format: file-level metadata", {"text": "ESS-DIVE File Level Metadata Reporting Format"}),
    ("format: CSV", {"text": "ESS-DIVE CSV File Formatting Guidelines Reporting Format"}),
    ("format: hydrologic monitoring", {"text": "Hydrologic Monitoring Reporting Format"}),
    ("format: water, soil and sediment chemistry", {"text": "Sediment Chemistry Reporting Format"}),
    ("format: soil respiration", {"text": "Soil Respiration Reporting Format"}),
    ("format: leaf-level gas exchange", {"text": "Leaf-Level Gas Exchange Reporting Format"}),
    ("format: amplicon", {"text": "Amplicon Abundance Table Reporting Format"}),
    ("format: unoccupied aerial systems", {"text": "Unoccupied Aerial Systems Reporting Format"}),
    ("format: model data archiving", {"text": "Model Data Archiving"}),
    ("format: sample metadata", {"text": "Sample ID and Metadata Reporting Format"}),
    ("format: location metadata", {"text": "Location Metadata Reporting Format"}),
    ("content: netCDF", {"text": "netCDF"}),
    ("content: GeoTIFF raster", {"text": "GeoTIFF"}),
    ("content: lidar", {"text": "lidar point cloud"}),
    ("content: metagenome", {"text": "metagenome sequencing"}),
    ("content: model simulation", {"text": "E3SM simulation output"}),
    ("content: eddy covariance", {"text": "eddy covariance flux tower"}),
    ("content: isotopes", {"text": "stable isotope"}),
    ("content: software", {"text": "source code software"}),
    ("project: NGEE Arctic", {"providerName": "Next-Generation Ecosystem Experiments (NGEE) Arctic"}),
    ("project: NGEE Tropics", {"providerName": "Next-Generation Ecosystem Experiments (NGEE) Tropics"}),
    ("project: Watershed Function SFA", {"text": "East River Watershed Function"}),
    ("project: WHONDRS", {"text": "WHONDRS"}),
    ("project: COMPASS", {"text": "COMPASS coastal"}),
]


def api(params):
    time.sleep(0.2)
    url = API + "?" + urlencode({"isPublic": "true", **params})
    return json.loads(essdive._get(url).decode("utf-8"))


def head_of(raw):
    lines = raw.split(b"\n")
    if len(lines) > 1 and len(raw) >= HEAD_BYTES:
        lines = lines[:-1]                 # the read stopped inside this line
    return b"\n".join(lines[:HEAD_LINES]) + b"\n"


def fetch_package(summary, picked_for, today):
    time.sleep(0.2)
    pkg = json.loads(essdive._get(summary["url"]).decode("utf-8"))
    slug = re.sub(r"[^A-Za-z0-9.-]+", "_", re.sub(r"^doi:", "", pkg["dataset"].get("@id") or pkg["id"]))
    (EXAMPLES / (slug + ".json")).write_text(
        json.dumps(pkg, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    files = essdive.file_nodes(pkg)
    kept, tables = [], 0
    for f in files:
        name, url = f.get("schema:name", ""), f["schema:contentUrl"]
        kind = essdive._kind(name)
        if not essdive._http(url) or (kind == "data" and not essdive._delimiter(f)):
            continue
        if kind == "data":
            tables += 1
            if tables > MAX_TABLES:
                continue
        try:
            time.sleep(0.2)
            raw = essdive._get(url, None if kind != "data" else HEAD_BYTES)
        except Exception as exc:
            print("    could not fetch %s (%s)" % (name, exc))
            continue
        folder = EXAMPLES / slug
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(raw if kind != "data" else head_of(raw))
        kept.append(name)
    ds = pkg["dataset"]
    provider = ds.get("provider") or {}
    return {"file": slug + ".json", "request": summary["url"], "host": "api.ess-dive.lbl.gov",
            "retrieved": today, "repository": "ESS-DIVE", "endpoint": API,
            "picked_for": picked_for, "doi": ds.get("@id"),
            "project": provider.get("name") if isinstance(provider, dict) else None,
            "published": ds.get("datePublished"), "files": len(files), "files_kept": len(kept)}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--per", type=int, default=3, help="packages kept per search (default 3)")
    args = ap.parse_args()
    EXAMPLES.mkdir(exist_ok=True)
    today = datetime.date.today().isoformat()
    index, seen, per_project = [], set(), {}
    for label, params in SEARCHES:
        try:
            results = api({"pageSize": 25, **params}).get("result", [])
        except Exception as exc:
            print("%-45s search failed (%s)" % (label, exc))
            continue
        took = 0
        for summary in results:
            project = summary["dataset"].get("providerName")
            if summary["id"] in seen or per_project.get(project, 0) >= MAX_PER_PROJECT:
                continue
            seen.add(summary["id"])
            per_project[project] = per_project.get(project, 0) + 1
            try:
                index.append(fetch_package(summary, label, today))
            except Exception as exc:
                print("    could not fetch %s (%s)" % (summary["id"], exc))
                continue
            took += 1
            if took >= args.per:
                break
        print("%-45s %d of %d results kept" % (label, took, len(results)))
    (EXAMPLES / "INDEX.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n",
                                         encoding="utf-8", newline="\n")
    print("%d packages in %s" % (len(index), EXAMPLES))


if __name__ == "__main__":
    main()
