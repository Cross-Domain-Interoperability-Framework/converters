#!/usr/bin/env python3
"""
essdive_to_cdif.py - Convert an ESS-DIVE data package to CDIF JSON-LD.

Reads a package from the ESS-DIVE Dataset API (https://api.ess-dive.lbl.gov/packages/<id>,
as a JSON file holding that response, or that URL), or the bare schema.org JSON-LD it
wraps as `dataset`. Each package becomes one CDIF record.

A package describes itself in up to three places, and all three are read:
  * the dataset JSON-LD: title, creators, coverage, funding, and the list of files;
  * a file-level metadata file (*_flmd.csv), one row per file: description, version,
    header rows, the reporting format it follows;
  * one or more data dictionaries (*_dd.csv), one row per column name: definition,
    unit, data type, missing value code.

The table mappings/essdive-to-cdif.sssom.tsv drives the conversion. Each row names a
member by a path from the package root, or a column of the FLMD or data dictionary
(subject_json_path), the CDIF location it lands at (object_json_path) and the shaper
that builds the value (transform). Row order is precedence for a scalar target; array
targets accumulate.

Two things the table cannot say are in code. The FLMD and data dictionaries are files
of the package, so they are read from --files or fetched with --fetch. And a data
dictionary lists column names without saying which file holds which column, or in what
order; that comes from each CSV file's own header row. A CSV whose header was read and
shares a column with a data dictionary becomes a cdi:TabularTextDataSet with one
physical mapping per column; without headers the dictionary's variables are still
written, with no mappings.

Usage:
    python ESSDIVE/essdive_to_cdif.py https://api.ess-dive.lbl.gov/packages/<id> --fetch -o out/
    python ESSDIVE/essdive_to_cdif.py package.json --files package_files/ -o out/
"""

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent

sys.path.insert(0, str(ROOT / "validation"))
try:
    from detect_conformance import detect_cdif_conformance, apply_conformance
    _HAVE_DETECT = True
except Exception:
    _HAVE_DETECT = False

TABLE = ROOT / "mappings" / "essdive-to-cdif.sssom.tsv"
NIL = "http://www.opengis.net/def/nil/OGC/0/missing"
DOI_REGISTRY = "https://registry.identifiers.org/registry/doi"
ORCID_REGISTRY = "https://registry.identifiers.org/registry/orcid"
HEAD_BYTES = 65536                     # how much of a data file is read to find its header

CDIF_CONTEXT = {
    "schema": "http://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "dcat": "http://www.w3.org/ns/dcat#",
    "prov": "http://www.w3.org/ns/prov#",
}
OPTIONAL_PREFIXES = {
    "cdi": "http://ddialliance.org/Specification/DDI-CDI/1.1/RDF/",
    "cdif": "https://w3id.org/cdif/",
    "xsd": "http://www.w3.org/2001/XMLSchema#",
}
ARRAY_TARGETS = {
    "schema:alternateName", "schema:contributor", "schema:funding", "schema:keywords",
    "schema:license", "schema:spatialCoverage", "schema:temporalCoverage",
    "schema:measurementTechnique", "schema:citation", "schema:distribution",
    "schema:variableMeasured", "schema:additionalProperty", "schema:relatedLink",
}

# subject_class values, and the object_json_path prefix each kind of target node answers to
PACKAGE = {"essdive:Package", "essdive:Dataset"}
FLMD = {"essdive:FileLevelMetadata"}
DD = {"essdive:DataDictionary"}
P_ROOT, P_RECORD = "$.", "$.schema:subjectOf."
P_FILE, P_VAR = "$.schema:distribution[*].", "$.schema:variableMeasured[*]."
P_MAP = "$.schema:distribution[*].cdif:hasPhysicalMapping[*]."

DATA_TYPES = {"text": "xsd:string", "numeric": "xsd:decimal", "integer": "xsd:integer",
              "date": "xsd:date", "datetime": "xsd:dateTime", "enum": "xsd:string"}
