#!/usr/bin/env python3
"""
ConvertFromCroissant.py - Convert Croissant JSON-LD metadata to CDIF DataDescription.

Reads a Croissant (mlcommons.org/croissant 1.1 or 1.0) JSON-LD document and
produces a CDIF DataDescription JSON-LD document in the current cdif: schema.
Handles the lossless subset:
  - Discovery-level metadata (name, description, creators, license, ...)
  - Distribution / FileObject inventory (flat + archive with containedIn)
  - Tabular RecordSet / Field -> cdi:InstanceVariable + cdif:hasPhysicalMapping
  - RecordSet key -> cdif:hasPrimaryKey, or per table on its data structure
  - Field references -> cdi:WideDataStructure with primary and foreign keys

See CroissantToCDIF.md for the full mapping and limitations.

Mapping summary (current CDIF cdif: schema):
  Croissant cr:FileObject              -> CDIF schema:DataDownload
  Croissant cr:FileObject (containedIn)-> CDIF schema:hasPart item of archive DataDownload
  Croissant cr:RecordSet               -> attaches cdif:hasPhysicalMapping to the source file
  Croissant cr:Field                   -> CDIF schema:variableMeasured InstanceVariable
  Croissant cr:Field.dataType          -> cdif:physicalDataType (+ cdif:hasIntendedDataType)
  Croissant equivalentProperty         -> CDIF schema:propertyID
  Croissant cr:RecordSet.key           -> CDIF cdif:hasPrimaryKey (one table) or
                                          cdif:hasPrimaryKey on each table's
                                          cdi:WideDataStructure (several)
  Croissant cr:Field.references        -> cdif:ForeignKey on a cdi:WideDataStructure
                                          (distribution cdif:isStructuredBy)
  Croissant citeAs (DOI)               -> CDIF schema:identifier PropertyValue

Usage:
    python ConvertFromCroissant.py input-croissant.json [-o output.jsonld] [-v]
"""

import datetime as _date
import json
import os
import sys
import argparse
import base64
import re
from copy import deepcopy
from pathlib import Path

# detect_conformance lives in the parent validation/ dir. It derives the
# dcterms:conformsTo set from the record's actual content (presence ASK +
# per-class content SHACL) instead of a hardcoded profile list, so the record
# claims exactly the profiles it satisfies (and auto-detects data_description /
# manifest / etc. per record).
# detect_conformance lives in the `validation` submodule at the repo root; when
# the submodule is not initialized this falls back to the built-in conformsTo.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "validation"))
try:
    from detect_conformance import detect_conformance, apply_conformance
    HAS_DETECT = True
except Exception:
    HAS_DETECT = False

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

CDIF_CONTEXT = {
    "schema": "http://schema.org/",
    "dcterms": "http://purl.org/dc/terms/",
    "dcat": "http://www.w3.org/ns/dcat#",
    "spdx": "http://spdx.org/rdf/terms#",
    "cdi": "http://ddialliance.org/Specification/DDI-CDI/1.1/RDF/",
    "cdif": "https://w3id.org/cdif/",
    "csvw": "http://www.w3.org/ns/csvw#",
    "prov": "http://www.w3.org/ns/prov#",
    "dqv": "http://www.w3.org/ns/dqv#",
}

# Current CDIF conformance URIs (subjectOf.dcterms:conformsTo). core + discovery
# are always implied by the discovery foundation; data_description is declared
# ONLY when the record actually describes variables (a Croissant RecordSet with
# fields). A record with no variableMeasured does not conform to — and must not
# claim — the data_description profile.
CDIF_CORE_DISCOVERY_CONFORMS_TO = [
    "https://w3id.org/cdif/core/2.0",
    "https://w3id.org/cdif/discovery/2.0",
]
CDIF_DATA_DESCRIPTION_CONFORMS_TO = "https://w3id.org/cdif/data_description/2.0"

# Accept either Croissant version on input; the converter is version-agnostic
# for the lossless subset it handles.
CROISSANT_SOURCE_URIS = (
    "http://mlcommons.org/croissant/1.1",
    "http://mlcommons.org/croissant/1.0",
)
CROISSANT_SOURCE_URI = CROISSANT_SOURCE_URIS[0]  # default/preferred (1.1)

# Inverse of ConvertToCroissant.py DATATYPE_MAP
DATATYPE_INVERSE = {
    "sc:Float": "xsd:decimal",
    "sc:Integer": "xsd:integer",
    "sc:Date": "xsd:dateTime",
    "sc:Boolean": "xsd:boolean",
    "sc:Text": "xsd:string",
    "sc:URL": "xsd:anyURI",
}

# xsd token -> XMLSchema datatype IRI (for cdif:hasIntendedDataType)
_XSD_IRI = {
    "xsd:decimal": "https://www.w3.org/TR/xmlschema-2/#decimal",
    "xsd:integer": "https://www.w3.org/TR/xmlschema-2/#integer",
    "xsd:dateTime": "https://www.w3.org/TR/xmlschema-2/#dateTime",
    "xsd:boolean": "https://www.w3.org/TR/xmlschema-2/#boolean",
    "xsd:string": "https://www.w3.org/TR/xmlschema-2/#string",
    "xsd:anyURI": "https://www.w3.org/TR/xmlschema-2/#anyURI",
}

# Canonical case is OGC, not ogc -- IRIs are case sensitive, and the
# lowercase form these once used named nothing at all.
OGC_NIL_INAPPLICABLE = "http://www.opengis.net/def/nil/OGC/0/inapplicable"
OGC_NIL_MISSING = "http://www.opengis.net/def/nil/OGC/0/missing"
NIL_SHA256_PLACEHOLDER = "0" * 64
# cdifd:nameProperty: schema:name on an agent needs at least 3 characters.
AGENT_NAME_MIN_LENGTH = 3
CROISSANT_VERSION_PLACEHOLDER = "not assigned"

DOI_PATTERN = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)\b", re.IGNORECASE)

# ---------------------------------------------------------------------------
# Helpers (style matches ConvertToCroissant.py)
# ---------------------------------------------------------------------------

def _get(obj, *keys, default=None):
    """Return the first matching key's value from *obj*."""
    if not isinstance(obj, dict):
        return default
    for k in keys:
        if k in obj:
            return obj[k]
    return default


def _as_list(val):
    if val is None:
        return []
    return val if isinstance(val, list) else [val]


def _sanitize_id(name):
    return re.sub(r"[^a-zA-Z0-9._-]", "_", str(name))


def _slug_var_id(name):
    """Sluggify a field name into a #fragment id, matching CDIF style."""
    return "#" + re.sub(r"[^a-z0-9]", "", name.lower())


# ---------------------------------------------------------------------------
# Dataset-level (discovery) field extraction
# ---------------------------------------------------------------------------

def _extract_doi(croissant):
    """Find a DOI in citeAs / url / @id. Returns (value, url) or (None, None)."""
    for key in ("citeAs", "url", "@id"):
        v = croissant.get(key)
        if isinstance(v, str):
            m = DOI_PATTERN.search(v)
            if m:
                doi_value = m.group(1)
                return doi_value, f"https://doi.org/{doi_value}"
    return None, None


def _property_id(value):
    """schema:propertyID as an IRI reference when the value names one.

    A URI or CURIE serialized as a string literal never becomes an IRI in the
    uplifted RDF, so the identifier scheme a consumer would resolve is lost.
    Free-label schemes stay strings, which the CDIF shapes allow.
    """
    if not isinstance(value, str):
        return value
    v = value.strip()
    if v.startswith(("http://", "https://", "urn:")):
        return {"@id": v}
    # A CURIE: a known-prefix token with no spaces, e.g. "schema:identifier".
    if ":" in v and " " not in v and not v.endswith(":"):
        prefix = v.split(":", 1)[0]
        if prefix and prefix.isalnum():
            return {"@id": v}
    return v


def _convert_identifier(croissant):
    """Build CDIF schema:identifier PropertyValue from Croissant citeAs/url."""
    doi_value, doi_url = _extract_doi(croissant)
    if doi_value:
        return {
            "@type": ["schema:PropertyValue"],
            "schema:propertyID": _property_id(
                "https://registry.identifiers.org/registry/doi"),
            "schema:value": doi_value,
            "schema:url": doi_url,
        }
    return None


# ---------------------------------------------------------------------------
# The mapping table
# ---------------------------------------------------------------------------
#
# converters/mappings/croissant-to-cdif.sssom.tsv decides which Croissant
# property becomes which CDIF property; this module reads it rather than
# restating it, so the table and the behaviour cannot drift apart. The generic
# machinery is in converters/sssom_engine.py.
#
# Croissant writes bare terms (`name`, `recordSet`) resolved by its @context,
# while the table keys on the IRIs those expand to (sc:name, cr:recordSet), so
# a key has to be resolved through the context before it can be looked up.

_CONVERTERS_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _CONVERTERS_DIR)
import sssom_engine as _engine  # noqa: E402

_MAPPINGS = os.path.join(_CONVERTERS_DIR, "mappings")

