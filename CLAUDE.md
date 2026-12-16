# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

See [README.md](README.md) for the converter inventory and setup. Notes below are
the non-obvious things that bite when editing this repo.

## How a converter relates to its mapping table

Each converter path has an SSSOM table in `mappings/`, but tables play
different roles — check which before editing either side:

- **Table drives the converter (read at runtime):** DCAT (`dcat_to_cdif.py`
  reads the TSVs directly; `cdif_to_dcat.py` reads `cdif-to-dcat.sssom.tsv`,
  its shapers the `tf_*` functions named in `transform`), UMM (`umm_to_cdif.py`, own `load_table`; `tf_*`
  functions are the shapers named in the `transform` column), Croissant (via
  the shared `sssom_engine.py`), FAIR² (`FAIR2/fair2_to_cdif.py`: runs the
  Croissant converter on the keys `fair2-to-cdif.sssom.tsv` does not claim,
  then applies that table), NIAID (`NIAID/harvest_niaid_to_cdif.py`: rows by
  `subject_class` in file order, shapers named in `transform`, and a name with
  no row on its class takes the target the table gives it elsewhere; see
  `NIAID/AGENTS.md`), ISO 19115 (`ISO19115/iso_to_cdif.py`: two tables,
  `iso19115-3-to-cdif` and `iso19139-to-cdif`, with the same rows in the same
  order and different `subject_xpath`s — keep them aligned; the reverse,
  `ISO19115/cdif_to_iso.py`, reads `cdif-to-iso19115-3` and assembles the record
  in XML Schema order from its `SLOTS` list, not in row order), SDMX
  (`SDMX/sdmx_to_cdif.py`: `subject_xpath` from the `str:Dataflow`, with `$dsd`
  bound to its DSD), DataCite (`DataCite/datacite_to_cdif.py`: `subject_xpath`
  from the `<resource>`, with `datacite:` bound to its own kernel-3 or kernel-4
  namespace), EML (`EML/eml_to_cdif.py`: unprefixed `subject_xpath` from the
  `<eml:eml>`, since EML's child elements are unqualified), FGDC
  (`FGDC/fgdc_to_cdif.py`: unprefixed `subject_xpath` from the CSDGM
  `<metadata>`; CSDGM has no dataset identifier, so the non-DOI `@id`
  fallbacks are in code), Dublin Core (`DublinCore/dc_to_cdif.py`:
  `subject_xpath` from the `csw:Record` or `oai_dc:dc`, one table for both),
  OGC services (`OGCServices/ogc_services_to_cdif.py`: `subject_xpath` from
  the capabilities root, with `wfs:` and `ows:` bound to the document's own
  versions; layers are CreativeWorks under `schema:dataset`, since a nested
  `schema:Dataset` must meet every Dataset rule), STAC (`STAC/stac_to_cdif.py`:
  `subject_json_path`, a dotted path with `[*]` and `[?key=a|b]`, from the
  Collection root; Items are not converted), Socrata
  (`Socrata/socrata_to_cdif.py`: `subject_json_path` from the view root; a
  portal's own field is a row with the path
  `metadata.custom_fields.*.<field>`, and the `customfields` row, which
  must stay after those rows, writes every field no row mapped), CKAN
  (`CKAN/ckan_to_cdif.py`: `subject_json_path` from the package root; an extra
  is reached by `_extras.<key>`, and the `extras` row, which must stay last,
  writes every extra no row mapped; a package does not name its portal, so a
  file needs `--host`), ESS-DIVE (`ESSDIVE/essdive_to_cdif.py`: `subject_class`
  picks the source a row reads, the package JSON-LD by path or a column of the
  package's FLMD or data dictionary CSV; the `othercolumns` rows write every
  column no row names; column order is not in a data dictionary, so physical
  mappings need each CSV's header, read with `--fetch` or `--files`),
  DDI (worksheets compiled to
  `mappings/ddi_mappings.json`, applied by `DDI/ddi_sssom_to_cdif.py`). A
  mapping change for these is a table edit; code is only for structural
  shapers.
- **Table only documents the converter:** SOSO, OHDSI (and much of
  Croissant's structure). Change the code and the table together; CI's drift-checkers
  fail if they disagree.
- Row order is precedence: for a scalar target the first row to fill it wins;
  array targets accumulate.
- After editing a DDI `*.sssom.tsv` (in a text editor, not a spreadsheet), run
  `python mappings/sync_ddi_mappings.py` — it repairs the TSV, regenerates the
  sidecar and rebuilds `ddi_mappings.json`, which the converters actually read.
  It rewrites every DDI table and sidecar with LF line endings even when their
  content is unchanged; if `git diff --ignore-cr-at-eol` shows nothing for a
  file, `git checkout --` it rather than committing line-ending churn.
- In the DDI engine, a distribution-level target path ending `[*]` is written
  as an array of distinct values, and a `schema:additionalProperty` target
  becomes PropertyValues named by the row's `object_label` — so a new
  per-file field needs no code, only a row with the right path.
- The `validation/` submodule is optional at runtime: keep every
  `detect_conformance` import guarded so conversion works without it.
- `detect_conformance` fetches its SHACL shapes from metadataBuildingBlocks
  **main on GitHub**, so a converter's detected `conformsTo` can change with no
  change in this repo — e.g. when a term moves namespace there
  (`cdif:qualifies` became `cdif:qualifies`, and every DDI record silently lost
  `data_description` until the engine followed). When a regenerated corpus
  drops a profile, run detection verbosely on the committed record too before
  blaming your change.
- `schemaorg_names.py` is the one schema.org naming step for
  `soso/ConvertFromSOSO.py` and `harvesters/geocodes_harvester.py`; change it
  there, not in a caller.

## Checks

There is no unit-test suite. What exists:

- `python soso/check_soso_mappings.py`,
  `python croissant/check_croissant_mappings.py` and
  `python OHDSI/check_ohdsi_mappings.py` — table/converter drift
  checks; `python NIAID/check_niaid_mappings.py` — the NIAID table's
  transforms, prefixes and coverage of `NIAID/niaidExamples/`;
  `python ESSDIVE/check_essdive_mappings.py` — the same for the ESS-DIVE
  table and `ESSDIVE/examples/`, plus rows the converter cannot write and
  rows no example exercises (all five are the
  CI job in `.github/workflows/check-mappings.yml`); stdlib only.
- Regression corpora: `python DCAT/build_corpus.py` (see below),
  `python DDI/build_ddi_corpus.py` and `python NIAID/build_cdif_examples.py`.
  The NIAID build writes `NIAID/cdifJSON-LD/` and validates each record
  against the JSON Schema and SHACL of every profile it claims, read from
  `../metadataBuildingBlocks` and from whichever branch is checked out there.
  Its output is deterministic.
- Validate one output: `python UMM/umm_to_cdif.py <in> -o out/ --validate`
  (DCAT and FAIR2 have the same flag), or
  `python validation/tools/FrameAndValidate.py out.json -v --schema validation/CDIFDiscoverySchema.json --frame validation/CDIF-frame-2026.jsonld`.

## Mapping tables (`mappings/*.sssom.tsv`)

- Every row must have exactly the header's columns. The tables get edited in a
  spreadsheet, which has padded rows with trailing empty columns, turned commas
  inside `comment` into tabs, and wrapped comments in `"..."`. Check after any
  spreadsheet round-trip:
  `awk -F'\t' '{print NF}' mappings/<name>.sssom.tsv | sort | uniq -c`
- `dcat_to_cdif.py` reads `dcat-to-cdif.sssom.tsv` with a plain tab split (no
  CSV quoting) and ignores `comment`; SSSOM tooling reads it with pandas, which
  does honour quotes.
- `python -m sssom.cli parse <name>.sssom.tsv -m <name>.sssom.yml -o out.tsv`:
  for the DCAT table the expected "not well-formed" rows are the passthrough rows
  (no `predicate_id`) and the transform-consumed `*-part` / `catalog-walk` rows
  (predicate but no `object_id`).
- After changing which prefixes a table uses, run `python mappings/sync_sssom.py`
  (`--check` to preview) to regenerate the sidecars' `curie_map`.

## DCAT corpus (`DCAT/cdifOK/`)

- A DCAT-US 1.1 / Project Open Data `data.json` names its `@context` by URL
  instead of inlining it, so its keys stay unprefixed (`title`, not
  `dcterms:title`) and match no rule. `dcat_to_cdif.py` detects this
  (`has_remote_context`) and round-trips the document through rdflib to apply
  the context before mapping; `load_context` lives in the converter and
  `build_corpus.py` imports it, so the two agree on prefixes.
- Regenerate with `python DCAT/build_corpus.py` after any change to the DCAT
  table or converter; commit it separately with a `[generated]` subject.
- Output is not deterministic (conversion-time `dateModified`, random blank-node
  labels, sibling records swapping filenames); see
  [DCAT/cdifOK/README.md](DCAT/cdifOK/README.md#regenerating) for how to compare
  two builds. Matching records by `@id` after dropping `schema:dateModified` /
  `sdDatePublished` and normalising `_:` labels isolates a real change; commit
  only the records that actually changed rather than ~200 files of date churn.
- `cdifOK/psdi/` (50 records) was **not** made by `build_corpus.py`: it was made
  with `python DCAT/dcat_to_cdif.py DCAT/dcatExamplesOK/psdi/dataset-7e871747-1bd3-4abf-8fe3-dc4ec55b3771.jsonld --output DCAT/cdifOK/psdi --catalog-name "PSDI Resource Catalogue" --catalog-url "https://metadata.psdi.ac.uk/"`.
  A `build_corpus.py` run re-parses that source and writes the 50 again as
  `dataset-…__dcat-<slug>.jsonld` with a different catalog record and lost
  labels, and rewrites their `INDEX.json` entries to match; delete those
  files, then regenerate `psdi/` with the command above or
  `git checkout -- DCAT/cdifOK/psdi`, and restore the psdi entries in
  `DCAT/cdifOK/INDEX.json`.
- The schema and SHACL checks read `metadataBuildingBlocks` from a checkout
  beside this repo (`../metadataBuildingBlocks`), not from the `validation`
  submodule; without it they report "skipped". `DDI/build_ddi_corpus.py` does
  the same.