# The labels of ESS-DIVE's unit vocabulary (data_dictionary_dd/controlled_vocabulary.md,
# FLMD v2.0.0, read 2026-12-15). Each is the local name of a QUDT unit.
QUDT_LABELS = {
    "UNITLESS", "DEG_C", "MicroS-PER-CentiM", "MilliGM-PER-L", "PH", "MOL-PER-KiloGM",
    "MOL-PER-L", "PERCENT", "PERMILLE", "COUNT", "MilliL", "L", "MilliM", "CentiM", "M",
    "KiloM", "MilliGM", "GM", "KiloGM", "FT"}


# ---------------------------------------------------------------------------
# paths and small helpers
# ---------------------------------------------------------------------------

def select(node, path):
    """Values at a dot-separated path; '[*]' takes every item of an array, and the
    path '*' is the node itself."""
    if path == "*":
        return [node]
    current = [node]
    for seg in path.split("."):
        every = seg.endswith("[*]")
        name = seg[:-3] if every else seg
        nxt = [n[name] for n in current if isinstance(n, dict) and name in n]
        if every:
            nxt = [i for v in nxt if isinstance(v, list) for i in v]
        current = nxt
    return [v for v in current if v not in (None, "", [], {})]


def text(v):
    return " ".join(str(v).split()) if isinstance(v, (str, int, float)) else ""


def _list(v):
    if v in (None, "", [], {}):
        return []
    return v if isinstance(v, list) else [v]


def _flat(values):
    return [i for v in values for i in _list(v)]


def _http(t):
    return bool(re.match(r"^https?://\S+$", t or ""))


def _cell(v):
    """An FLMD or data dictionary cell; N/A, NA, - and -9999 are how packages write 'none'."""
    t = text(v)
    return "" if t.upper() == "N/A" or t in ("NA", "-", "-9999") else t


_DOI = re.compile(r"^(?:doi:\s*|https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/\S+)$", re.I)


def doi_of(value):
    m = _DOI.match(text(value))
    return m.group(1) if m else None


def _pv(name, value):
    return {"@type": ["schema:PropertyValue"], "schema:name": name, "schema:value": value}


# ---------------------------------------------------------------------------
# agents
# ---------------------------------------------------------------------------

def _org(o):
    if isinstance(o, str):
        o = {"name": o}
    if not isinstance(o, dict) or not text(o.get("name")):
        return None
    node = {"@type": ["schema:Organization"], "schema:name": text(o["name"])}
    doi = doi_of(o.get("@id"))
    if doi:
        node = {"@id": "https://doi.org/" + doi, **node}
    elif _http(text(o.get("@id"))):
        node = {"@id": text(o["@id"]), **node}
    return node


def _agent(p):
    """An ESS-DIVE Person (or an organization written in a person's place)."""
    if not isinstance(p, dict):
        return None
    given, family = text(p.get("givenName")), text(p.get("familyName"))
    name = ", ".join(x for x in (family, given) if x) or text(p.get("name"))
    if not name:
        return None
    if not (given or family) and "Organization" in str(p.get("@type")):
        return _org(p)
    node = {"@type": ["schema:Person"], "schema:name": name}
    if given:
        node["schema:givenName"] = given
    if family:
        node["schema:familyName"] = family
    m = re.search(r"orcid\.org/(\d{4}-\d{4}-\d{4}-\d{3}[\dXx])", text(p.get("@id")))
    if m:
        node["schema:identifier"] = {
            "@type": ["schema:PropertyValue"], "schema:propertyID": {"@id": ORCID_REGISTRY},
            "schema:value": m.group(1), "schema:url": "https://orcid.org/" + m.group(1)}
    aff = _org(p.get("affiliation"))
    if aff:
        node["schema:affiliation"] = aff
    if "@" in text(p.get("email")):
        node["schema:email"] = text(p["email"])
    return node


def _role(agent, name):
    return {"@type": ["schema:Role"], "schema:roleName": name, "schema:contributor": agent}


# ---------------------------------------------------------------------------
# shapers for the package: tf_<transform>(values, ctx) -> value or list of values
# ---------------------------------------------------------------------------

def tf_text(values, ctx):
    for v in _flat(values):
        if text(v):
            return text(v)
    return None