# The Croissant context, as the specification defines it. A record carries its
# own copy, which is used when present; this is the fallback for one that does
# not, and the authority for which bare terms are Croissant's own.
CROISSANT_TERMS = {
    "citeAs": "cr:citeAs", "column": "cr:column", "data": "cr:data",
    "dataType": "cr:dataType", "examples": "cr:examples",
    "extract": "cr:extract", "field": "cr:field", "fileObject": "cr:fileObject",
    "fileProperty": "cr:fileProperty", "fileSet": "cr:fileSet",
    "format": "cr:format", "includes": "cr:includes",
    "isLiveDataset": "cr:isLiveDataset", "jsonPath": "cr:jsonPath",
    "key": "cr:key", "md5": "cr:md5", "parentField": "cr:parentField",
    "path": "cr:path", "recordSet": "cr:recordSet",
    "references": "cr:references", "regex": "cr:regex",
    "repeated": "cr:repeated", "replace": "cr:replace",
    "separator": "cr:separator", "source": "cr:source",
    "subField": "cr:subField", "transform": "cr:transform",
    "conformsTo": "dct:conformsTo",
}


def croissant_curie(key, context=None):
    """A document key as the mapping table spells it.

    A bare term is Croissant's own when the context (or the specification)
    says so, and otherwise falls to the context's @vocab, which Croissant sets
    to https://schema.org/ -- hence the sc: prefix the table keys on.
    """
    if key.startswith("@"):
        return key
    # An expanded schema.org IRI is the sc: term written out; fold it back so a
    # producer that emits `https://schema.org/identifier` resolves the same as
    # the bare `identifier`.
    for _base in ("https://schema.org/", "http://schema.org/"):
        if key.startswith(_base):
            return "sc:" + key[len(_base):]
    if ":" in key:
        return key
    if isinstance(context, dict):
        bound = context.get(key)
        if isinstance(bound, dict):
            bound = bound.get("@id")
        if isinstance(bound, str) and ":" in bound:
            return bound
    if key in CROISSANT_TERMS:
        return CROISSANT_TERMS[key]
    return "sc:" + key


# --- the table's named transforms -----------------------------------------
#
# Each takes (value, source, rule, target) and returns the CDIF value, or None
# to emit nothing. Most delegate to the shapers that were already here.

def _t_text(value, src, rule, out):
    return value if value not in (None, "", []) else None


def _citation_address(item):
    """The web address of a cited work, or None.

    Its url, its @id, or a name that is itself an address; failing those, a DOI
    in its identifier, resolved at doi.org.
    """
    name = item.get("name")
    for u in (item.get("url"), item.get("@id"), name):
        if isinstance(u, str) and u.startswith(("http://", "https://")):
            return u
    ids = item.get("identifier")
    for ident in ids if isinstance(ids, list) else [ids]:
        if isinstance(ident, dict):
            ident = ident.get("value") or ident.get("url") or ident.get("@id")
        if not isinstance(ident, str):
            continue
        if ident.startswith(("http://", "https://")):
            return ident
        doi = DOI_PATTERN.search(ident)
        if doi:
            return f"https://doi.org/{doi.group(1)}"
    return None


def _t_citation(value, src, rule, out):
    """A cited work -> a schema:LinkRole, the shape CDIF's relatedLink takes.

    The target gives the work's web address when it has one (see
    _citation_address) and its name; a citation that is only prose becomes a
    target with the prose as its schema:name and no schema:url. A work that
    gives neither an address nor a name is not carried.
    """
    links = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, str):
            item = {"name": item}
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        name = name.strip() if isinstance(name, str) else None
        url = _citation_address(item)
        if not url and not name:
            continue
        target = {"@type": ["schema:EntryPoint"]}
        if url:
            target["schema:url"] = url
        if name and name != url:
            target["schema:name"] = name
        links.append({"@type": ["schema:LinkRole"],
                      "schema:linkRelationship": "schema:citation",
                      "schema:target": target})
    return links or None


def _t_iri(value, src, rule, out):
    if isinstance(value, dict):
        return value.get("@id") or value.get("url") or None
    return value or None


def _t_idref(value, src, rule, out):
    got = _t_iri(value, src, rule, out)
    return {"@id": got} if isinstance(got, str) else (value or None)


def _t_date(value, src, rule, out):
    return _normalize_date(value) or value or None


def _t_list(value, src, rule, out):
    return _convert_keywords(src) or None


def _t_langcode(value, src, rule, out):
    got = _t_iri(value, src, rule, out)
    if not isinstance(got, str):
        return None
    tail = got.rstrip("/").rsplit("/", 1)[-1].rsplit("#", 1)[-1]
    return tail or got


def _t_identifier(value, src, rule, out):
    return _convert_identifier(src) or None


def _t_agent(value, src, rule, out):
    if rule["object_id"] == "schema:creator":
        # _convert_creators already returns CDIF's ordered form; hand back the
        # members so the arity rule does the wrapping exactly once.
        got = _convert_creators(src)
        return (got or {}).get("@list") or None
    if rule["object_id"] == "schema:publisher":
        return _convert_publisher(src) or None
    got = [_convert_agent(a) for a in _as_list(value)]
    return [a for a in got if a] or None


def _t_derived(value, src, rule, out):
    """Source datasets a record was derived from, as CDIF nodes.

    Croissant-from-CDIF records carry prov:wasDerivedFrom already, written in
    Croissant's own spelling (@type "CreativeWork", bare name/description).
    Passing that through verbatim leaves untyped nodes CDIF rejects, so it goes
    through the same shaper as sc:isBasedOn.
    """
    return _convert_is_based_on(src) or None


def _t_license(value, src, rule, out):
    """CDIF wants {"@id": ...} references, which _convert_license builds."""
    return _convert_license(src) or None


def _t_funding(value, src, rule, out):
    return _convert_funding(src) or None


def _t_accessflag(value, src, rule, out):
    """Croissant's isAccessibleForFree is a boolean; CDIF wants a statement."""
    if value is True:
        return ["unrestricted"]
    if value is False:
        return ["restricted"]
    return None


def _t_catalog(value, src, rule, out):
    """A data catalog belongs on the CDIF catalog record, not the dataset."""
    for item in _as_list(value):
        if isinstance(item, dict):
            name = item.get("name") or item.get("schema:name")
            url = item.get("url") or item.get("@id")
            node = {"@type": ["schema:DataCatalog"]}
            if name:
                node["schema:name"] = name
            if url:
                node["schema:url"] = url
            if len(node) > 1:
                return node
        elif isinstance(item, str):
            return {"@type": ["schema:DataCatalog"], "schema:name": item}
    return None


def _t_period(value, src, rule, out):
    text = value if isinstance(value, str) else None
    return text or None


def _t_passthrough(value, src, rule, out):
    return None      # handled by the passthrough pass, not by placement


def _convert_agent(agent):
    """Croissant Person/Organization -> CDIF agent (with schema: prefix)."""
    if not isinstance(agent, dict):
        return None
    out = {}
    raw_type = agent.get("@type")
    if raw_type:
        types = _as_list(raw_type)
        prefixed = []
        for t in types:
            if isinstance(t, str) and t.startswith("sc:"):
                prefixed.append(f"schema:{t[3:]}")
            elif isinstance(t, str) and not t.startswith("schema:") and not t.startswith("http"):
                prefixed.append(f"schema:{t}")
            else:
                prefixed.append(t)
        out["@type"] = prefixed

    if agent.get("@id"):
        out["@id"] = agent["@id"]
    name = agent.get("name")
    if name:
        # The CDIF agent shapes require schema:name to be at least 3 characters
        # (cdifd:nameProperty, sh:minLength 3), and sources carry abbreviations
        # like "WB" that fall under it. Pad rather than drop: the abbreviation is
        # the only label the source gives, so losing it would be worse than
        # carrying it in a padded form.
        if isinstance(name, str) and 0 < len(name.strip()) < AGENT_NAME_MIN_LENGTH:
            name = name.strip().ljust(AGENT_NAME_MIN_LENGTH, "_")
        out["schema:name"] = name
    if "email" in agent:
        out["schema:email"] = agent["email"]
    if "affiliation" in agent:
        aff = _convert_agent(agent["affiliation"])
        if aff:
            out["schema:affiliation"] = aff
    # Preserve ORCID-like identifier
    ident = agent.get("identifier") or agent.get("@id")
    if isinstance(ident, str) and ident.startswith("http"):
        out.setdefault("schema:identifier", ident)
    return out if out.get("schema:name") else None


def _convert_creators(croissant):
    """Convert Croissant creator[] to CDIF schema:creator wrapped in @list."""
    raw = croissant.get("creator")
    if not raw:
        return None
    agents = [_convert_agent(a) for a in _as_list(raw)]
    agents = [a for a in agents if a]
    if not agents:
        return None
    return {"@list": agents}


def _convert_publisher(croissant):
    return _convert_agent(croissant.get("publisher"))


