#!/usr/bin/env python3
"""Check mappings/essdive-to-cdif.sssom.tsv against the ESS-DIVE converter.

essdive_to_cdif.py reads the table at run time, so the table cannot drift from
what the converter does the way a documenting table can. What can go wrong is a
row the converter skips without saying so, or a name in a package that no row
reads. This fails loudly on:

  shape      a row without exactly the header's columns
  transform  a transform the converter does not define, or one it defines that
             no row names
  sidecar    a transform the sidecar's `transforms:` block does not describe,
             or describes and the converter does not define
  class      a subject_class the converter applies to no source
  target     an object_json_path the converter cannot write: not under a node
             its class's rows are written on, or deeper than one property
  catchall   no `*` row for the FLMD or for the data dictionary, so a column no
             row names would be dropped
  prefixes   a prefix in subject_id, object_id, predicate_id or subject_class
             that the sidecar's curie_map does not declare
  coverage   a name in the committed examples (examples/) that no row reads
             and NOT_MAPPED does not list, or a NOT_MAPPED name no example has
  unused     a row that yields nothing from any committed example and
             UNEXERCISED does not list, or an UNEXERCISED row that does yield
  convert    a committed example that fails to convert

Standard library only, with conformance detection off.

    python ESSDIVE/check_essdive_mappings.py
"""

import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
TABLE = ROOT / "mappings" / "essdive-to-cdif.sssom.tsv"
SIDECAR = ROOT / "mappings" / "essdive-to-cdif.sssom.yml"
EXAMPLES = HERE / "examples"
sys.path.insert(0, str(HERE))
import essdive_to_cdif as converter  # noqa: E402

CURIE_COLUMNS = ("subject_id", "object_id", "predicate_id", "subject_class")
# The nodes each class's rows are written on (see apply_table's callers).
TARGETS = {
    "essdive:Package": (converter.P_RECORD, converter.P_ROOT),
    "essdive:Dataset": (converter.P_RECORD, converter.P_ROOT),
    "essdive:FileLevelMetadata": (converter.P_FILE,),
    "essdive:DataDictionary": (converter.P_MAP, converter.P_VAR),
}
# Names in a package that no row reads, and why. (source, name)
NOT_MAPPED = {
    ("dataset", "@context"): "JSON-LD framing; the converter writes its own context",
    ("dataset", "@type"): "always Dataset; is_package() reads it, the record's type is fixed",
    ("dataset", "archivedAt"): "NOT CONVERTED: where large data is held outside the package "
                               "(ESS-DIVE Tier 2, by Globus and HTTP). 8 of 63 examples carry it, "
                               "5 of which list no files, so those records name no way to the data",
    ("package", "isPublic"): "true in every example; only public packages are fetched",
    ("package", "next"): "the next version of the package; null in every example",
    ("package", "previous"): "NOT CONVERTED: the API address of the previous version",
}
# Rows the committed examples do not exercise, and why. (subject_json_path, transform)
UNEXERCISED = {
    ("unit", "unitcode"): "no unit in the examples is a label of the FLMD v2 QUDT vocabulary",
}


def key_of(row):
    return row["subject_json_path"], row["transform"]