def tf_texts(values, ctx):
    out = []
    for v in _flat(values):
        if text(v) and text(v) not in out:
            out.append(text(v))
    return out


def tf_paragraphs(values, ctx):
    return "\n\n".join(text(v) for v in _flat(values) if text(v)) or None


def tf_url(values, ctx):
    for v in _flat(values):
        if _http(text(v)):
            return text(v)
    return None


def tf_iri(values, ctx):
    value = text(values[0])
    doi = doi_of(value)
    if doi:
        return "https://doi.org/" + doi
    return value if _http(value) else None


def tf_identifier(values, ctx):
    doi = doi_of(values[0])
    if not doi:
        return None
    return {"@type": ["schema:PropertyValue"], "schema:propertyID": {"@id": DOI_REGISTRY},
            "schema:value": doi, "schema:url": "https://doi.org/" + doi}


def tf_date(values, ctx):
    for v in _flat(values):
        m = re.match(r"^\d{4}(-\d{2}(-\d{2})?)?", text(v))
        if m:
            return m.group(0)
    return None


def tf_creators(values, ctx):
    people = [a for a in (_agent(p) for p in _flat(values)) if a]
    return {"@list": people} if people else None


def tf_contact(values, ctx):
    return [_role(a, "contact") for a in (_agent(p) for p in _flat(values)) if a]


def tf_contributors(values, ctx):
    return [a for a in (_agent(p) for p in _flat(values)) if a]


def tf_project(values, ctx):
    out = []
    for p in _flat(values):
        org = _org(p)
        if not org:
            continue
        ident = p.get("identifier")
        if isinstance(ident, dict) and text(ident.get("value")):
            org["schema:identifier"] = {
                "@type": ["schema:PropertyValue"],
                "schema:propertyID": text(ident.get("propertyID")) or "ess-dive",
                "schema:value": text(ident["value"])}
        out.append(_role(org, "project"))
    return out


def tf_investigator(values, ctx):
    out = []
    for p in _flat(values):
        for m in _list(p.get("member") if isinstance(p, dict) else None):
            a = _agent(m)
            if a:
                out.append(_role(a, text(m.get("jobTitle")) or "member"))
    return out


def tf_funding(values, ctx):
    """funder and award together -> MonetaryGrants (both rows call this)."""
    ds = ctx["pkg"]["dataset"]
    funders = [o for o in (_org(f) for f in _list(ds.get("funder"))) if o]
    awards = [text(a) for a in _list(ds.get("award")) if text(a)]
    grants = []
    for a in awards:
        g = {"@type": ["schema:MonetaryGrant"],
             "schema:identifier": {"@type": ["schema:PropertyValue"],
                                   "schema:propertyID": "award number", "schema:value": a}}
        if len(funders) == 1:
            g["schema:funder"] = funders[0]
        grants.append(g)
    if not awards or len(funders) > 1:
        grants += [{"@type": ["schema:MonetaryGrant"], "schema:funder": f} for f in funders]
    return grants


def tf_license(values, ctx):
    return [{"@id": text(v)} if _http(text(v)) else text(v) for v in _flat(values) if text(v)]


def tf_variables(values, ctx):
    if ctx["dictionaries"]:
        return None
    return [{"@type": ["schema:PropertyValue"], "schema:name": t} for t in tf_texts(values, ctx)]


def tf_variableterms(values, ctx):
    if not ctx["dictionaries"]:
        return None
    return [{"@type": ["schema:DefinedTerm"], "schema:name": t,
             "schema:inDefinedTermSet": "ESS-DIVE data variables"} for t in tf_texts(values, ctx)]


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _fmt(x):
    return ("%.6f" % x).rstrip("0").rstrip(".")