def _grant_identifier(value):
    """A grant identifier as the schema:PropertyValue CDIF requires.

    Takes text, a PropertyValue node (bare, sc: or schema: keys) or a bare
    {"@id": ...}. The text, the node's value, or failing that its url or @id,
    becomes schema:value; a web address is also the schema:url. Anything else
    -- a list, a node naming none of those -- is returned as it is, so the
    schema reports it rather than the value disappearing.
    """
    if isinstance(value, (str, int)):
        text, url, scheme = value, None, None
    elif isinstance(value, dict):
        text, url, scheme = (_get(value, key, f"sc:{key}", f"schema:{key}")
                             for key in ("value", "url", "propertyID"))
        if isinstance(url, dict):
            url = url.get("@id")
        if text is None:
            text = url or value.get("@id")
        if url is None and str(value.get("@id")).startswith(("http://", "https://")):
            url = value["@id"]
    else:
        return value
    if text is None:
        return value
    text = str(text)
    if url is None and text.startswith(("http://", "https://")):
        url = text
    node = {"@type": ["schema:PropertyValue"]}
    if scheme:
        node["schema:propertyID"] = _property_id(scheme)
    node["schema:value"] = text
    if url:
        node["schema:url"] = url
    return node


def _grant_per_funder(grant, funders):
    """CDIF's grant takes one funder, so a co-funded grant is written once each.

    Only the first keeps the grant's @id, which cannot name two nodes.
    """
    if not funders:
        return [grant]
    return [{**{k: v for k, v in grant.items() if n == 0 or k != "@id"},
             "schema:funder": funder}
            for n, funder in enumerate(funders)]


_LINK_RE = re.compile(r"(https?://|urn:)\S+")


def _convert_funder(funder):
    """A grant's funder: an agent, or a reference when only a link is given.

    The link may be the value itself or an unnamed node's @id or url. Returns
    None for anything else, which has neither a name nor a web identifier.
    """
    agent = _convert_agent(funder)
    if agent:
        return agent
    link = funder
    if isinstance(funder, dict):
        link = _get(funder, "@id", "url", "sc:url", "schema:url")
        if isinstance(link, dict):
            link = link.get("@id")
    if isinstance(link, str) and _LINK_RE.fullmatch(link):
        return {"@id": link}
    return None


def _convert_funding(croissant):
    """Croissant funding[] -> CDIF schema:funding[]."""
    out = []
    for f in _as_list(croissant.get("funding")):
        if not isinstance(f, dict):
            continue
        item = {"@type": ["schema:MonetaryGrant"]}
        for src, dst in (("name", "schema:name"),
                         ("description", "schema:description")):
            if f.get(src):
                item[dst] = f[src]
        if f.get("identifier"):
            item["schema:identifier"] = _grant_identifier(f["identifier"])
        funders = [agent for agent in
                   map(_convert_funder, _as_list(f.get("funder"))) if agent]
        # CDIF wants a funder, an identifier or a name. A grant given only as
        # prose has no other label.
        if "schema:description" in item and not funders and not item.keys() & {
                "schema:identifier", "schema:name"}:
            item["schema:name"] = item["schema:description"]
        out.extend(_grant_per_funder(item, funders))
    return out or None


# The CDIF shapes accept YYYY-MM through YYYY-MM-DDThh:mm:ss with an optional
# Z/offset -- and no fractional seconds. Sources routinely carry them.
_CDIF_DATE_RE = re.compile(
    r"^[1-2][0-9]{3}-([0][1-9]|[1][0-2])"
    r"(-([0-2][0-9]|[3][0-1])"
    r"(T([0-1][0-9]|[2][0-3])(:[0-5][0-9])?"
    r"(:[0-5][0-9](Z|[+-][0-2][0-9]:[0-5][0-9])?)?)?)?$")


def _normalize_date(value):
    """Coerce a date/datetime string into the form the CDIF shapes accept.

    Drops fractional seconds first, since that is the usual offender, and falls
    back to the plain date then the year-month rather than emitting something
    that will fail validation. Returns None if nothing usable can be salvaged.
    """
    if not isinstance(value, str):
        return value
    v = value.strip()
    if _CDIF_DATE_RE.match(v):
        return v
    # "2017-11-27T17:08:04.7" -> "2017-11-27T17:08:04"
    trimmed = re.sub(r"\.\d+", "", v)
    if _CDIF_DATE_RE.match(trimmed):
        return trimmed
    for length in (10, 7):
        if _CDIF_DATE_RE.match(v[:length]):
            return v[:length]
    return None


def _convert_license(croissant):
    """Pass through the license, or state that it is missing.

    CDIF requires licence / access-conditions information for FAIR reuse, and a
    silent omission is indistinguishable from an oversight. When the source has
    none, emit the OGC nil:missing URI, which says the value is knowably absent.
    """
    lic = croissant.get("license")
    if not lic or lic == OGC_NIL_MISSING:
        return [{"@id": OGC_NIL_MISSING}]
    out = []
    for entry in (lic if isinstance(lic, list) else [lic]):
        if isinstance(entry, str):
            out.append({"@id": entry} if entry.startswith(("http://", "https://"))
                       else entry)
        elif isinstance(entry, dict):
            # Croissant states a licence as a CreativeWork with its own
            # unprefixed keys. Prefer its url -- an IRI a consumer can resolve
            # -- and fall back to the name as a label.
            url = entry.get("url") or entry.get("schema:url")
            name = entry.get("name") or entry.get("schema:name")
            if url:
                out.append({"@id": url})
            elif name:
                out.append(name)
    return out or [{"@id": OGC_NIL_MISSING}]


def _convert_keywords(croissant):
    kw = croissant.get("keywords")
    if not kw:
        return None
    return _as_list(kw)


# ---------------------------------------------------------------------------
# Distribution conversion (FileObjects -> DataDownload / archive hasPart)
# ---------------------------------------------------------------------------

def _parse_content_size(size_str):
    """Croissant contentSize -> CDIF schema:contentSize, a string.

    A size in bytes ('245000 B', '245000 bytes', or a bare '245000', which
    Croissant reads as bytes) becomes the bare byte count, the form CDIF
    prefers. Any other unit is kept as written: turning '2.4 MB' into bytes
    would invent precision the source does not have, and would have to guess
    whether a megabyte is 10^6 or 2^20.
    """
    if size_str is None or str(size_str).strip() == "":
        return None
    text = str(size_str).strip()
    m = re.match(r"^([0-9]+)(?:\.0+)?\s*(B|bytes?)?$", text, re.IGNORECASE)
    if m:
        return m.group(1)
    return text


def _hex_digest(value, nbytes):
    """The digest in hexadecimal, as spdx:checksumValue requires.

    Kaggle writes its MD5 in base64. A value that is not hexadecimal and
    decodes to a digest of the right length is the same digest re-encoded.
    """
    if isinstance(value, str) and not re.fullmatch(r"[0-9a-fA-F]+", value):
        try:
            raw = base64.b64decode(value, validate=True)
        except ValueError:
            return value
        if len(raw) == nbytes:
            return raw.hex()
    return value


def _convert_checksum(fobj):
    """Croissant sha256/md5 -> CDIF spdx:checksum dict, drop nil placeholder."""
    sha = fobj.get("sha256")
    if sha and sha != NIL_SHA256_PLACEHOLDER:
        return {
            "@type": ["spdx:Checksum"],
            "spdx:algorithm": "SHA256",
            "spdx:checksumValue": _hex_digest(sha, 32),
        }
    md5 = fobj.get("md5")
    if md5:
        return {
            "@type": ["spdx:Checksum"],
            "spdx:algorithm": "MD5",
            "spdx:checksumValue": _hex_digest(md5, 16),
        }
    return None


def _safe_local_id(value):
    """A local @id that survives being parsed as RDF.

    Croissant @ids are filenames, and filenames contain spaces:
    "Daily_Cholera_Case and deaths_Data_2022 to 2025.xlsx". A space makes an
    invalid relative IRI, and the failure is silent and total -- the node does
    not merely lose its @id, it disappears from the graph entirely, taking
    every triple about it with it. The JSON still validates, and every
    RDF-based check (SHACL, conformance detection) simply never sees the node.
    One such @id was enough to stop a record being detected as a manifest.

    An absolute IRI is left alone; anything else goes through the same
    sanitizer the rest of this module uses to mint ids.
    """
    if not isinstance(value, str) or "://" in value:
        return value
    return _sanitize_id(value)


def _unescape_url(value):
    r"""Repair a URL that was escaped as if it were being embedded in JSON.

    Two records in the corpus carry
    ``https\:\/\/dataverse.dev1.codata.org/api/access/datafile/62`` -- a
    producer escaped the separators and then wrote the result as the value
    itself. It is not a URL, it fails the CDIF URI pattern, and it resolves to
    nothing.

    Narrow on purpose: only a backslash directly before ``:`` or ``/`` is
    removed, and only when the result looks like an absolute URL. A backslash
    is legal in a URL path, so stripping them wholesale would corrupt honest
    values to tidy up dishonest ones.
    """
    if not isinstance(value, str) or "\\" not in value:
        return value
    repaired = re.sub(r"\\([:/])", r"\1", value)
    return repaired if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", repaired) else value


