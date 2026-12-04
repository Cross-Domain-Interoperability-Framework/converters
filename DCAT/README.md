# DCAT to CDIF Conversion

Tools for converting [DCAT](https://www.w3.org/TR/vocab-dcat-3/) metadata to CDIF-conformant [schema.org](http://schema.org/) JSON-LD.

## Background

Many institutional and government data catalogs publish metadata using the W3C DCAT vocabulary (often serialized as JSON-LD with Dublin Core and FOAF terms). CDIF uses schema.org as its primary vocabulary. The property mappings between DCAT and schema.org are documented in the [CDIF DCAT implementation guide](https://cross-domain-interoperability-framework.github.io/cdifbook/metadata/dcat/), which draws on the W3C DXWG group's alignment work.

This converter enables DCAT catalog records to be consumed by CDIF-aware tools by translating DCAT/Dublin Core properties to their schema.org equivalents while preserving any unmapped properties (open-world assumption).

## Example corpora

| Directory | What |
|---|---|
| [`dcat-examples/`](dcat-examples/) | 783 upstream files — DCAT-AP, its extensions and national derivatives, DCAT-US 3.0 and 1.1/POD, CKAN fixtures. Mixed purpose: catalogs, data services, vocabularies, SHACL shapes, fragments. |
| [`dcatExamplesOK/`](dcatExamplesOK/) | The 238 of those that actually **describe a `dcat:Dataset`**, selected structurally (rdflib for RDF; POD JSON matched on its `dataset` array), plus `psdi/`: the PSDI Resource Catalogue (one DCAT JSON-LD catalog, 50 datasets). |
| [`cdifOK/`](cdifOK/) | 289 CDIF records: 239 converted from the upstream examples by [`build_corpus.py`](build_corpus.py), and the 50 in `cdifOK/psdi/` made directly with `dcat_to_cdif.py` (see [PSDI](#example-psdi-resource-catalogue)). All are CDIF-core conformant, 47 of them discovery too, and each validates against the profile it declares. |

Each has a `README.md` and an `INDEX.json` recording provenance.

**`-frag`** marks a record whose content does not meet CDIF core — it declares **no**
`dcterms:conformsTo` rather than claiming a profile it does not satisfy. The corpus
currently has **none**: CDIF core requires a `schema:identifier`, and a DCAT dataset always
carries one — its own URI, the subject of `<> a dcat:Dataset` that becomes the record
`@id`, is used as `schema:identifier` when the source gives neither `dcterms:identifier`
nor `adms:identifier`. Many DCAT-AP specification examples are otherwise single-feature
fragments (a title, a description, one extension property), so before that fallback most
of the corpus was `-frag`.

**Merging.** The corpus ships many examples in more than one serialization (79 such
groups in the current build; see [`cdifOK/README.md`](cdifOK/README.md)), and most are
**not the same graph** — the `.ttl` and `.jsonld` carry different
triples upstream. All serializations of one logical example are parsed into a single
graph and converted once, so the converter sees the union.

## DCAT profiles and flavours the mapping covers

The mapping table was built and exercised against examples from the base vocabulary and
the profile family below — the W3C DCAT 3 core, the European DCAT-AP line with its
domain and national extensions, and the US line (DCAT-US 3.0 and the legacy Project Open
Data JSON it supersedes). Each has a subdirectory under
[`dcatExamplesOK/`](dcatExamplesOK/) (see that directory's `README.md` for per-profile
counts). The converter maps every profile-specific term the corpus uses; a term with no
CDIF home is preserved (open world), and each profile's namespace is declared in
[`../mappings/dcat-to-cdif.sssom.yml`](../mappings/dcat-to-cdif.sssom.yml)'s `curie_map`.

| Profile | Corpus dir | Namespace / key IRI | Reference |
|---|---|---|---|
| **W3C DCAT 3** (base vocabulary) | — (all) | `http://www.w3.org/ns/dcat#` | <https://www.w3.org/TR/vocab-dcat-3/> |
| **DCAT-AP** 3.0.1 (core) | `01-dcat-ap/3.0.1-core` | `http://data.europa.eu/r5r/` (`dcatap:`) | <https://semiceu.github.io/DCAT-AP/releases/3.0.1/> |
| **DCAT-AP HVD** (High-Value Datasets) | `01-dcat-ap/3.0.0-hvd` | `http://data.europa.eu/it6/` (`it6:`) | <https://semiceu.github.io/DCAT-AP/releases/3.0.0-hvd/> |
| **GeoDCAT-AP** | `02-geodcat-ap` | (GeoDCAT-AP terms; INSPIRE) | <https://semiceu.github.io/GeoDCAT-AP/releases/3.1.0/> |
| **mobilityDCAT-AP** 1.1.0 | `03-mobilitydcat-ap-1.1.0` | `https://w3id.org/mobilitydcat-ap#` (`mdcat:`) | <https://mobilitydcat-ap.github.io/mobilityDCAT-AP/releases/> |
| **HealthDCAT-AP** | `04-healthdcat-ap` | `http://healthdataportal.eu/ns/health#` (`healthdcat:`) | <https://healthdcat-ap.github.io/> |
| **MLDCAT-AP** 3.1.0 | `05-mldcat-ap-3.1.0` | (MLDCAT-AP terms) | <https://semiceu.github.io/MLDCAT-AP/releases/> |
| **DCAT-AP national profiles** — Germany (DCAT-AP.de), Spain (DCAT-AP-ES), Norway (DCAT-AP-NO) | `07-national-profiles/{de-dcat-ap-de,es-dcat-ap-es,no-dcat-ap-no}` | e.g. `http://dcat-ap.de/def/dcatde/` (`dcatde:`) | DE <https://www.dcat-ap.de/> · SEMIC national profiles hub <https://interoperable-europe.ec.europa.eu/collection/semic-support-centre/solution/dcat-application-profile-data-portals-europe> |
| **DCAT-US 3.0** | `10-dcat-us-3.0` | `http://resources.data.gov/ontology/dcat-us#` (`dcat-us:`) | <https://doi-do.github.io/dcat-us/> · <https://resources.data.gov/resources/dcat-us/> |
| **DCAT-US 1.1 / Project Open Data** (JSON, not RDF) | `11-dcat-us-1.1-pod` | `https://project-open-data.cio.gov/v1.1/schema#` (`pod:`) | <https://resources.data.gov/resources/dcat-us/> · <https://project-open-data.cio.gov/v1.1/schema/> |

[`docs/CDIF-DCAT-requirements-coverage.md`](docs/CDIF-DCAT-requirements-coverage.md)
assesses each requirement in the W3C *Dataset Exchange Use Cases and Requirements* against
DCAT 3 and the CDIF building blocks.

[`docs/dcat-ap-vs-dcat-us.md`](docs/dcat-ap-vs-dcat-us.md) compares the two governance lines
(DCAT-AP vs DCAT-US) in depth — requirements, extension surfaces, deployment maturity,
and how each reaches schema.org — for the reasoning behind the mapping choices.

## What the converter does when the source is silent

CDIF requires things DCAT does not. Rather than omit them — silence being
indistinguishable from an oversight — the record says the value is knowably absent:

| Missing | Emitted |
|---|---|
| no `dcterms:identifier` and no `adms:identifier` | `schema:identifier` = the dataset's own URI (its `@id`), so the record still meets CDIF core |
| no landing page **and** no distribution; a `DataDownload` with no access URL | `schema:url` / `schema:contentUrl` = the OGC `nil:missing` URI, **as a string** (both are declared `sh:datatype xsd:string`) |
| no licence | `schema:license` = the same URI |
| no usable `dcterms:modified` | the conversion timestamp |

Dates are **normalized**, not merely defaulted: the CDIF pattern accepts seconds
precision and no fractional part, so `2024-05-08T04:11:24.309486` is trimmed to
`2024-05-08T04:11:24` rather than discarded.

`dcterms:conformsTo` comes from `detect_conformance` alone. When detection finds nothing,
the declaration is **removed** rather than falling back to a built-in claim — the
fallback exists only for `--static-conformance` and for when `detect_conformance` cannot
be imported.

Every CURIE prefix the built record uses gets **declared** in the record's `@context` —
not only passed-through keys but any prefix a shaper places in nested content (a
distribution's `spdx:checksum`, an address's `locn:` terms). An absolute IRI as a JSON-LD
key does not frame — the part before the first colon is read as a prefix — and a CURIE
whose prefix the record never declares fails the same way (parsing as an absolute IRI
whose *scheme* is the prefix, which then collides with the frame's own prefix on
compaction), in `@type` and `@id` positions as readily as in keys. A single post-build
pass (`_declare_used_prefixes`) walks the finished record and declares them all.

## The mapping process

### The SSSOM table is the source of truth

The crosswalk lives in [`../mappings/dcat-to-cdif.sssom.tsv`](../mappings/dcat-to-cdif.sssom.tsv)
(an [SSSOM](https://mapping-commons.github.io/sssom/) mapping set), and the
converter **reads** it at import rather than restating it in code, so the table
and the behaviour cannot drift apart. Its metadata header is the sidecar
[`dcat-to-cdif.sssom.yml`](../mappings/dcat-to-cdif.sssom.yml) (external-metadata
/ MIDS layout: a bare `.tsv` of rows + a `.yml` of `curie_map`, provenance, and
the `transform` vocabulary).

Coverage is deliberately exhaustive: **every property the DCAT specification
defines** — the union of the editor's draft (`w3c.github.io/dxwg/dcat/`) and the
RDF vocabulary (`w3.org/ns/dcat.ttl`), which disagree — **plus every property
observed in `dcatExamplesOK`**. A row that has no CDIF target is kept anyway
(blank object, `transform=passthrough`) so the full source inventory is visible
for review; unmapped values are still preserved in the output (open world).

### Two extension columns beyond stock SSSOM carry the work

- **`subject_class`** — DCAT is a graph, not a tree, so the same property means
  different things by class: `dcterms:title` on a `dcat:Dataset` is the record's
  `schema:name`; on a `dcat:Distribution` it names the distribution.
- **`transform`** — names the *shaper* the converter applies to the value
  (empty = a plain copy). Plus **`object_json_path`**, the JSONPath where the
  value lands (`$.schema:name`, `$.schema:provider.schema:address.*`, …).

The `transform` vocabulary (authoritatively described in the `.yml` `comment:`):
`text` / `iri` / `idref` / `date` / `langcode` / `list` / `bytes` /
`mediatype` (scalar coercions); `agent`, `vcard`, `place`, `bbox`, `period`,
`distribution`, `service`, `generatedby`, `attribution`, `contributorid`,
`checksum`, `measurement`, `concept`, `theme`, `relatedlink`, `identifier`,
`describe`, `prefixedtext`, `rights`, `rightsholder`, `odrlpolicy`,
`representationtechnique`, `homepage` (structural / value-routing shapers — the
last few branch on the value, e.g. `representationtechnique` sends an INSPIRE
SpatialRepresentationType URI to a passthrough but any other concept to
`dcterms:conformsTo`, and `homepage` sends a dataset-level `foaf:homepage` to
`schema:url` when there is no landing page yet, else to a related link); and the
sentinels `passthrough` (copy
verbatim, open world), `catalog-walk` (descend, don't map) and `<name>-part`
(consumed by the shaper of that name on the parent — e.g. `vcard-part`,
`period-part`). Row order is precedence: for a scalar target the first row to
fill it wins (how "`dcterms:identifier`, else `adms:identifier`" is expressed
without conditional code); array targets accumulate.

### Source IRIs are normalized first

Variant/typo IRIs are rewritten before mapping, through
[`../mappings/dcat-aliases.sssom.tsv`](../mappings/dcat-aliases.sssom.tsv). Most
come from official context documents, not careless records: the Project Open
Data v1.1 context sets `"@vocab": "dcat#"`, so every term it doesn't define
expands into the DCAT namespace (`dcat:title` → `dcterms:title`); DCAT-US 3.0
uses a transposed host (`data.resources.gov` vs `resources.data.gov`); and a
handful are plain case/namespace slips (`downloadUrl`, `dcterms:mediaType`).

### Checked against the W3C schema.org alignment

The schema.org targets are cross-checked against **DCAT 3 Appendix B (Alignment
with Schema.org)**, cited via `see_also` in the sidecar. Most match exactly;
where CDIF deliberately diverges it is documented in the row/`.yml` comments —
the relation family (`dcterms:relation`, versioning, `references`, …) routes to
`schema:relatedLink` with a `schema:linkRelationship` (preserving the relation
semantics and generalizing the target to any `schema:CreativeWork`) rather than
W3C's `schema:isRelatedTo`; `dcat:contactPoint` → `schema:provider` (or, for a contact that identifies no
one, a `schema:relatedLink`);
`prov:wasGeneratedBy` is kept (DCAT-native) rather than inverted to
`schema:result`; `dcat:endpointURL` lands in a WebAPI `schema:potentialAction`;
`dcterms:accrualPeriodicity` stays a passthrough (`schema:repeatFrequency` is a
poor semantic fit); and `foaf:homepage`, which DCAT reserves for a `dcat:Catalog`
(→ the catalog record's `schema:url`), is also handled when publishers put it
non-standardly on a `dcat:Dataset` — it fills the dataset's `schema:url` if no
`dcat:landingPage`/`accessURL` did, else becomes a `foaf:homepage` related link.

## How the converter works

[`dcat_to_cdif.py`](dcat_to_cdif.py) is a table-driven pipeline:

1. **At import** — `_load_tables()` reads the two SSSOM files into `RULES` (the
   mapping rows, in table order) and `ALIASES` (the IRI-normalization map).
2. **`find_datasets()`** walks the input JSON-LD to any depth (handling
   catalog-of-catalogs) and collects every `dcat:Dataset` node.
3. **`convert_dcat_to_cdif(ds, …, graph)`** converts one dataset:
   1. `_apply_aliases` rewrites variant source IRIs (see above).
   2. `_resolve` replaces `{@id}` references against the whole document, so a
      shaper sees the node it names — real DCAT barely nests, and rdflib merges
      hoist nodes to the top level, so values arrive as references.
   3. **`_apply_table`** runs the root-level rows in table order: each row's
      `transform` shaper produces a value that `_place` writes at the row's
      `object_id`, respecting `_TARGET_ARITY` (which targets are arrays that
      accumulate vs. single values where the first row wins).
   4. **CDIF-required, DCAT-silent** fields are then filled — `schema:name`
      falls back to `"Untitled"`, `schema:identifier` to the dataset `@id` when
      the source gave no `dcterms:`/`adms:` identifier, `schema:dateModified` to
      `datePublished` then to conversion time, `schema:url`/`contentUrl`/`license`
      to the OGC `nil:missing` URI — and dates are normalized to the CDIF pattern.
   5. The `schema:subjectOf` `dcat:CatalogRecord` is added (CDIF's own record
      about the dataset; its `dcterms:conformsTo` is derived, not copied).
   6. **`_apply_nested`** runs the deep-path rows *after* the catalog record
      exists (e.g. `$.schema:provider.schema:address.*`), building only the
      containers it can build unambiguously (`_NESTABLE_PARENTS`).
   7. **Unmapped** source properties pass through verbatim, then a single pass
      (`_declare_used_prefixes`) declares in `@context` every CURIE prefix the
      finished record uses — passed-through keys and any prefix a shaper placed
      in nested content alike — because an undeclared CURIE or absolute-IRI key
      won't frame (in key, `@type`, or `@id` position).
   8. **`detect_conformance` / `apply_conformance`** derive `dcterms:conformsTo`
      from the record's *content* (`--static-conformance` opts out; a stub is
      used only when `detect_conformance` can't be imported).

Shapers worth calling out: **`agent`** (FOAF → `schema:Person`/`Organization`),
**`vcard`** (a contact → a `schema:provider` Organization/Person carrying a
`schema:contactPoint` and a `schema:PostalAddress`; a bare `vcard:Kind` whose only
content is a URL — a contact form, an issue tracker — becomes a `schema:relatedLink`
with `linkRelationship` `dcat:contactPoint` instead of an invented Person), **`place`**/**`bbox`**
(spatial → `schema:Place`/GeoShape), **`period`** (temporal → an ISO 8601
interval, reading `dcat:`/`schema:startDate`+`endDate` or `dcterms:start`+`end`),
**`service`** (a `dcat:DataService` distribution → a `schema:WebAPI` whose
endpoint becomes a `schema:potentialAction` EntryPoint), **`generatedby`**
(`prov:wasGeneratedBy` → a `cdifProvActivity`: dual-typed
`["schema:Action","prov:Activity"]`, mapping the PROV terms to their schema.org
equivalents, its inputs into `schema:object` and its `prov:used` IRIs and
`{@id}` references kept in `prov:used`; an activity with neither an input nor a
plan stays a plain `prov:Activity`), and
**`relatedlink`** / **`attribution`** (the relation family and
`prov:qualifiedAttribution` → `schema:LinkRole` links / contributors).

### `build_corpus.py` — the regression harness

[`build_corpus.py`](build_corpus.py) rebuilds `cdifOK/` from `dcatExamplesOK/`:
it groups sources by directory + stem, **merges every serialization of one
logical example into a single rdflib graph** (many `.ttl`/`.jsonld` pairs differ
upstream), and converts once so the converter sees the union. On every run it
verifies, and reports zero for both: **no source predicate reaches no record**
(coverage — nothing silently dropped) and **every conformant record validates**
against its declared CDIF profile. `--check` verifies without writing; plain
run regenerates the corpus. Run it after any change to the table or the code.

The schema and SHACL checks validate against the building blocks, so they need a
`metadataBuildingBlocks` checkout beside this repo (`../metadataBuildingBlocks`
from the repo root); without it they report "skipped". A plain run also
re-parses `dcatExamplesOK/psdi/` and writes those 50 records under its own
naming (`dataset-…__dcat-<slug>.jsonld`); the committed `cdifOK/psdi/` records
were made with `dcat_to_cdif.py` (see [PSDI](#example-psdi-resource-catalogue)),
so restore that folder or regenerate it the same way. Two builds are not
byte-identical; [`cdifOK/README.md`](cdifOK/README.md#regenerating) says how to
compare them.

## Usage

A DCAT-US 1.1 / Project Open Data `data.json` is accepted directly: its
`@context` is named by URL, so the converter fetches and applies it before
mapping (`build_corpus.py` did this for POD corpus files; the command line now
does it too). A dataset entry with no `@id` of its own takes a stable one from
its `dcterms:identifier` or landing page, and output filenames that would
collide on a truncated title are disambiguated by a hash of the `@id`.

The input may be a file or an `http(s)` URL. A DCAT JSON-LD written in a
different prefix set than the mapping rules expect -- most often a
[`ckanext-dcat`](https://github.com/ckan/ckanext-dcat) dataset or catalog
`.jsonld`, which uses `dct:` and an `@graph` -- is converted with `--normalize`,
which round-trips it through rdflib to the converter's own `@context` before
mapping. (A Project Open Data `data.json` names its `@context` by URL and is
normalized automatically, with or without the flag.)

### List datasets in a DCAT catalog

```bash
python DCAT/dcat_to_cdif.py catalog.jsonld --list
```

### Convert all datasets

```bash
python DCAT/dcat_to_cdif.py catalog.jsonld \
  --output ./examples \
  --catalog-name "My Data Catalog" \
  --catalog-url "https://example.org/catalog"
```

### Convert specific records by index

```bash
python DCAT/dcat_to_cdif.py catalog.jsonld \
  --output ./examples \
  --select 0,3,5,10
```

### Convert and validate against CDIF schema

```bash
python DCAT/dcat_to_cdif.py catalog.jsonld \
  --output ./examples \
  --validate --verbose
```

### Example: PSDI Resource Catalogue

The [PSDI](https://www.psdi.ac.uk/) (Physical Sciences Data Infrastructure) publishes a DCAT catalog at `https://metadata.psdi.ac.uk/psdi-dcat.jsonld` with 50 dataset records (as of the copy in `dcatExamplesOK/psdi/`) describing materials science databases (Cambridge Structural Database, AFLOW, Chemotion, OPTIMADE providers, etc.).

```bash
# Download the catalog
curl -o psdi-dcat.jsonld https://metadata.psdi.ac.uk/psdi-dcat.jsonld

# List available datasets
python DCAT/dcat_to_cdif.py psdi-dcat.jsonld --list

# Convert 5 records to CDIF Core
python DCAT/dcat_to_cdif.py psdi-dcat.jsonld \
  --output ./examples \
  --select 0,1,3,5,10 \
  --catalog-name "PSDI Resource Catalogue" \
  --catalog-url "https://metadata.psdi.ac.uk/" \
  --validate
```

The committed `cdifOK/psdi/` records are all 50, made from the saved copy:

```bash
python DCAT/dcat_to_cdif.py DCAT/dcatExamplesOK/psdi/dataset-7e871747-1bd3-4abf-8fe3-dc4ec55b3771.jsonld \
  --output DCAT/cdifOK/psdi \
  --catalog-name "PSDI Resource Catalogue" \
  --catalog-url "https://metadata.psdi.ac.uk/"
```

## Output Format

Each converted record is a CDIF-conformant JSON-LD file with:

- `@context` declaring `schema`, `dcterms`, `dcat`, `prov` and whatever other
  prefixes the mapped/passed-through values need
- `@type: ["schema:Dataset"]`
- `schema:` (and `prov:`/`dcterms:`) property names for all mapped properties
- a `schema:subjectOf` `dcat:CatalogRecord` carrying `dcterms:conformsTo`
- unmapped DCAT properties preserved verbatim with their original prefixes

The `dcterms:conformsTo` set is **derived from the record's content** by
`detect_conformance` — e.g. `core/2.0` plus `discovery/2.0` when the record has
spatial/temporal coverage or other discovery-level content, and further profiles
(`data_description`, `provenance`, …) when the content warrants. Detection finding
nothing means the declaration is **omitted**, not defaulted (the built-in claim
applies only under `--static-conformance`, or when `detect_conformance` cannot be
imported). See [`../validation/detect_conformance.py`](../validation/detect_conformance.py).

## Requirements

- Python 3.8+
- `rdflib` — to parse non-JSON-LD serializations (`.ttl`/`.rdf`/`.xml`) and to
  merge them in `build_corpus.py`. `dcat_to_cdif.py` itself ingests JSON-LD.
- `jsonschema` — optional, for `--validate` and the `build_corpus.py` schema
  check; the latter (and `--shacl`, which also needs `pyshacl`) also needs a
  `metadataBuildingBlocks` checkout beside this repo.
- `detect_conformance.py`, in the `validation` submodule
  (`validation/detect_conformance.py`) — imported for content-derived `conformsTo`.

## CDIF → DCAT (`cdif_to_dcat.py`)

The reverse converter writes a CDIF record as W3C DCAT 3 JSON-LD: one `@graph` with

- a **`dcat:Dataset`** made from the record's root;
- a **`dcat:CatalogRecord`** made from the CDIF catalog record in `schema:subjectOf`
  (its `dcterms:conformsTo`, dates and description), whose **`foaf:primaryTopic`** is
  the dataset;
- a **`dcat:Catalog`** for the catalog the metadata came from (the catalog record's
  `schema:includedInDataCatalog`), with `dcat:record` → the record and
  `dcat:dataset` → the dataset, and one for each catalog holding the dataset (the
  dataset's `schema:includedInDataCatalog`), with `dcat:dataset`.

Distributions (`dcat:Distribution`; a `schema:WebAPI` becomes one whose
`dcat:accessService` is a `dcat:DataService`, with `dcat:endpointURL` from
`schema:url` or else from the first action target), agents (`foaf:Person` /
`foaf:Organization`; a `schema:Role` a `prov:qualifiedAttribution`), contacts
(`vcard:Kind`), places (`dcterms:Location` with `dcat:bbox` / `dcat:centroid` as WKT),
periods (`dcterms:PeriodOfTime`), licences (`dcterms:LicenseDocument`), access rights
(`dcterms:RightsStatement`) and themes (`skos:Concept`) are nested nodes. Ordered
authors stay an RDF list (`@list`).

The mapping is [`../mappings/cdif-to-dcat.sssom.tsv`](../mappings/cdif-to-dcat.sssom.tsv),
read at run time; its sidecar lists the shapers. It is curated, not the forward table
inverted: several DCAT properties map to one CDIF property there (nine to
`schema:relatedLink`), so each CDIF property here names the one DCAT property it is
written as. A CDIF property with no row, or whose value has no DCAT form (a text
`additionalType`, a content size not in bytes), stays on the DCAT node unchanged, with
its prefix kept in the `@context` (open world).

```bash
python DCAT/cdif_to_dcat.py record.jsonld -o out/
python DCAT/cdif_to_dcat.py NIAID/cdifJSON-LD -o out/ --validate   # directories are read recursively
```

`--validate` parses each output as RDF and checks that the dataset is typed and that
the record's `foaf:primaryTopic` is the dataset.

**Round trip.** [`check_cdif_to_dcat.py`](check_cdif_to_dcat.py) converts each record
CDIF → DCAT → CDIF (back through `dcat_to_cdif.py`) and compares key fields. On the
NIAID and `cdifOK/` corpora (429 records) all 429 round-trip, and name, description,
identifier, url, both dates, keywords, creators and distribution URLs survive in every
record that has them. A licence given only as free text (4 records) is written as a
`dcterms:LicenseDocument` with an `rdfs:label`, which `dcat_to_cdif.py` does not read
back: it maps licence IRIs only.

## Known limitations

- `dcat:contactPoint` maps to `schema:provider` (CDIF's closest slot); the vcard
  contact is shaped to a `schema:Person`/`Organization` with a
  `schema:contactPoint` (email/url/telephone) and a `schema:PostalAddress`. A
  contact that identifies no one (a bare `vcard:Kind` with only a URL) becomes a
  `schema:relatedLink` (`linkRelationship` `dcat:contactPoint`) instead.
  This diverges from W3C's direct `schema:contactPoint` — a deliberate choice.
- Spatial coverage supports `dcat:bbox`, DCAT-US bounding-box coordinates and
  named places, but not every geometry type.
- Temporal coverage reads `dcat:`/`schema:startDate`+`endDate` and
  `dcterms:start`+`end`; unusual temporal extents may need review.
- Provenance: a `prov:wasGeneratedBy` activity is shaped into a `cdifProvActivity`
  only when it has what that shape requires and DCAT can supply -- an input
  (`schema:object`) or a plan (`schema:actionProcess`); `prov:used` alone does
  not make one. An activity carrying only agent/time/`prov:used` stays a plain
  `prov:Activity` reference rather than being forced (or fabricated) into one.
- Catalog-of-catalogs inputs are traversed recursively; every `dcat:Dataset` at
  any depth is found and converted.