def tf_places(values, ctx):
    out = []
    for p in _flat(values):
        if not isinstance(p, dict):
            continue
        place = {"@type": ["schema:Place"]}
        pts = [g for g in _list(p.get("geo")) if isinstance(g, dict)
               and _num(g.get("latitude")) is not None and _num(g.get("longitude")) is not None]
        if pts:
            named = {text(g.get("name")).lower(): g for g in pts}
            nw, se = named.get("northwest", pts[0]), named.get("southeast", pts[-1])
            n, w = _num(nw["latitude"]), _num(nw["longitude"])
            s, e = _num(se["latitude"]), _num(se["longitude"])
            if (n, w) == (s, e):
                place["schema:geo"] = {"@type": ["schema:GeoCoordinates"],
                                       "schema:latitude": n, "schema:longitude": w}
            else:
                place["schema:geo"] = {"@type": ["schema:GeoShape"],
                                       "schema:box": " ".join(_fmt(x) for x in (s, w, n, e))}
        desc = text(p.get("description"))
        if desc:                           # a Place needs a name or a geometry
            place["schema:description" if pts else "schema:name"] = desc
        if len(place) > 1 and place not in out:
            out.append(place)
    return out


def tf_interval(values, ctx):
    out = []
    for t in _flat(values):
        if isinstance(t, dict):
            start, end = tf_date([t.get("startDate")], ctx), tf_date([t.get("endDate")], ctx)
            if start or end:
                out.append("%s/%s" % (start or "..", end or ".."))
        elif text(t):
            out.append(text(t))
    return out


def tf_links(values, ctx):
    """Web pages -> LinkRoles whose relationship is the source property."""
    relation = ctx["rule"]["subject_id"]
    out = []
    for v in _flat(values):
        page = v if isinstance(v, dict) else {"url": v}
        target = {"@type": ["schema:EntryPoint"]}
        if text(page.get("name")):
            target["schema:name"] = text(page["name"])
        if _http(text(page.get("url"))):
            target["schema:url"] = text(page["url"])
        if len(target) > 1:
            out.append({"@type": ["schema:LinkRole"], "schema:linkRelationship": relation,
                        "schema:target": target})
    return out


def tf_files(values, ctx):
    """The files, already described by describe_files()."""
    return ctx["files"]


def file_nodes(pkg):
    out = []
    for f in _flat(select(pkg, "dataset.distribution")):
        if not isinstance(f, dict):
            continue
        url = text(f.get("contentUrl"))
        dd = {"@type": ["schema:DataDownload"]}
        if text(f.get("name")):
            dd["schema:name"] = text(f["name"])
        dd["schema:contentUrl"] = url if _http(url) else NIL
        if text(f.get("encodingFormat")):
            dd["schema:encodingFormat"] = [text(f["encodingFormat"])]
        size = _num(f.get("contentSize"))
        if size is not None:               # ESS-DIVE reports kibibytes
            dd["schema:contentSize"] = "%d B" % round(size * 1024)
        if text(f.get("identifier")):
            dd["schema:identifier"] = text(f["identifier"])
        out.append(dd)
    return out


# ---------------------------------------------------------------------------
# shapers for a row of an FLMD or a data dictionary
# ---------------------------------------------------------------------------

def tf_cell(values, ctx):
    return _cell(values[0]) or None


def tf_integer(values, ctx):
    t = _cell(values[0])
    return int(t) if t.isdigit() else None


def tf_property(values, ctx):
    t = _cell(values[0])
    return [_pv(ctx["rule"]["subject_json_path"], t)] if t else None


def tf_othercolumns(values, ctx):
    return [_pv(col, _cell(v)) for col, v in values[0].items()
            if col and col not in ctx["claimed"] and _cell(v)]


def tf_longname(values, ctx):
    t = _cell(values[0])
    return [t] if t and t != _cell(ctx["row"].get("column_or_row_name")) else None


def _is_date(row):
    return text(row.get("data_type")).lower() in ("date", "datetime")


def tf_unit(values, ctx):
    return None if _is_date(ctx["row"]) else _cell(values[0]) or None


def tf_unitcode(values, ctx):
    t = _cell(values[0])
    return "http://qudt.org/vocab/unit/" + t if t in QUDT_LABELS else None


def tf_dateformat(values, ctx):
    return _cell(values[0]) or None if _is_date(ctx["row"]) else None


def tf_datatype(values, ctx):
    return DATA_TYPES.get(text(values[0]).lower())