def _file_object_basic(fobj, is_archive_component=False):
    """Copy the common DataDownload/MediaObject fields from a cr:FileObject."""
    out = {}
    if fobj.get("@id"):
        out["@id"] = _safe_local_id(fobj["@id"])

    name = fobj.get("name")
    if name:
        out["schema:name"] = name

    desc = fobj.get("description")
    if desc:
        out["schema:description"] = desc

    enc = fobj.get("encodingFormat")
    if enc:
        out["schema:encodingFormat"] = [enc] if isinstance(enc, str) else enc

    content_url = _unescape_url(fobj.get("contentUrl"))
    if content_url and content_url != OGC_NIL_INAPPLICABLE:
        out["schema:contentUrl"] = content_url
    elif not is_archive_component:
        # Top-level FileObject without a usable URL: keep placeholder
        if content_url == OGC_NIL_INAPPLICABLE:
            out["schema:contentUrl"] = content_url

    size = _parse_content_size(fobj.get("contentSize"))
    if size:
        out["schema:contentSize"] = size

    cksum = _convert_checksum(fobj)
    if cksum:
        out["spdx:checksum"] = cksum

    # A DataDownload is a MediaObject, so these carry unchanged. They were
    # being dropped: a file's language, its own modification date, and who
    # made it are not the dataset's, and there is nowhere else for them to go.
    lang = fobj.get("inLanguage")
    if lang:
        out["schema:inLanguage"] = lang

    modified = fobj.get("dateModified")
    if modified:
        out["schema:dateModified"] = modified

    creator = fobj.get("creator")
    if creator:
        agents = [_convert_agent(a) or a for a in _as_list(creator)
                  if isinstance(a, (dict, str))]
        # A bare {"@id": ...} survives as a reference rather than being
        # discarded for having no name -- the node it points at is usually
        # described elsewhere in the graph.
        agents = [a for a in agents if a]
        if agents:
            out["schema:creator"] = agents

    return out


def _mark_tabular(node, fobj):
    """A cdi:TabularTextDataSet must declare a physical layout (cdif:isDelimited
    OR cdif:isFixedWidth). Croissant tabular sources are delimited text, so set
    cdif:isDelimited and a csvw:delimiter inferred from encodingFormat (tab for
    TSV, comma otherwise)."""
    if "cdi:TabularTextDataSet" not in (node.get("@type") or []):
        return node
    node.setdefault("cdif:isDelimited", True)
    enc = " ".join(_as_list(fobj.get("encodingFormat") or [])).lower()
    node.setdefault("csvw:delimiter", "\t" if ("tsv" in enc or "tab" in enc) else ",")
    return node


def _convert_distribution(croissant, record_sets_by_file, verbose=False):
    """Convert cr:FileObject inventory into CDIF schema:distribution[].

    Pivots Croissant's flat-with-containedIn pattern into CDIF's
    archive-hasPart pattern.

    Returns the CDIF distribution list. Also returns a mapping
    ``file_id -> distribution_part_ref`` so RecordSet→hasPhysicalMapping can
    attach to the right CDIF node.
    """
    raw = _as_list(croissant.get("distribution", []))
    file_objs = [d for d in raw if isinstance(d, dict)
                 and "FileObject" in str(d.get("@type", ""))]

    # cr:FileSet entries (a glob of files, e.g. Hugging Face parquet shards)
    # become CDIF schema:DataDownload nodes too (handled below), so RecordSet
    # fields whose source is a fileSet still anchor their cdif:hasPhysicalMapping.
    file_sets = [d for d in raw if isinstance(d, dict)
                 and "FileSet" in str(d.get("@type", ""))]
    fo_by_id = {d.get("@id"): d for d in file_objs}
    # A FileObject that exists only as a FileSet's containedIn host (e.g. the HF
    # "repo" tree) need not be emitted as its own distribution; its contentUrl
    # is inherited by the FileSet DataDownload instead.
    fileset_parent_ids = set()
    for fs in file_sets:
        ci = fs.get("containedIn")
        pid = ci.get("@id") if isinstance(ci, dict) else (ci if isinstance(ci, str) else None)
        if pid:
            fileset_parent_ids.add(pid)

    # Group by containedIn parent id (or None for stand-alone files)
    parents = {}  # parent_id -> parent FileObject dict
    children_of = {}  # parent_id -> list of FileObject children
    standalone = []  # FileObjects without a containedIn

    for fo in file_objs:
        contained_in = fo.get("containedIn")
        parent_id = None
        if isinstance(contained_in, dict):
            parent_id = contained_in.get("@id")
        elif isinstance(contained_in, str):
            parent_id = contained_in

        if parent_id:
            children_of.setdefault(parent_id, []).append(fo)
        else:
            # candidate parent OR true standalone
            standalone.append(fo)

    # parents are standalone FileObjects whose @id appears as a containedIn target
    parent_ids = set(children_of.keys())
    real_archives = [fo for fo in standalone if fo.get("@id") in parent_ids]
    plain_files = [fo for fo in standalone
                   if fo.get("@id") not in parent_ids
                   and fo.get("@id") not in fileset_parent_ids]

    cdif_distribution = []
    # node_for_file_id: file @id -> CDIF node (DataDownload or hasPart MediaObject)
    # that owns the cdif:hasPhysicalMapping for fields referencing that file.
    node_for_file_id = {}

    # 1) Stand-alone (non-archive) DataDownloads
    for fo in plain_files:
        dd = _file_object_basic(fo)
        types = ["schema:DataDownload"]
        if fo.get("@id") in record_sets_by_file:
            types.append("cdi:TabularTextDataSet")
        dd["@type"] = types
        _mark_tabular(dd, fo)
        cdif_distribution.append(dd)
        node_for_file_id[fo.get("@id")] = dd

    # 2) Archives + their contained parts
    for archive_fo in real_archives:
        archive_dd = _file_object_basic(archive_fo)
        archive_dd["@type"] = ["schema:DataDownload"]
        # Drop the nil placeholder sha
        # (already handled by _convert_checksum)
        parts = []
        for child in children_of.get(archive_fo.get("@id"), []):
            part = _file_object_basic(child, is_archive_component=True)
            child_types = ["schema:MediaObject"]
            if child.get("@id") in record_sets_by_file:
                child_types.append("cdi:TabularTextDataSet")
            part["@type"] = child_types
            _mark_tabular(part, child)
            parts.append(part)
            node_for_file_id[child.get("@id")] = part

        if parts:
            archive_dd["schema:hasPart"] = parts
        # Ensure encodingFormat application/zip is set for the archive
        ef = archive_dd.get("schema:encodingFormat")
        if not ef:
            archive_dd["schema:encodingFormat"] = ["application/zip"]
        cdif_distribution.append(archive_dd)

    # 3) Orphan children (parent not found among standalone files): keep as
    # bare DataDownloads with a warning.
    for parent_id, children in children_of.items():
        if any(fo.get("@id") == parent_id for fo in real_archives):
            continue
        if verbose:
            print(f"  WARN: containedIn refers to unknown @id {parent_id!r}; "
                  f"emitting {len(children)} child file(s) as standalone")
        for child in children:
            dd = _file_object_basic(child)
            dd["@type"] = ["schema:DataDownload"]
            cdif_distribution.append(dd)
            node_for_file_id[child.get("@id")] = dd

    # 4) FileSets. Two cases, and they are not the same resource at all.
    #
    # A FileSet inside a real archive is a glob within that archive: it has no
    # address of its own, and the "inherit the parent's URL" fallback below
    # would give it the URL of the whole zip -- an address that does not
    # retrieve it. Per the Manifest profile that is an archive part, typed
    # schema:MediaObject and explicitly NOT schema:DataDownload, because there
    # is nothing to download it from.
    #
    # A FileSet whose host is merely a tree (the Hugging Face "repo"
    # FileObject, which holds no FileObject children of its own) is a
    # different thing: the host is not an archive, and inheriting its URL is
    # how the file set becomes reachable.
    archive_by_id = {fo.get("@id"): fo for fo in real_archives}
    archive_dd_by_id = {}
    for dd in cdif_distribution:
        if dd.get("@id") in archive_by_id:
            archive_dd_by_id[dd["@id"]] = dd

    for fs in file_sets:
        ci = fs.get("containedIn")
        pid = ci.get("@id") if isinstance(ci, dict) else (ci if isinstance(ci, str) else None)

        node = _file_object_basic(fs, is_archive_component=pid in archive_dd_by_id)
        inc = fs.get("includes")
        if inc:
            glob = inc if isinstance(inc, str) else ", ".join(_as_list(inc))
            note = f"File set; includes: {glob}"
            node["schema:description"] = (
                f"{node['schema:description']} ({note})" if node.get("schema:description") else note)

        if pid in archive_dd_by_id:
            node["@type"] = ["schema:MediaObject"]
            archive_dd_by_id[pid].setdefault("schema:hasPart", []).append(node)
        else:
            node["@type"] = ["schema:DataDownload"]
            if "schema:contentUrl" not in node:
                parent = fo_by_id.get(pid) if pid else None
                purl = parent.get("contentUrl") if isinstance(parent, dict) else None
                if purl and purl != OGC_NIL_INAPPLICABLE:
                    node["schema:contentUrl"] = purl
            cdif_distribution.append(node)
        node_for_file_id[fs.get("@id")] = node

    return cdif_distribution, node_for_file_id


