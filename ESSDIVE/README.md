# ESSDIVE/ — ESS-DIVE data package → CDIF

[`essdive_to_cdif.py`](essdive_to_cdif.py) converts a data package from [ESS-DIVE](https://ess-dive.lbl.gov/), the US Department of Energy's repository for Environmental Systems Science data, to CDIF JSON-LD. Each package becomes one record.

```bash
python ESSDIVE/essdive_to_cdif.py https://api.ess-dive.lbl.gov/packages/<id> --fetch -o out/
python ESSDIVE/essdive_to_cdif.py package.json --files package_files/ -o out/
```

The input is a response of the [Dataset API](https://api.ess-dive.lbl.gov/) (`/packages/<id>`, public packages need no token), as a URL or a saved file, or the bare schema.org JSON-LD that response wraps as `dataset`.

- **`--fetch`** reads the package's file-level metadata and data dictionaries, and the first 64 KB of each CSV or TSV file, from the `contentUrl`s the package lists.
- **`--files DIR`** reads the same files from a directory, by file name. A data file need only hold its first lines.
- With neither, only the package JSON-LD is converted: a core and discovery record.

## Three places a package describes itself

ESS-DIVE's [reporting formats](https://docs.ess-dive.lbl.gov/contributing-data/data-reporting-formats) are modular, and a package that follows them carries metadata at three levels. The converter reads all three.

1. **The package JSON-LD** ([Dataset Metadata reporting format](https://github.com/ess-dive-workspace/essdive-dataset-metadata)): title, abstract, creators, project, funding, coverage, methods, and the list of files. It is schema.org on `http://schema.org/`, as CDIF is, so most of it maps one to one.
2. **File-level metadata** (`*_flmd.csv`, [FLMD reporting format](https://github.com/ess-dive-workspace/essdive-file-level-metadata)): one row per file, with its description, version, number of header rows, orientation, and the reporting formats it follows.
3. **Data dictionaries** (`dd.csv`, `*_dd.csv`): one row per column name, with its definition, unit, data type and missing value code.

Together they are enough for a CDIF **data description** record, with one gap the converter fills from the data: a data dictionary lists names, and says neither which file holds a column nor in what order. That comes from each CSV file's own header row, which is why the converter reads the first lines of the data files.

## The record

- The `@id` is the DOI as `https://doi.org/…` (ESS-DIVE writes `doi:10.x`). `schema:identifier` carries the DOI; `schema:url` is the landing page.
- **Agents.** `creator` → `schema:creator` (an ordered `@list`). `editor`, which ESS-DIVE uses for the contact, → a `schema:contributor` Role named `contact`. `provider` → a Role named `project`: ESS-DIVE uses `provider` for the project the data came from, and CDIF uses `schema:provider` for the party that maintains the distribution, so the name matches and the meaning does not. `provider.member` → a Role named by its `jobTitle` (`principalInvestigator`).
- **Funding.** `funder` and `award` → `schema:funding` MonetaryGrants. An award names its funder only when the package has exactly one.
- **Coverage.** A place given as Northwest and Southeast corner points → a `schema:GeoShape` box, or a point when the corners coincide. `temporalCoverage` `{startDate, endDate}` → an ISO 8601 interval.
- **Files.** `distribution` → `schema:DataDownload`s. `contentSize` is in kibibytes in ESS-DIVE and bytes here.
- **Data held elsewhere.** `archivedAt` → `schema:relatedLink`, one `schema:LinkRole` per page with the relationship `schema:archivedAt`. ESS-DIVE uses it for its Tier 2 storage of large data (a Globus address and an HTTP address) and for copies in other repositories. It is not written as a distribution: the address is a page or a folder listing, not a file. 8 of the 63 examples carry it, and 5 of those list no files, so the link is the only address of their data in the record.
- **File-level metadata** is written on the file its row names (`*` in a file name matches any run of characters). A row that matches no file of the package describes a file inside an archive: it becomes a `schema:MediaObject` under `schema:hasPart` of the archive that a folder in its path names, or of the package's only archive, and the record then also claims the manifest profile.
- **Variables.** Each data dictionary entry → a `schema:PropertyValue` / `cdi:InstanceVariable` in `schema:variableMeasured`, with its definition, unit and intended data type. With no data dictionary, the package's own `variableMeasured` names become plain PropertyValues; with one, those names go to `schema:keywords` instead, because they are topics and the dictionary names the columns.
- **Tables.** A CSV or TSV file becomes a `cdi:TabularTextDataSet` with one `cdif:TextMapping` per column when its header was read, it is not marked `vertical`, and a data dictionary names at least one of its columns. The mapping holds the column's position, physical data type, date format and missing value code. A header column no dictionary names still gets a variable (`#undocumented/<name>`, name only) and a note.
- **Units.** The unit cell → `schema:unitText`. It becomes a `schema:unitCode` (a QUDT unit IRI) only when it is one of the labels of the unit vocabulary FLMD v2.0.0 introduced. In a date column the unit cell holds the format (`YYYY-MM-DD`) and goes to `cdif:format`.
- **The catalog record** names ESS-DIVE as the catalog and carries the package identifier and its modification date. Conformance is detected from the content.

## What maps to what

[`mappings/essdive-to-cdif.sssom.tsv`](../mappings/essdive-to-cdif.sssom.tsv) drives the converter; it is read at runtime.

- `subject_class` says which of the three sources a row reads: `essdive:Package` and `essdive:Dataset` (a path from the API response: dot-separated member names, `[*]` for every item of an array), `essdive:FileLevelMetadata` and `essdive:DataDictionary` (a column name; `*` is the whole row).
- `object_json_path` says which node the value is written on: the dataset (`$.`), the catalog record (`$.schema:subjectOf.`), a file (`$.schema:distribution[*].`), a variable (`$.schema:variableMeasured[*].`) or a column mapping (`$.schema:distribution[*].cdif:hasPhysicalMapping[*].`).
- Each `transform` is a shaper `tf_<transform>` in the converter.
- Rows run in order: for a scalar target the first row to fill it wins; array targets accumulate.

| ESS-DIVE | CDIF |
|---|---|
| `@id` (`doi:…`) | `@id`, `schema:identifier` |
| `name`, `description`, `alternateName` | `schema:name`, `schema:description`, `schema:alternateName` |
| `creator`, `editor`, `provider`, `provider.member` | `schema:creator`, `schema:contributor` Roles |
| `funder`, `award` | `schema:funding` |
| `keywords`, `variableMeasured`, `measurementTechnique` | `schema:keywords`, `schema:variableMeasured`, `schema:measurementTechnique` |
| `license`, `datePublished`, `citation` | `schema:license`, `schema:datePublished`, `schema:citation` |
| `spatialCoverage`, `temporalCoverage` | `schema:spatialCoverage`, `schema:temporalCoverage` |
| `distribution` | `schema:distribution` |
| `archivedAt` | `schema:relatedLink` |
| envelope `viewUrl`, `dateUploaded`, `citation` | `schema:url`, `schema:dateModified`, `dcterms:bibliographicCitation` |
| envelope `id`, `url`, `dateModified` | the catalog record's `schema:identifier`, `@id`, `schema:dateModified` |
| FLMD `file_description`, `file_version`, `header_rows` | the file's `schema:description`, `schema:version`, `cdif:headerRowCount` |
| FLMD `standard`, `data_orientation`, `column_or_row_name_position`, `notes`, any other column | the file's `schema:additionalProperty` |
| DD `column_or_row_name`, `column_or_row_long_name`, `definition` | the variable's `schema:name`, `schema:alternateName`, `schema:description` |
| DD `unit` | `schema:unitText`, `schema:unitCode`; `cdif:format` for a date |
| DD `data_type` | `cdif:hasIntendedDataType`, and `cdif:physicalDataType` on the column mapping |
| DD `missing_value_code` | `cdif:nullSequence` on the column mapping |
| any other DD column | the variable's `schema:additionalProperty` |

Three things have no CDIF property and are kept as `schema:additionalProperty` values, so nothing is dropped: `standard` (the reporting formats a file follows, which have no IRIs for `dcterms:conformsTo` to point at), `data_orientation`, and `column_or_row_name_position`.

## What is not converted

- **A vertical file** (variables in rows) is not described as a table. CDIF's tabular description has no orientation property.
- **Files inside an archive** are listed when the FLMD names them, and their columns are not mapped: the converter does not open archives.
- **The domain reporting formats** (hydrologic monitoring, water and sediment chemistry, soil respiration, gas exchange, amplicon tables, sample and location metadata) are converted only as far as their FLMD and data dictionary go. Their own vocabularies and required columns are not read.
- **NetCDF, rasters and other non-tabular files** are plain downloads.
- **`previous`**, the API address of the package's previous version, has no row.

## Examples

- [`examples/`](examples/) holds 63 public packages fetched by [`../harvesters/harvest_essdive_examples.py`](../harvesters/harvest_essdive_examples.py), which runs 26 searches chosen to reach different kinds of package: one per reporting format, the newest and the oldest (three were published in 1995–2009), netCDF, GeoTIFF, lidar, metagenomes, flux towers, software, and named projects, with at most five from any one project. [`examples/INDEX.json`](examples/INDEX.json) records which search picked each. Beside each `<doi>.json` is a folder with the package's FLMD and data dictionaries, and the first 12 lines of each CSV or TSV file (the header, not the data).
- `python ESSDIVE/build_cdif_examples.py` converts them to [`cdifJSON-LD/`](cdifJSON-LD/) and validates each record against the JSON Schema and SHACL of every profile it claims, read from `../metadataBuildingBlocks`. [`cdifJSON-LD/INDEX.json`](cdifJSON-LD/INDEX.json) records the claims, the results, and the converter's notes for each record.
- `python ESSDIVE/check_essdive_mappings.py` checks the table against the converter and the examples, and runs in CI. It fails on a row the converter would skip (an unknown transform or class, a target it cannot write), on a name in an example package that no row reads, and on a row that yields nothing from any example. The names and rows excused from the last two are listed in the script with the reason for each.

What the sample shows about the packages themselves, measured 2026-12-15:

- 34 of 63 carry an FLMD and 33 a data dictionary. Every FLMD that names its own format says `ESS-DIVE FLMD v1`; no data dictionary uses a label of the v2.0.0 unit vocabulary (223 distinct unit strings, such as `degrees C` and `milligrams per liter`).
- Not-applicable is written `N/A`, `NA`, `-` and `-9999`, and all four are read as empty except in `missing_value_code`.
- One FLMD is a spreadsheet saved under a `.csv` name, one package's data dictionaries are semicolon-delimited with a `Column_Name` header, and 7 of the 218 files read are not UTF-8. The converter reports the first and reads the others.
- 94 header columns across 11 packages have no data dictionary entry.
