# Sierra → FOLIO Data Extraction Toolkit

Pulls item and bibliographic MARC records from the Sierra ILS REST API and produces FOLIO-compatible output files ready for migration.

## Quickstart

```bash
cp .env.example .env   # Fill in your Sierra host, API key, and output prefix
pip install -r requirements.txt
./run_full_pipeline.sh     # or .\run_full_pipeline.ps1 on Windows
```

That's it. First run pulls everything from the Sierra REST API — items and MARC bibliographic records — and produces FOLIO-ready output files. Subsequent runs use cached data and finish in seconds.

If you're migrating from a Sierra ILS to FOLIO LSP and need to get your item records and MARC21 bibliographic records out as tab-delimited TSV and binary MARC for EBSCO EEM or direct FOLIO data import, this toolkit handles the extraction, transformation, and join validation. All stages are restartable. Cached data survives interruptions.

---

## What It Does

- **Items.** Fetches every item record via ID-range pagination. Filters out deleted records. Optionally filters items by location code (set `ITEM_LOCATION_FILTER=onlin,ebook` in `.env` to drop e-resources). Produces a tab-delimited TSV with `.b` numbers for the FOLIO join.
- **MARC.** Pulls individual MARCXML records for every bib ID referenced by the active items. Injects the Sierra bib ID into field 035. Converts to MARC21 binary and concatenates into a single `.mrc` file.
- **Validation.** Confirms every `.b` number in the items TSV has a matching MARC record. Reports coverage and any missing records.

All stages cache their work to disk. Interrupted runs resume where they left off. Re-running the pipeline after the initial pull uses only cached data and takes seconds.

## Setup

Copy `.env.example` to `.env` and fill in:

```
SIERRA_HOST=
SIERRA_API_PATH=iii/sierra-api
SIERRA_API_VERSION=v6
SIERRA_CLIENT_ID=
SIERRA_CLIENT_SECRET=
OUTPUT_PREFIX=
# Optional: drop items matching these location code substrings (comma-separated)
# ITEM_LOCATION_FILTER=onlin,ebook
```

Install dependencies:

```bash
pip install -r requirements.txt
```

## Usage

Full pipeline:

```bash
./run_full_pipeline.sh
```

Or run stages individually:

```bash
python3 stage1_auth.py                     # Authenticate
python3 stage2a_items.py                   # Fetch all items
python3 stage3a_transform_items.py         # Items JSON → TSV
python3 stage2b_marc_requests.py           # Fetch MARC for active bibs
python3 stage3b_validate_marc.py           # MARC stats
python3 stage4_validate_join.py            # Items-to-MARC join check
```

Each stage accepts `--help` for options. Key flags:

- `--limit N` — cap records for testing
- `--max-cache-age HOURS` — expire old cache (default 24h)
- `--workers N` — thread count for MARC pulls (default 8)
- `--no-cache` — start fresh, ignore saved data

## Output

| File | Contents |
|------|----------|
| `data/{OUTPUT_PREFIX}_items_YYYY-MM-DD.tsv` | Item records, tab-delimited |
| `data/{OUTPUT_PREFIX}_bibs_YYYY-MM-DD.mrc` | MARC21 bibliographic records |

The pipeline also writes detailed logs at every stage — record counts, timing, error breakdowns, what got filtered and why, and join validation results. Useful for your own records and for whoever runs the FOLIO import.

## Requirements

- Python 3.10+
- Sierra API key with `Bibs_Read` and `Items_Read` roles
- See `requirements.txt` for Python dependencies

## Prior Art

- [sierra-ils-utils](https://github.com/chimpy-me/sierra-ils-utils) — Python wrapper for the Sierra REST API (evaluated; this toolkit uses raw httpx instead)
- [Wellcome Collection catalogue-pipeline](https://github.com/wellcomecollection/catalogue-pipeline) — Production-scale Sierra adapter
- [Brown University sierra_big_export_code](https://github.com/Brown-University-Library/sierra_big_export_code) — Python MARC export from Sierra
- [Helsinki helmet-sierra-data-tools](https://github.com/City-of-Helsinki/helmet-sierra-data-tools) — Sierra data tools