def _convert_is_based_on(croissant, verbose=False):
    """Map Croissant isBasedOn source(s) to prov:wasDerivedFrom entries.

    isBasedOn names the resource(s) this dataset was derived from — that is
    derivation provenance, which in CDIF is prov:wasDerivedFrom (a CreativeWork
    reference), not a distribution."""
    out = []
    for src in _as_list(croissant.get("isBasedOn", [])):
        if isinstance(src, str):
            out.append({"@id": src})
            continue
        if not isinstance(src, dict):
            continue
        entry = {"@type": ["schema:CreativeWork"]}
        if src.get("@id"):
            entry["@id"] = src["@id"]
        if src.get("name"):
            entry["schema:name"] = src["name"]
        if src.get("description"):
            entry["schema:description"] = src["description"]
        url = src.get("contentUrl") or src.get("url")
        if url:
            entry["schema:url"] = url
        enc = src.get("encodingFormat")
        if enc:
            entry["schema:encodingFormat"] = [enc] if isinstance(enc, str) else enc
        out.append(entry)
    if verbose and out:
        print(f"  isBasedOn -> prov:wasDerivedFrom: {len(out)} source(s)")
    return out


def _representation_groups(nodes):
    """Which of these are representations of one content, and which are not.

    Manifest profile §3.6 against §3.1. Several distributions mean each is a
    complete interchangeable copy and a consumer picks one -- "a document or
    dataset with content encoded in different languages", or the same table
    as CSV and XLSX. schema:hasPart means the parts together make up the
    dataset and no single one gives you the whole.

    The signal is the file name with its extension removed. Nineteen files
    all named BI0104_article.md, all text/markdown, differing only in
    inLanguage, are one article in nineteen languages. Files named
    croissant_snowmelt_flooding_final.json, skos_snowmelt_flooding.json and
    wikilink_snowmelt_flooding.json are three different things.

    Keyed on name rather than description on purpose: in the corpus
    BI0104_article.md and BI0104_keywords.md carry *identical* descriptions,
    so grouping by description merges two genuinely different resources.

    Returns (representation_sets, singles). A set needs two or more members
    that actually differ in language, extension or encoding -- otherwise
    there is no evidence they are alternatives rather than duplicates, and
    the conservative reading is that they are separate parts.

    Deliberately undetectable: a CSV and an XLSX of the same table under
    different base names. Croissant asserts nothing that links them, so
    nothing here can either, and they stay parts.
    """
    groups = {}
    for node in nodes:
        name = node.get("schema:name") or node.get("@id") or ""
        root = name.rsplit(".", 1)[0] if "." in name else name
        groups.setdefault(root.lower(), []).append(node)

    def variant(node):
        name = node.get("schema:name") or ""
        ext = name.rsplit(".", 1)[1].lower() if "." in name else ""
        enc = node.get("schema:encodingFormat")
        enc = tuple(enc) if isinstance(enc, list) else (enc,)
        return (node.get("schema:inLanguage"), ext, enc)

    sets, singles = [], []
    for root, members in groups.items():
        if len(members) > 1 and len({variant(m) for m in members}) > 1:
            sets.append(members)
        else:
            singles.extend(members)
    return sets, singles


def _download_to_resource_part(dd):
    """A CDIF DataDownload as a Manifest resourcePartItem.

    For a Croissant FileObject that no RecordSet draws data from. It is not a
    distribution of this dataset -- a distribution is another downloadable
    form of the SAME content, and a Dutch translation is not another encoding
    of a CSV. It is a member of the package: independently accessible, at its
    own address, differing in content and format from its siblings. That is
    what schema:hasPart on the Dataset means, and the Manifest profile says
    such a part "may carry its own schema:distribution".

    So the node splits in two. What the resource IS -- name, description,
    language, modification date, author -- stays on the part. How you GET it
    -- URL, format, checksum, size -- becomes the part's own distribution.

    Typed schema:CreativeWork: it is in the profile's enumeration, it is true
    of everything a package can hold, and the alternative is inferring Article
    or TextDigitalDocument from a media type, which is a guess.
    """
    part = {"@type": ["schema:CreativeWork"]}
    # Kept as-is, bare filenames included. An @id here is a local reference
    # for pointing at this part from elsewhere in the document, not a claim
    # that it resolves -- a part asserts persistent identity only by carrying
    # schema:identifier. The profile's conceptual model wants every item in
    # the list to have both an ID and a location; this is the ID, schema:url
    # below is the location.
    if dd.get("@id"):
        part["@id"] = dd["@id"]
    for key in ("schema:name", "schema:description", "schema:inLanguage",
                "schema:dateModified", "schema:creator"):
        if dd.get(key):
            part[key] = dd[key]

    access = {"@type": ["schema:DataDownload"]}
    for key in ("schema:contentUrl", "schema:encodingFormat", "spdx:checksum",
                "schema:contentSize"):
        if dd.get(key):
            access[key] = dd[key]
    if len(access) > 1:
        part["schema:distribution"] = [access]

    # A part is a package member because it is independently accessible, so it
    # has to say where. The content URL is that address; without a schema:url
    # the part is an assertion that something exists somewhere.
    url = dd.get("schema:contentUrl")
    if isinstance(url, str) and url.startswith("http"):
        part["schema:url"] = url
    return part


def _has_data_part(dd):
    """True if this distribution node (or any of its archive hasPart items) is
    a data file — i.e. carries cdif:hasPhysicalMapping."""
    if "cdif:hasPhysicalMapping" in dd:
        return True
    return any(isinstance(p, dict) and "cdif:hasPhysicalMapping" in p
               for p in _as_list(dd.get("schema:hasPart", [])))


# ---------------------------------------------------------------------------
# RecordSet / Field -> variableMeasured + hasPhysicalMapping
# ---------------------------------------------------------------------------

def _field_source_file_id(field):
    """Return the @id of the FileObject or FileSet this Field draws from.

    Croissant field sources reference either a single ``fileObject`` (the
    CSV shape Kaggle/OpenML emit) or a ``fileSet`` (a glob of files, e.g.
    Hugging Face's parquet shards). Both anchor the field's physical mapping."""
    src = field.get("source")
    if not isinstance(src, dict):
        return None
    for key in ("fileObject", "fileSet"):
        ref = src.get(key)
        if isinstance(ref, dict):
            return ref.get("@id")
        if isinstance(ref, str):
            return ref
    return None


def _field_extract_column(field):
    """Return the column header name from source.extract.column, if any."""
    src = field.get("source")
    if not isinstance(src, dict):
        return None
    extract = src.get("extract")
    if isinstance(extract, dict):
        return extract.get("column")
    return None


def _field_equivalent_property(field):
    eq = field.get("equivalentProperty")
    if isinstance(eq, str) and eq.startswith("http"):
        return eq
    if isinstance(eq, dict):
        return eq.get("@id")
    return None


def _index_record_sets(croissant):
    """Build a map: source-file-@id -> list of (recordset, [fields])."""
    out = {}  # file_id -> list of (rs_dict, [field_dicts])
    for rs in _as_list(croissant.get("recordSet", [])):
        if not isinstance(rs, dict):
            continue
        fields = _as_list(rs.get("field", []))
        # Group fields by their source file. The common case is one file per
        # RecordSet, but we handle multi-source defensively.
        by_file = {}
        for fld in fields:
            if not isinstance(fld, dict):
                continue
            fid = _field_source_file_id(fld)
            by_file.setdefault(fid, []).append(fld)

        for fid, flds in by_file.items():
            out.setdefault(fid, []).append((rs, flds))
    return out