def tf_nullsequence(values, ctx):
    return text(values[0]) or None


TRANSFORMS = {name[3:]: fn for name, fn in globals().items()
              if name.startswith("tf_") and callable(fn)}


# ---------------------------------------------------------------------------
# table application
# ---------------------------------------------------------------------------

def load_table(path=TABLE):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [dict(r) for r in csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)]


def _place_value(container, target, value):
    if value in (None, "", [], {}):
        return False
    if target in ARRAY_TARGETS:
        existing = container.setdefault(target, [])
        for item in value if isinstance(value, list) else [value]:
            if item not in existing:
                existing.append(item)
        return True
    if target in container:
        return False
    container[target] = value[0] if isinstance(value, list) else value
    return True


def apply_table(rows, classes, source, containers, ctx):
    """Apply the rows of `classes` to `source`. `containers` maps an object_json_path
    prefix to the node its targets are written on."""
    changes = []
    ctx["claimed"] = {r["subject_json_path"] for r in rows if r.get("subject_class") in classes}
    ctx["row"] = source
    for rule in rows:
        shaper = TRANSFORMS.get(rule.get("transform", ""))
        path = (rule.get("object_json_path") or "").strip()
        jpath = (rule.get("subject_json_path") or "").strip()
        if rule.get("subject_class") not in classes or not shaper or not jpath:
            continue
        for prefix in sorted(containers, key=len, reverse=True):
            target = path[len(prefix):]
            if path.startswith(prefix) and "." not in target and "[" not in target:
                break
        else:
            continue
        values = select(source, jpath)
        if not values:
            continue
        ctx["rule"] = rule
        if _place_value(containers[prefix], target, shaper(values, ctx)):
            changes.append("%s -> %s" % (rule["subject_id"], rule["object_id"]))
    return changes


# ---------------------------------------------------------------------------
# the package's own files: FLMD, data dictionaries, and the headers of its tables
# ---------------------------------------------------------------------------

def _get(url, limit=None):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "cdif-converters/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read(limit) if limit else r.read()


def read_file(name, url, files_dir, fetch, limit=None):
    """The bytes of a package file: from files_dir by name, else fetched; None if neither."""
    if files_dir and (Path(files_dir) / name).is_file():
        data = (Path(files_dir) / name).read_bytes()
        return data[:limit] if limit else data
    if fetch and _http(url):
        try:
            return _get(url, limit)
        except Exception as exc:
            print("  WARNING: could not fetch %s (%s)" % (name, exc), file=sys.stderr)
    return None


def _lines(raw):
    """Text lines of a CSV, without the lines ESS-DIVE treats as comments. None when
    the bytes are not text (an .xlsx saved under a .csv name, say)."""
    if raw.startswith(b"PK\x03\x04") or b"\x00" in raw[:1024]:
        return None
    try:
        data = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        data = raw.decode("cp1252", errors="replace")
    return [ln for ln in data.splitlines() if ln.strip() and not ln.startswith("#")]


def _sniff(line, default=","):
    """The delimiter of a header line. The CSV guidelines ask for a comma, and files
    written with a semicolon or a tab exist."""
    counts = {d: line.count(d) for d in (default, ",", ";", "\t")}
    return max(counts, key=counts.get)


def read_rows(raw):
    """An FLMD or data dictionary as row dicts keyed by lower-cased column name (the
    v1 formats allowed File_Name as well as file_name). None when it is not text."""
    lines = _lines(raw)
    if not lines:
        return None if lines is None else []
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=_sniff(lines[0]))
    header = [h.strip().lower() for h in next(reader)]
    return [dict(zip(header, cells)) for cells in reader if any(c.strip() for c in cells)]


def header_of(raw, position, default):
    """(column names, delimiter) of a data file: the row at `position` (1-based)."""
    lines = (_lines(raw) or [])[:position]
    if len(lines) < position:
        return [], default
    delim = _sniff(lines[-1], default)
    return [c.strip() for c in next(csv.reader([lines[-1]], delimiter=delim))], delim