def main():
    problems = []
    with open(TABLE, encoding="utf-8") as fh:
        lines = fh.read().replace("\r\n", "\n").strip("\n").split("\n")
    width = len(lines[0].split("\t"))
    for n, line in enumerate(lines[1:], start=2):
        if len(line.split("\t")) != width:
            problems.append(f"shape: line {n} has {len(line.split(chr(9)))} columns, the header {width}")
    rows = converter.load_table(TABLE)
    label = lambda r: f"{r['subject_json_path']} on {r['subject_class']}"

    named = {r["transform"] for r in rows if r["transform"]}
    for row in rows:
        if row["transform"] and row["transform"] not in converter.TRANSFORMS:
            problems.append(f"transform: {label(row)} names '{row['transform']}', "
                            "which the converter does not define")
        if row["subject_class"] not in TARGETS:
            problems.append(f"class: {label(row)}: the converter applies no "
                            f"'{row['subject_class']}' rows")
            continue
        path = row["object_json_path"]
        prefix = next((p for p in TARGETS[row["subject_class"]] if path.startswith(p)), None)
        if prefix is None or "." in path[len(prefix):] or "[" in path[len(prefix):]:
            problems.append(f"target: {label(row)}: the converter cannot write '{path}'")
    for name in sorted(set(converter.TRANSFORMS) - named):
        problems.append(f"transform: the converter defines '{name}', which no row names")
    for cls in ("essdive:FileLevelMetadata", "essdive:DataDictionary"):
        if not any(r["subject_class"] == cls and r["subject_json_path"] == "*"
                   and r["transform"] == "othercolumns" for r in rows):
            problems.append(f"catchall: no '*' othercolumns row on {cls}")

    with open(SIDECAR, encoding="utf-8") as fh:
        sidecar = fh.read()
    block = sidecar.split("transforms: |", 1)[1].split("curie_map:", 1)[0]
    described = set(re.findall(r"^  (\w+) ", block, re.M))
    for name in sorted(set(converter.TRANSFORMS) - described):
        problems.append(f"sidecar: the transforms block does not describe '{name}'")
    for name in sorted(described - set(converter.TRANSFORMS)):
        problems.append(f"sidecar: the transforms block describes '{name}', "
                        "which the converter does not define")
    curie_map = sidecar.split("curie_map:", 1)[1].split("\n\n", 1)[0]
    declared = set(re.findall(r"^  ([A-Za-z][\w.-]*):", curie_map, re.M))
    used = {row[c].split(":", 1)[0] for row in rows for c in CURIE_COLUMNS
            if ":" in row[c] and not row[c].startswith("@")}
    for prefix in sorted(used - declared):
        problems.append(f"prefixes: '{prefix}' is used but not in the sidecar's curie_map")

    # Which rows yield a value: every shaper is watched while the examples convert.
    yielded = set()

    def watch(shaper):
        def watched(values, ctx):
            out = shaper(values, ctx)
            if out not in (None, "", [], {}):
                yielded.add(key_of(ctx["rule"]))
            return out
        return watched

    converter.TRANSFORMS = {name: watch(fn) for name, fn in converter.TRANSFORMS.items()}

    read = {"package": set(), "dataset": set()}
    for row in rows:
        head, _, rest = row["subject_json_path"].partition(".")
        if row["subject_class"] in converter.PACKAGE:
            read["package"].add(head.replace("[*]", ""))
            if head == "dataset" and rest:
                read["dataset"].add(rest.split(".")[0].replace("[*]", ""))
    seen = {"package": {}, "dataset": {}}
    examples = sorted(p for p in EXAMPLES.glob("*.json") if p.name != "INDEX.json")
    for path in examples:
        with open(path, encoding="utf-8") as fh:
            package = json.load(fh)
        for name in package:
            seen["package"].setdefault(name, path.name)
        for name in package.get("dataset", {}):
            seen["dataset"].setdefault(name, path.name)
        folder = path.with_suffix("")
        try:
            converter.convert_essdive_to_cdif(
                package, rows, files_dir=folder if folder.is_dir() else None, detect=False)
        except Exception as exc:
            problems.append(f"convert: {path.name}: {type(exc).__name__}: {exc}")

    for source in ("package", "dataset"):
        for name, where in sorted(seen[source].items()):
            if name not in read[source] and (source, name) not in NOT_MAPPED:
                problems.append(f"coverage: {source} '{name}' (e.g. in {where}) has no row")
    for source, name in sorted(NOT_MAPPED):
        if name not in seen[source]:
            problems.append(f"coverage: NOT_MAPPED lists {source} '{name}', which no example has")
        elif name in read[source]:
            problems.append(f"coverage: NOT_MAPPED lists {source} '{name}', which a row reads")

    live = {key_of(r) for r in rows if r["transform"] in converter.TRANSFORMS}
    for key in sorted(live - yielded - set(UNEXERCISED)):
        problems.append(f"unused: the '{key[1]}' row on {key[0]} yields nothing from any example")
    for key in sorted(set(UNEXERCISED) & yielded):
        problems.append(f"unused: UNEXERCISED lists the '{key[1]}' row on {key[0]}, which does yield")
    for key in sorted(set(UNEXERCISED) - live):
        problems.append(f"unused: UNEXERCISED lists the '{key[1]}' row on {key[0]}, which is not in the table")

    print(f"{len(rows)} rows, {len(examples)} examples converted")
    for p in problems:
        print("  " + p)
    if problems:
        print(f"{len(problems)} problem(s)")
        return 1
    print("all checks pass")
    return 0


if __name__ == "__main__":
    sys.exit(main())