def _convert_fields_to_cdif(record_sets_by_file, node_for_file_id, verbose=False):
    """For each file with attached fields, build (variableMeasured[], per-file
    hasPhysicalMapping[]). Returns:
      (vars_list, mappings_by_file_id)
    """
    variables = []
    seen_var_ids = set()
    mappings_by_file_id = {}
    field_ref_to_var_id = {}   # Croissant field @id/name -> CDIF variable @id

    for fid, rs_groups in record_sets_by_file.items():
        if fid is None:
            if verbose:
                print("  WARN: RecordSet fields with no source.fileObject — "
                      "skipping (no CDIF anchor)")
            continue
        if fid not in node_for_file_id:
            if verbose:
                print(f"  WARN: RecordSet references unknown FileObject "
                      f"{fid!r}; skipping its fields")
            continue

        mappings = []
        # A column of a delimited text file is a cdif:TextMapping; a field read
        # from any other file (Parquet, a fileSet) is a plain cdif:PhysicalMapping.
        file_types = node_for_file_id[fid].get("@type") or []
        mapping_type = ("cdif:TextMapping" if "cdi:TabularTextDataSet" in file_types
                        else "cdif:PhysicalMapping")
        # Concatenate all field groups (one per RecordSet for this file)
        all_fields = [f for _rs, flds in rs_groups for f in flds]

        for ordinal, fld in enumerate(all_fields, start=1):
            fname = fld.get("name") or f"field_{ordinal}"
            var_id = _slug_var_id(fname)
            suffix = ordinal
            # Tables repeat column names ("id"), and ordinals restart per file.
            while var_id in seen_var_ids:
                var_id = f"{_slug_var_id(fname)}_{suffix}"
                suffix += 1
            seen_var_ids.add(var_id)
            # Record both the field name and its @id so a reference to either
            # can be resolved back to this variable (FAIR2 uses this map).
            field_ref_to_var_id[fname] = var_id
            if fld.get("@id"):
                field_ref_to_var_id[fld["@id"]] = var_id

            var_node = {
                "@id": var_id,
                "@type": ["schema:PropertyValue", "cdi:InstanceVariable"],
                "schema:name": fname,
            }
            desc = fld.get("description")
            if desc:
                var_node["schema:description"] = desc

            eq = _field_equivalent_property(fld)
            if eq:
                var_node["schema:propertyID"] = [_property_id(eq)]

            # Croissant dataType -> current cdif: shape: a single-valued
            # cdif:physicalDataType (xsd token) on the variable, plus the
            # intended-type IRI. No cdi:ValueDomain wrapper.
            dtype = fld.get("dataType")
            if dtype:
                if isinstance(dtype, list):
                    dtype = dtype[0] if dtype else None
                xsd_type = DATATYPE_INVERSE.get(dtype, "xsd:string")
                var_node["cdif:physicalDataType"] = xsd_type
                var_node["cdif:hasIntendedDataType"] = {
                    "@id": _XSD_IRI.get(xsd_type, "https://www.w3.org/TR/xmlschema-2/#string")
                }

            variables.append(var_node)

            # Physical-mapping shape: @type, cdif:index (column ordinal),
            # cdif:physicalDataType (storage token), cdif:formatsInstanceVariable
            # (link to the variable). No cdif:locator.
            mapping = {
                "@type": [mapping_type],
                "cdif:index": ordinal,
                "cdif:formatsInstanceVariable": {"@id": var_id},
            }
            if dtype:
                mapping["cdif:physicalDataType"] = DATATYPE_INVERSE.get(dtype, "xsd:string")
            mappings.append(mapping)

        if mappings:
            mappings_by_file_id[fid] = mappings

    return variables, mappings_by_file_id, field_ref_to_var_id


def _foreign_key_target(value):
    """The field a cr:Field.references points at.

    Croissant writes it as {"field": {"@id": ...}}; older and hand-written
    documents use a bare {"@id": ...} or a plain string.
    """
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return None
    inner = _get(value, "field", "cr:field")
    if isinstance(inner, dict):
        return inner.get("@id")
    if isinstance(inner, str):
        return inner
    return value.get("@id")


def _component_position(var_id, position):
    return {"@type": ["cdi:ComponentPosition"],
            "cdif:indexes": {"@id": var_id},
            "cdif:value": position}


def _primary_key_id(variables):
    # "-" never occurs in a variable @id, so this cannot collide with one.
    return f"{variables[0]}-primarykey"


def _key_node(variables):
    """A cdif:PrimaryKey over these variables, in order."""
    return {"@type": ["cdif:PrimaryKey"],
            "cdif:isComposedOf": [_component_position(var_id, position)
                                  for position, var_id in enumerate(variables, 1)]}


def _table_columns(record_sets_by_file, mappings_by_file_id):
    """One column per variable: (file id, RecordSet, Field, variable @id).

    The mappings were built from these fields in this order. Resolving through
    them, not through bare names, keeps same-named columns of two tables apart.
    """
    columns = []
    for fid, mappings in mappings_by_file_id.items():
        fields = [(rs, f) for rs, flds in record_sets_by_file[fid] for f in flds]
        for (rs, fld), mapping in zip(fields, mappings):
            columns.append((fid, rs, fld,
                            mapping["cdif:formatsInstanceVariable"]["@id"]))
    return columns


def _column_resolver(columns):
    """A function from a field reference to the one column it names, or None.

    A reference is a field @id, or "field" or "recordset/field" when only one
    of these columns answers to it.
    """
    by_id = {c[2]["@id"]: c for c in columns if c[2].get("@id")}
    by_name = {}
    for column in columns:
        rs, name = column[1], column[2].get("name")
        for alias in {name, f"{rs.get('@id')}/{name}", f"{rs.get('name')}/{name}"}:
            by_name.setdefault(alias, []).append(column)

    def resolve(ref):
        if isinstance(ref, dict):
            ref = ref.get("@id")
        if ref in by_id:
            return by_id[ref]
        hits = by_name.get(ref, [])
        return hits[0] if len(hits) == 1 else None

    return resolve


def _declared_keys(columns):
    """id(RecordSet) -> (file id, key variables), from cr:RecordSet.key.

    A key counts only if all of it resolves to columns of that RecordSet in one
    file; part of a key identifies nothing.
    """
    by_record_set = {}
    for column in columns:
        by_record_set.setdefault(id(column[1]), []).append(column)
    keys = {}
    for rs_id, own in by_record_set.items():
        resolve = _column_resolver(own)
        declared = [resolve(ref) for ref in _as_list(own[0][1].get("key"))]
        if declared and all(declared) and len({c[0] for c in declared}) == 1:
            keys[rs_id] = (declared[0][0], [c[3] for c in declared])
    return keys


def _convert_data_structures(record_sets_by_file, columns, verbose=False):
    """Croissant keys and references -> a cdi:WideDataStructure per table.

    Croissant states a foreign key flat, on the field: these values reference
    that field's. CDIF states it on the data structure, and the target is a key
    rather than a field: cdif:hasForeignKey holds a cdif:ForeignKey whose
    cdif:isComposedOf lists the referencing variable and whose
    cdif:references names a cdif:PrimaryKey. So both ends need a structure
    -- the referencing file, and the referenced one, whose structure holds that
    key as cdif:hasPrimaryKey. In a dataset of several tables a declared key
    has no other place either (see _convert_primary_key), so every keyed file
    gets a structure.

    cdi:DataStructure is abstract, and every layout must list its components.
    A Croissant table is wide: one component per variable of the file, a
    cdi:IdentifierComponent for a key field and a cdi:MeasureComponent for any
    other, a foreign key column included.

    The referenced key is the target RecordSet's declared key. A target
    RecordSet with no key gets one made of the referenced field, provided only
    one of its fields is referenced anywhere. Anything else cannot be stated
    and is skipped with a warning: a reference to part of a composite key, to a
    field other than the declared key, or to either of two fields of a keyless
    RecordSet; and a second key in one file (a structure has one primary key).

    Returns {file id: structure}. Runs after the field loop because a reference
    routinely points into a RecordSet processed later.
    """
    def warn(message):
        if verbose:
            print(f"  WARN: {message}")

    resolve = _column_resolver(columns)

    # (source column, target column) for every reference with variables at both
    # ends. A RecordSet with inline cr:data has no file and so no variables --
    # every reference in the current corpus points into one. Dropping the key is
    # right; dropping it silently is not.
    by_field = {id(c[2]): c for c in columns}
    references = []
    for rs_groups in record_sets_by_file.values():
        for _rs, fields in rs_groups:
            for fld in fields:
                target_ref = _foreign_key_target(
                    _get(fld, "references", "cr:references"))
                if not target_ref:
                    continue
                source, target = by_field.get(id(fld)), resolve(target_ref)
                if source and target:
                    references.append((source, target))
                else:
                    warn(f"cannot resolve foreign key {fld.get('@id')!r} -> "
                         f"{target_ref!r}; skipping")

    declared = _declared_keys(columns)
    record_sets = {id(c[1]): c[1] for c in columns}
    for rs_id, rs in record_sets.items():
        if rs.get("key") and rs_id not in declared:
            warn(f"key of RecordSet {rs.get('@id')!r} does not resolve to "
                 f"fields of one file; skipping")

    # id(RecordSet) -> (file id, key variables), declared or inferred
    keys = dict(declared)
    referenced = {}     # keyless RecordSet -> the columns references name
    for _source, target in references:
        if not target[1].get("key"):
            referenced.setdefault(id(target[1]), set()).add((target[0], target[3]))
    for rs_id, targets in referenced.items():
        if len(targets) == 1:
            fid, var_id = next(iter(targets))
            keys[rs_id] = (fid, [var_id])

    primary = {}        # file id -> key variables
    foreign = {}        # file id -> [ForeignKey]
    for source, target in references:
        fid, key = keys.get(id(target[1]), (None, None))
        if key != [target[3]] or primary.setdefault(fid, key) != key:
            warn(f"foreign key {source[2].get('@id')!r} -> "
                 f"{target[2].get('@id')!r}: the target is not, by itself, the "
                 f"primary key of its table; skipping")
            continue
        foreign.setdefault(source[0], []).append({
            "@type": ["cdif:ForeignKey"],
            "cdif:isComposedOf": [_component_position(source[3], 1)],
            "cdif:references": {"@id": _primary_key_id(key)},
        })

    if len(record_sets) > 1:
        for rs_id, (fid, key) in declared.items():
            if primary.setdefault(fid, key) != key:
                warn(f"key of RecordSet {record_sets[rs_id].get('@id')!r}: its "
                     f"file already has another primary key; skipping")

    structures = {}
    for fid in dict.fromkeys(c[0] for c in columns):
        if fid not in primary and fid not in foreign:
            continue
        file_keys = [key for key_fid, key in keys.values() if key_fid == fid]
        identifiers = {var_id for key in file_keys for var_id in key}
        structure = {
            "@type": ["cdi:WideDataStructure"],
            "cdif:hasDataStructureComponent": [{
                "@type": ["cdi:IdentifierComponent" if column[3] in identifiers
                          else "cdi:MeasureComponent"],
                "cdif:isDefinedByRepresentedVariable": {"@id": column[3]},
            } for column in columns if column[0] == fid],
        }
        key = primary.get(fid) or (file_keys[0] if file_keys else None)
        if key:
            structure["cdif:hasPrimaryKey"] = {
                "@id": _primary_key_id(key), **_key_node(key)}
        if fid in foreign:
            structure["cdif:hasForeignKey"] = foreign[fid]
        structures[fid] = structure
    return structures