def _kind(name):
    n = name.lower()
    if n.endswith("flmd.csv"):
        return "flmd"
    if n == "dd.csv" or n.endswith("_dd.csv"):
        return "dd"
    return "data"


ARCHIVE = re.compile(r"\.(zip|7z|tar|tgz|tar\.gz|tar\.bz2)$", re.I)


def _delimiter(node):
    name = node.get("schema:name", "").lower()
    fmt = " ".join(node.get("schema:encodingFormat", [])).lower()
    if name.endswith(".tsv") or "tab-separated" in fmt:
        return "\t"
    if name.endswith(".csv") or "csv" in fmt:
        return ","
    return None


def _matches(pattern, name):
    return re.fullmatch(re.escape(pattern).replace(r"\*", ".*"), name) is not None


def _archive_of(row, archives):
    """The archive a file that is not among the package's files sits in: the one a
    folder in its path names, or the only archive there is."""
    path = "%s/%s" % (text(row.get("file_path")), text(row.get("file_name")))
    folders = {seg.lower() for seg in re.split(r"[\\/]+", path)[:-1] if seg}
    for f in archives:
        if ARCHIVE.sub("", f["schema:name"]).lower() in folders:
            return f
    return archives[0] if len(archives) == 1 else None


def describe_files(rows, files, files_dir, fetch, ctx):
    """Apply the FLMD and the data dictionaries to the file nodes, and describe the
    tables whose headers can be read. Returns (variables, changes)."""
    changes = []
    wanted = files_dir or fetch
    loaded = {"flmd": {}, "dd": {}}
    for f in files:
        kind = _kind(f.get("schema:name", ""))
        if kind != "data" and wanted:
            raw = read_file(f["schema:name"], f["schema:contentUrl"], files_dir, fetch)
            entries = read_rows(raw) if raw is not None else []
            if entries is None:
                changes.append("%s is not CSV text: not read" % f["schema:name"])
            elif entries:
                loaded[kind][f["schema:name"]] = entries

    # --- FLMD: one row per file (or per * pattern) ----------------------------------
    # A row that matches none of the package's files describes a member of an archive.
    archives = [f for f in files if ARCHIVE.search(f.get("schema:name", ""))]
    flmd_of, unplaced = {}, 0
    for fname, entries in loaded["flmd"].items():
        for row in entries:
            pattern = text(row.get("file_name"))
            if not pattern:
                continue
            hits = [f for f in files if _matches(pattern, f.get("schema:name", ""))]
            archive = None if hits else _archive_of(row, archives)
            if archive is not None:
                part = {"@type": ["schema:MediaObject"], "schema:name": pattern}
                archive.setdefault("schema:hasPart", []).append(part)
                hits = [part]
            elif not hits:
                unplaced += 1
            for f in hits:
                flmd_of.setdefault(f["schema:name"], row)
                apply_table(rows, FLMD, row, {P_FILE: f}, ctx)
        changes.append("file-level metadata applied from %s" % fname)
    for f in archives:
        if f.get("schema:hasPart"):
            f["@type"].append("schema:Collection")
            changes.append("%s: %d member files described by the FLMD"
                           % (f["schema:name"], len(f["schema:hasPart"])))
    if unplaced:
        changes.append("%d FLMD rows describe files that are not package files and could "
                       "not be placed in an archive" % unplaced)

    # --- data dictionaries: one variable per entry ----------------------------------
    variables = {}                         # (dictionary, column name) -> (variable, mapping facts)
    out = []
    for k, (dname, entries) in enumerate(loaded["dd"].items()):
        prefix = "#d%d/" % (k + 1) if len(loaded["dd"]) > 1 else "#"
        for row in entries:
            var = {"@type": ["schema:PropertyValue", "cdi:InstanceVariable"]}
            facts = {}
            apply_table(rows, DD, row, {P_VAR: var, P_MAP: facts}, ctx)
            name = var.get("schema:name")
            if not name or (dname, name) in variables:
                continue
            var = {"@id": prefix + quote(name, safe="-_.~"), **var}
            variables[(dname, name)] = (var, facts)
            out.append(var)
        changes.append("%d variables from %s" % (len(entries), dname))
    ctx["dictionaries"] = loaded["dd"] if out else {}

    # --- tables: a physical mapping per column, from each file's own header ---------
    if variables and wanted:
        undocumented = {}
        for f in files:
            name, default = f.get("schema:name", ""), _delimiter(f)
            if not default:
                continue
            row = flmd_of.get(name, {})
            if text(row.get("data_orientation")).lower() == "vertical":
                changes.append("%s is vertical (variables in rows): not described as a table" % name)
                continue
            raw = read_file(name, f["schema:contentUrl"], files_dir, fetch, HEAD_BYTES)
            position = tf_integer([row.get("column_or_row_name_position")], ctx) or 1
            header, delim = header_of(raw, position, default) if raw is not None else ([], default)
            if not header:
                continue
            linked = text(row.get("data_dictionary_file_name"))
            cover = {d: sum((d, c) in variables for c in header) for d in loaded["dd"]}
            dname = linked if linked in loaded["dd"] else max(cover, key=cover.get)
            if not cover[dname]:
                continue                   # no dictionary describes this file
            mappings = []
            for j, col in enumerate(header):
                if (dname, col) in variables:
                    var, facts = variables[(dname, col)]
                else:
                    if col not in undocumented:
                        undocumented[col] = {"@id": "#undocumented/" + quote(col, safe="-_.~"),
                                             "@type": ["schema:PropertyValue", "cdi:InstanceVariable"],
                                             "schema:name": col or "column %d" % (j + 1)}
                        out.append(undocumented[col])
                    var, facts = undocumented[col], {}
                mappings.append({"@type": ["cdif:TextMapping"], "cdif:index": j, **facts,
                                 "cdif:formatsInstanceVariable": {"@id": var["@id"]}})
            f["@type"].append("cdi:TabularTextDataSet")
            f["cdif:isDelimited"] = True
            f["cdif:delimiter"] = delim
            f["cdif:hasPhysicalMapping"] = mappings
            changes.append("%s: %d columns mapped with %s" % (name, len(mappings), dname))
        if undocumented:
            changes.append("columns with no data dictionary entry: %s"
                           % ", ".join(sorted(undocumented))[:300])
    return out, changes