def _convert_primary_key(columns, structures):
    """Croissant cr:RecordSet.key -> dataset-level cdif:hasPrimaryKey.

    That key identifies each data instance of the dataset, so it is written only
    when the dataset is a single table. With several, each key sits on its own
    table's data structure. A key the structure already holds is referenced, not
    written twice.
    """
    keys = _declared_keys(columns)
    if len({id(c[1]) for c in columns}) != 1 or not keys:
        return None
    (fid, variables), = keys.values()
    if fid in structures:
        return {"@id": _primary_key_id(variables)}
    return _key_node(variables)


# ---------------------------------------------------------------------------
# Main conversion
# ---------------------------------------------------------------------------

# Built once: reading and indexing the table on every record would be waste.
def _t_structural(value, source, rule, target):
    """Placed by a builder, not by the table pass.

    The row still carries the real target -- it is the mapping, and the only
    written record of where the value lands. What it cannot do is place it:
    `sc:includedInDataCatalog` is legal only inside `schema:subjectOf`, and the
    catalog record does not exist yet when the root pass runs. Naming the
    transform keeps the row from reading as an unimplemented mapping.
    """
    return None


def _t_agent_part(value, source, rule, target):
    """A property of an agent, not of the dataset.

    The row exists to document the agent sub-mapping -- sc:name, sc:url,
    sc:email and friends on a Person or Organization. The values are shaped by
    `_convert_agent` when the agent itself is converted, so there is nothing
    for the row to place, and it deliberately places nothing. Naming the
    transform rather than leaving the cell blank is what keeps the row from
    looking like an unfinished mapping.
    """
    return None


def _t_passthrough(value, source, rule, target):
    """Croissant property CDIF has no term for; keep it verbatim.

    Placing nothing is the point: a row that consumes nothing leaves the key
    for the converter's passthrough loop, which copies it and merges its
    prefix into the output @context. JSON-LD is open-world, so an unmapped
    property in its own namespace stays valid and stays readable.
    """
    return None


CROISSANT_TO_CDIF = _engine.MappingSet(
    os.path.join(_MAPPINGS, "croissant-to-cdif.sssom.tsv"),
    os.path.join(_MAPPINGS, "croissant-aliases.sssom.tsv"),
    transforms={
        "structural": _t_structural, "agent-part": _t_agent_part, "passthrough": _t_passthrough,
        "": _t_text, "text": _t_text, "iri": _t_iri, "idref": _t_idref,
        "citation": _t_citation,
        "date": _t_date, "list": _t_list, "langcode": _t_langcode,
        "identifier": _t_identifier, "license": _t_license,
        "derived": _t_derived, "agent": _t_agent, "funding": _t_funding,
        "accessflag": _t_accessflag, "catalog": _t_catalog, "period": _t_period,
    },
    # How CDIF wants each target shaped. Its own schema decides this, not the
    # Croissant correspondence, so it lives here rather than in the table.
    arity={
        "schema:license": "array",
        "schema:conditionsOfAccess": "array",
        "schema:keywords": "array",
        "schema:contributor": "array",
        "schema:funding": "array",
        "schema:temporalCoverage": "array",
        "schema:distribution": "array",
        "schema:variableMeasured": "array",
        "schema:relatedLink": "array",
        "schema:alternateName": "array",
        "schema:sameAs": "array",
        "prov:wasGeneratedBy": "array",
        "prov:wasDerivedFrom": "array",
        "schema:creator": "ordered",
    },
)

# Source properties the table claims for the dataset, so the passthrough pass
# knows what has already been dealt with.
DATASET_CLASSES = ("sc:Dataset",)