# ---------------------------------------------------------------------------
# conversion
# ---------------------------------------------------------------------------

def is_package(data):
    ds = data.get("dataset") if isinstance(data, dict) else None
    return isinstance(ds, dict) and "Dataset" in str(ds.get("@type")) and bool(ds.get("name"))


def convert_essdive_to_cdif(package, rows=None, files_dir=None, fetch=False, detect=True):
    """An ESS-DIVE package (the API response, or its bare dataset JSON-LD) ->
    (CDIF JSON-LD dict, list of changes).

    files_dir holds the package's FLMD, data dictionaries and data files (whole, or
    their first lines) under their own names; fetch reads them from their contentUrl.
    """
    rows = rows if rows is not None else load_table()
    pkg = package if isinstance(package, dict) and "dataset" in package else {"dataset": package}
    if not is_package(pkg):
        raise ValueError("not an ESS-DIVE package")
    ctx = {"pkg": pkg, "dictionaries": {}}

    # The files first: whether a data dictionary exists decides where the package-level
    # variable names go, and the FLMD rows are written onto the distribution items.
    ctx["files"] = file_nodes(pkg)
    variables, file_changes = describe_files(rows, ctx["files"], files_dir, fetch, ctx)

    doc = {"@context": dict(CDIF_CONTEXT)}
    record = {}
    changes = apply_table(rows, PACKAGE, pkg, {P_RECORD: record, P_ROOT: doc}, ctx) + file_changes
    if variables:
        doc["schema:variableMeasured"] = variables

    # --- what CDIF requires and a package may not supply ----------------------------
    rid = doc.pop("@id", None) or doc.get("schema:url") or \
        "urn:essdive:" + quote(text(pkg.get("id")) or text(pkg["dataset"]["name"]), safe="-_.~")
    doc = {"@context": doc.pop("@context"), "@id": rid, "@type": ["schema:Dataset"], **doc}
    doc.setdefault("schema:identifier", text(pkg["dataset"].get("@id")) or rid)
    doc.setdefault("schema:description", doc["schema:name"])
    if not doc.get("schema:dateModified"):
        doc["schema:dateModified"] = "1900-01-01"
        changes.append("schema:dateModified sentinel (no date in the package)")
    doc.setdefault("schema:url", rid if _http(rid) else NIL)
    if not doc.get("schema:license") and not doc.get("schema:conditionsOfAccess"):
        doc["schema:license"] = [{"@id": NIL}]
        changes.append("schema:license set to the OGC nil URI (no licence named)")

    # --- the catalog record ----------------------------------------------------------
    sources = "the ESS-DIVE package JSON-LD"
    if ctx["dictionaries"] or any("file-level" in c for c in file_changes):
        sources += ", its file-level metadata and its data dictionary"
    subject = {
        "@id": rid + "#metadata",
        "@type": ["schema:Dataset"],
        "schema:additionalType": [{"@id": "dcat:CatalogRecord"}],
        "schema:name": "ESS-DIVE metadata record for: %s" % doc["schema:name"][:120],
        "schema:about": {"@id": rid},
        "dcterms:conformsTo": [{"@id": "https://w3id.org/cdif/core/2.0"}],
        "schema:description": "Converted from %s to CDIF by essdive_to_cdif.py." % sources,
        "schema:includedInDataCatalog": {"@type": ["schema:DataCatalog"], "schema:name": "ESS-DIVE",
                                         "schema:url": "https://data.ess-dive.lbl.gov/"},
    }
    subject.update(record)
    doc["schema:subjectOf"] = subject

    text_ = json.dumps(doc)
    for prefix, uri in OPTIONAL_PREFIXES.items():
        if '"%s:' % prefix in text_:
            doc["@context"][prefix] = uri

    if detect and _HAVE_DETECT:
        try:
            uris = detect_cdif_conformance(doc)
        except Exception as exc:
            print("  WARNING: detect_cdif_conformance failed (%s)" % exc, file=sys.stderr)
        else:
            if uris:
                apply_conformance(doc, uris)
    return doc, changes