def convert(croissant, verbose=False):
    """Convert a Croissant JSON-LD dict to a CDIF DataDescription JSON-LD dict."""

    # Sanity check — accept Croissant 1.0 or 1.1
    src_conforms = croissant.get("conformsTo")
    if src_conforms not in CROISSANT_SOURCE_URIS and verbose:
        print(f"  NOTE: input conformsTo is {src_conforms!r}; "
              f"expected one of {CROISSANT_SOURCE_URIS!r}")

    # Merge any prefix declarations from the source Croissant @context that
    # CDIF_CONTEXT doesn't already cover (needed when pass-through properties
    # like prov:wasGeneratedBy reference IRIs under custom prefixes).
    ctx = deepcopy(CDIF_CONTEXT)
    src_ctx = croissant.get("@context")
    if isinstance(src_ctx, dict):
        for k, v in src_ctx.items():
            if k.startswith("@"):
                continue
            if k in ctx:
                continue
            # Only carry simple "prefix": "IRI" mappings (the kind needed for
            # IRI compaction). Skip complex term objects from Croissant.
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                ctx[k] = v

    out = {
        "@context": ctx,
        "@type": ["schema:Dataset"],
    }

    # Root @id: prefer DOI URL, then source @id, then a synthetic placeholder.
    _doi_value, _doi_url = _extract_doi(croissant)
    if _doi_url:
        out["@id"] = _doi_url
    elif croissant.get("@id"):
        out["@id"] = croissant["@id"]
    elif croissant.get("url"):
        out["@id"] = croissant["url"]
    else:
        out["@id"] = "_:dataset"

    # ---- Dataset-level fields, from the mapping table --------------------
    # croissant-to-cdif.sssom.tsv decides these. The blocks that follow only
    # handle what a table cannot say: what to do when the source is silent
    # about something CDIF requires.
    _src_ctx = croissant.get("@context") if isinstance(croissant.get("@context"), dict) else None
    _changes = []
    _consumed = CROISSANT_TO_CDIF.apply(
        croissant, out, DATASET_CLASSES, _changes,
        curie_of=lambda k: croissant_curie(k, _src_ctx))

    # A DOI is often only available inside citeAs, which the table cannot
    # reach: it is parsed out of prose, not mapped from a property.
    if "schema:identifier" not in out:
        _ident = _convert_identifier(croissant)
        if _ident:
            out["schema:identifier"] = _ident

    # CDIF asks for a licence and a silent omission cannot be told from an
    # oversight, so say it is knowably absent.
    if not out.get("schema:license"):
        _lic = _convert_license(croissant)
        if _lic:
            out["schema:license"] = _lic

    # Fallback dateModified: CDIF discovery requires it; when the source omits
    # dateModified, fall back to datePublished, then dateCreated, and finally to
    # the conversion date. That last step does fabricate a value -- a deliberate
    # choice, since an absent dateModified fails validation outright and the
    # conversion date is at least true of this serialization.
    if "schema:dateModified" not in out:
        for alt in ("datePublished", "dateCreated"):
            if croissant.get(alt):
                out["schema:dateModified"] = croissant[alt]
                if verbose:
                    print(f"  FALLBACK: schema:dateModified <- {alt}")
                break
        else:
            out["schema:dateModified"] = _date.date.today().isoformat()
            if verbose:
                print("  FALLBACK: schema:dateModified <- conversion date "
                      f"({out['schema:dateModified']}); source carried no date")

    # Whatever the date came from -- source, fallback or conversion date --
    # it has to match the shape's pattern to be worth emitting.
    if "schema:dateModified" in out:
        fixed = _normalize_date(out["schema:dateModified"])
        if fixed != out["schema:dateModified"] and verbose:
            print(f"  NORMALIZED: schema:dateModified {out['schema:dateModified']!r}"
                  f" -> {fixed!r}")
        if fixed:
            out["schema:dateModified"] = fixed
        else:
            out["schema:dateModified"] = _date.date.today().isoformat()

    version = croissant.get("version")
    if version and version != CROISSANT_VERSION_PLACEHOLDER:
        out["schema:version"] = version

    # Plain schema:identifier value: some producers emit `identifier` (or the
    # expanded `https://schema.org/identifier` key) carrying a bare string/code
    # or a PropertyValue rather than a DOI in citeAs.
    if "schema:identifier" not in out:
        for _k in ("identifier", "https://schema.org/identifier",
                   "http://schema.org/identifier"):
            _v = croissant.get(_k)
            if isinstance(_v, str) and _v.strip():
                out["schema:identifier"] = _v
                if verbose:
                    print(f"  schema:identifier <- {_k} = {_v!r}")
                break
            if isinstance(_v, (dict, list)):
                out["schema:identifier"] = _v
                break

    # Fallback identifier (prototype): CDIF discovery requires schema:identifier,
    # but most HF/Kaggle/OpenML records expose no DOI. Use the dataset's
    # landing-page URL (or @id) as a stable identifier so the record is usable;
    # a curator can replace it with a DOI later.
    if "schema:identifier" not in out:
        fallback_id = croissant.get("url") or croissant.get("@id")
        if isinstance(fallback_id, str) and fallback_id.startswith("http"):
            out["schema:identifier"] = fallback_id
            if verbose:
                print(f"  FALLBACK: schema:identifier <- {fallback_id} (no DOI in source)")

    # ---- Distribution + RecordSet ----------------------------------------
    record_sets_by_file = _index_record_sets(croissant)
    cdif_distribution, node_for_file_id = _convert_distribution(
        croissant, record_sets_by_file, verbose=verbose)

    variables, mappings_by_file, _ = _convert_fields_to_cdif(
        record_sets_by_file, node_for_file_id, verbose=verbose)

    # Attach hasPhysicalMapping arrays to the right nodes (current cdif: name)
    for fid, mappings in mappings_by_file.items():
        node = node_for_file_id.get(fid)
        if node is not None:
            node["cdif:hasPhysicalMapping"] = mappings

    # Foreign keys live on a data structure, which the file's node attaches via
    # cdif:isStructuredBy. The record gains data_structure conformance --
    # detect_conformance reads that from the content; nothing declares it here.
    columns = _table_columns(record_sets_by_file, mappings_by_file)
    structures = _convert_data_structures(
        record_sets_by_file, columns, verbose=verbose)
    for fid, structure in structures.items():
        node_for_file_id[fid]["cdif:isStructuredBy"] = structure

    # A FileObject that no RecordSet draws data from is not a distribution of
    # this dataset — a distribution is another downloadable form of the same
    # content — but it is still a member of the package, independently
    # accessible at its own address. That is Dataset-level schema:hasPart.
    #
    # BUT only split when the dataset actually has at least one described data
    # file: if NO file has a RecordSet, the file(s) are still the data (just
    # undescribed) and stay as distribution.
    if cdif_distribution:
        data_file_ids = set(record_sets_by_file.keys())
        has_data = bool(data_file_ids) or any(_has_data_part(dd)
                                              for dd in cdif_distribution)
        data_dist, parts = [], []
        for dd in cdif_distribution:
            is_data = _has_data_part(dd) or dd.get("@id") in data_file_ids
            (data_dist if (is_data or not has_data) else parts).append(dd)
        # Of what is left over, some are alternative representations of one
        # content (§3.6 -- more distributions) and the rest are package
        # members (§3.1 -- schema:hasPart).
        rep_sets, members = _representation_groups(parts)
        for group in rep_sets:
            data_dist.extend(group)
        if data_dist:
            out["schema:distribution"] = data_dist
        if members:
            out["schema:hasPart"] = [_download_to_resource_part(dd) for dd in members]
            # a dataset with parts of its own is also a collection (Manifest profile)
            out["@type"] = ["schema:Dataset", "schema:Collection"]
        if verbose:
            print(f"  distribution split: {len(data_dist)} distribution(s) "
                  f"({sum(len(g) for g in rep_sets)} of them alternative "
                  f"representations), {len(members)} package member(s)")
    if variables:
        out["schema:variableMeasured"] = variables

    # RecordSet primary key -> cdif:hasPrimaryKey
    primary_key = _convert_primary_key(columns, structures)
    if primary_key:
        out["cdif:hasPrimaryKey"] = primary_key

    # ---- Pass-through properties (preserved by the forward converter) ----
    PASS_THROUGH = [
        "prov:wasGeneratedBy",
        "prov:wasDerivedFrom",
        "dqv:hasQualityMeasurement",
        "schema:spatialCoverage",
        "schema:temporalCoverage",
        "schema:measurementTechnique",
        "schema:contributor",
        "schema:subjectOf",
        "odrl:hasPolicy",
    ]
    for key in PASS_THROUGH:
        if key in croissant:
            value = croissant[key]
            # CDIF wants a list even of one period; Croissant may carry it bare.
            out[key] = (_as_list(value) if key == "schema:temporalCoverage"
                        else value)

    # ---- Conformance stub (CDIF subjectOf / CatalogRecord) ---------------
    # @type includes schema:Dataset so the CDIF frame keeps the block
    # (CDIF-frame-2026.jsonld filters subjectOf on @type: schema:Dataset).
    if "schema:subjectOf" not in out:
        # Current CDIF catalog-record shape: a schema:Dataset bearing
        # schema:additionalType "dcat:CatalogRecord", schema:about pointing at
        # the described dataset, and dcterms:conformsTo profile URIs.
        # dcterms:conformsTo is derived from the record's actual content by
        # detect_conformance (presence ASK + per-class content SHACL), so the
        # record claims exactly the profiles it satisfies — e.g. data_description
        # only when InstanceVariable-typed variables are present, manifest when an
        # archive distribution carries hasPart files.
        subject_of = {
            "@type": ["schema:Dataset"],
            "schema:additionalType": [{"@id": "dcat:CatalogRecord"}],
            "schema:about": {"@id": out["@id"]},
        }
        # The metadata record needs its own URI: SHACL's
        # metadataIdentifierProperty asks for it, and a blank node cannot be
        # cited or dereferenced from outside the file. Same convention as the
        # building-block examples -- the resource IRI with "/metadata" appended
        # -- and only when there is an absolute IRI to derive it from.
        dataset_id = out.get("@id", "")
        if dataset_id.startswith(("http://", "https://", "urn:")):
            subject_of["@id"] = dataset_id.rstrip("/") + "/metadata"
        date_modified = croissant.get("dateModified")
        if date_modified:
            subject_of["schema:sdDatePublished"] = date_modified
        # The catalog a dataset sits in describes the metadata record, not the
        # dataset, and schema:includedInDataCatalog is legal only here. The
        # source's own node is reshaped: Croissant writes it with sc: types and
        # bare name/url keys, which are not CDIF terms.
        _catalog = _t_catalog(croissant.get("includedInDataCatalog"),
                              croissant, {}, out)
        if _catalog:
            subject_of["schema:includedInDataCatalog"] = _catalog
        out["schema:subjectOf"] = subject_of

        if HAS_DETECT:
            uris = detect_conformance(out, verbose=verbose)
            apply_conformance(out, uris)
        else:
            # Fallback when detect_conformance / rdflib is unavailable: the prior
            # heuristic (core + discovery, plus data_description iff variables).
            conforms = list(CDIF_CORE_DISCOVERY_CONFORMS_TO)
            if variables:
                conforms.append(CDIF_DATA_DESCRIPTION_CONFORMS_TO)
            subject_of["dcterms:conformsTo"] = [{"@id": uri} for uri in conforms]
        if verbose:
            got = [c.get("@id") for c in
                   out["schema:subjectOf"].get("dcterms:conformsTo", [])]
            print(f"  conformsTo: {got}")
    # ---- Traceability: where did this come from --------------------------
    source_uri = src_conforms if src_conforms in CROISSANT_SOURCE_URIS else CROISSANT_SOURCE_URI
    source_version = source_uri.rsplit("/", 1)[-1]
    out.setdefault("prov:wasDerivedFrom", []).append(
        {"@type": ["schema:CreativeWork"],
         "schema:name": f"Croissant {source_version}",
         "schema:url": source_uri,
         "schema:description": f"Converted from Croissant {source_version} JSON-LD"}
    )

    if verbose:
        print(f"  distribution: {len(cdif_distribution)} entr(ies)")
        print(f"  variableMeasured: {len(variables)} InstanceVariable(s)")
        attached_files = sum(1 for n in node_for_file_id.values()
                             if "cdif:hasPhysicalMapping" in n)
        print(f"  cdif:hasPhysicalMapping attached to {attached_files} file(s)")

    # A source prefix that nothing in the record uses is dropped. Croissant
    # binds some prefixes CDIF pins to another namespace (wd: is wikidata.org/wiki/
    # there and wikidata.org/entity/ in CDIF), and an unused binding would fail
    # that pin for nothing.
    used = json.dumps({k: v for k, v in out.items() if k != "@context"})
    for prefix in [p for p in ctx if p not in CDIF_CONTEXT and '"%s:' % p not in used]:
        del ctx[prefix]

    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Convert Croissant JSON-LD to CDIF DataDescription JSON-LD.")
    parser.add_argument("input", help="Path to Croissant JSON-LD input")
    parser.add_argument("-o", "--output", default=None,
                        help="Output path (default: stdout)")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="Print conversion details")
    args = parser.parse_args(argv)

    with open(args.input, "r", encoding="utf-8") as f:
        croissant = json.load(f)

    if args.verbose:
        print(f"Reading: {args.input}")
        print(f"  source name: {croissant.get('name')!r}")

    cdif = convert(croissant, verbose=args.verbose)

    text = json.dumps(cdif, indent=2, ensure_ascii=False)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
        if args.verbose:
            print(f"Wrote: {args.output}")
    else:
        sys.stdout.write(text)
        sys.stdout.write("\n")


if __name__ == "__main__":
    main()