def load_json(source):
    if _http(source):
        return json.loads(_get(source).decode("utf-8"))
    return json.loads(Path(source).read_text(encoding="utf-8"))


def slug_of(doc):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", re.sub(r"^https?://(doi\.org/)?", "", doc["@id"])).strip("_")[:100]


def main():
    ap = argparse.ArgumentParser(description="Convert ESS-DIVE packages to CDIF JSON-LD")
    ap.add_argument("input", nargs="+", help="package JSON file(s), or Dataset API URL(s)")
    ap.add_argument("--output", "-o", default=".", help="output directory")
    ap.add_argument("--files", help="directory holding the package's FLMD, data dictionaries "
                                    "and data files (or their first lines), by file name")
    ap.add_argument("--fetch", action="store_true",
                    help="read the FLMD, data dictionaries and file headers from the package's "
                         "contentUrls")
    ap.add_argument("--static-conformance", action="store_true",
                    help="declare core only instead of detecting conformance")
    ap.add_argument("--verbose", "-v", action="store_true")
    args = ap.parse_args()

    rows = load_table()
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    for source in args.input:
        pkg = load_json(source)
        if not is_package(pkg if "dataset" in pkg else {"dataset": pkg}):
            print("%s: not an ESS-DIVE package" % source, file=sys.stderr)
            continue
        doc, changes = convert_essdive_to_cdif(pkg, rows, args.files, args.fetch,
                                               not args.static_conformance)
        out = out_dir / (slug_of(doc) + ".jsonld")
        out.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                       encoding="utf-8", newline="\n")
        declared = [c["@id"].rsplit("/", 2)[-2] for c in
                    doc["schema:subjectOf"].get("dcterms:conformsTo", [])]
        line = "%-60s %s" % (out.name, "+".join(declared) or "no conformance")
        if args.verbose:
            line += "\n      " + "\n      ".join(changes)
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
