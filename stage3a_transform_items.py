"""
Stage 3: Transform Sierra item JSON to tab-delimited TSV.

Reads data/stage2_items_raw.json (produced by Stage 2) and flattens
selected fields into a TSV file suitable for FOLIO import.

Filters out deleted records. Formats bibIds as .b-prefixed numbers.
Writes a chain-of-custody log to data/stage3_log.txt.
"""

import argparse
import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DATA_DIR = Path("data")
# INPUT_FILE: auto-discover the latest items_raw file from stage2a,
# or accept --input flag to override. OUTPUT_FILE and LOG_FILE
# are set in main() based on OUTPUT_PREFIX and date.

# Column definitions: (tsv_header, json_path, formatter)
# json_path uses dots for nesting: "status.code" -> entry["status"]["code"]
# Fields match the actual Sierra API v6 Item model.
COLUMNS = [
    ("item_id",        "id",             lambda v: f".i{v}" if v else ""),
    ("bib_ids",        "bibIds",         None),  # Special handling: .b formatting
    ("barcode",        "barcode",        None),
    ("status_code",    "status.code",    None),
    ("status_display", "status.display", None),
    ("location_code",  "location.code",  None),
    ("location_name",  "location.name",  None),
    ("call_number",    "callNumber",     None),
    ("volumes",        "volumes",        lambda v: ";".join(v) if v else ""),
    ("deleted",        "deleted",        lambda v: str(v) if v is not None else ""),
    ("deleted_date",   "deletedDate",    None),
    ("created_date",   "createdDate",    None),
    ("updated_date",   "updatedDate",    None),
]


def get_nested(obj, path):
    """Get a nested value from a dict using dot-separated path.

    Example: get_nested(entry, "status.code") returns entry["status"]["code"]
    Returns None if any key is missing.
    """
    for key in path.split("."):
        if obj is None:
            return None
        if isinstance(obj, dict):
            obj = obj.get(key)
        else:
            return None
    return obj


def format_bib_ids(bib_ids):
    """Convert raw bibIds array to .b-formatted semicolon-delimited string.

    Args:
        bib_ids: list of raw numeric strings, e.g. ["1234567", "2345678"]

    Returns:
        String like ".b1234567;.b2345678" or empty string if empty/missing.
    """
    if not bib_ids:
        return ""
    return ";".join(f".b{bid}" for bid in bib_ids)


def flatten_entry(entry):
    """Convert a single Sierra item JSON entry to a flat dict for TSV output."""
    row = {}
    for col_name, json_path, formatter in COLUMNS:
        if json_path == "bibIds":
            raw = entry.get("bibIds", [])
            row[col_name] = format_bib_ids(raw)
        else:
            raw = get_nested(entry, json_path)
            if formatter:
                raw = formatter(raw)
            row[col_name] = raw if raw is not None else ""
    return row


def main():
    parser = argparse.ArgumentParser(description="Stage 3: Transform Sierra JSON to TSV")
    parser.add_argument("--input", help="Input JSON file (default: auto-discover latest *_items_raw_*.json)")
    parser.add_argument("--date", help="Date in YYYY-MM-DD format (default: today)")
    parser.add_argument("--verbose", action="store_true", help="Show deleted record IDs")
    args = parser.parse_args()

    # Configurable location filter (comma-separated substrings, e.g. "onlin,ebook")
    # Items with location codes matching any of these are dropped.
    # Default empty: keep everything except deleted records.
    location_filter = os.getenv("ITEM_LOCATION_FILTER", "")
    location_filter_words = [w.strip().lower() for w in location_filter.split(",") if w.strip()]

    folio_domain = os.getenv("OUTPUT_PREFIX", "unknown")
    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    OUTPUT_FILE = DATA_DIR / f"{folio_domain}_items_{date_str}.tsv"
    LOG_FILE = DATA_DIR / f"{folio_domain}_stage3_{date_str}_log.txt"

    # Auto-discover source: prefer cache files, fall back to combined JSON
    CACHE_DIR = DATA_DIR / "cache-items"
    if args.input:
        source_files = [Path(args.input)]
    elif CACHE_DIR.exists() and list(CACHE_DIR.glob("batch_*.json")):
        source_files = sorted(CACHE_DIR.glob("batch_*.json"))
    else:
        candidates = sorted(DATA_DIR.glob("*_items_raw_*.json"))
        if not candidates:
            candidates = sorted(DATA_DIR.glob("stage2_items_raw.json"))
        if not candidates:
            sys.exit(
                "ERROR: No input found. Run stage2a_items.py first."
            )
        source_files = [candidates[-1]]

    print(f"=== Stage 3: JSON to TSV Transformation ===")
    print(f"Source: {len(source_files)} file(s)\n")

    # ---- STREAMING TRANSFORM ----
    fieldnames = [col[0] for col in COLUMNS]
    total_loaded = 0
    total_deleted = 0
    total_online = 0
    total_written = 0
    total_empty_bib = 0
    first_row = None

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(
            out, fieldnames=fieldnames, dialect="excel-tab", extrasaction="ignore"
        )
        writer.writeheader()

        for src in source_files:
            with open(src) as f:
                data = json.load(f)
            entries = data.get("entries", [])
            total_loaded += len(entries)

            for e in entries:
                # Filter deleted
                if e.get("deleted"):
                    total_deleted += 1
                    continue
                # Filter by location (configurable via ITEM_LOCATION_FILTER env var)
                if location_filter_words:
                    loc = get_nested(e, "location.code")
                    if loc and any(w in str(loc).lower() for w in location_filter_words):
                        total_online += 1
                        continue
                # Transform and write
                row = flatten_entry(e)
                writer.writerow(row)
                total_written += 1
                if not row["bib_ids"]:
                    total_empty_bib += 1
                if first_row is None:
                    first_row = row

    # ---- REPORT ----
    now = datetime.now(timezone.utc).isoformat()

    print(f"RECORD CHAIN:")
    print(f"  Loaded:        {total_loaded:>10,}")
    print(f"  Deleted:       {total_deleted:>10,}")
    print(f"  Online:        {total_online:>10,}")
    print(f"  Written:       {total_written:>10,}")
    print(f"  Empty bibIds:  {total_empty_bib:>10,}")

    log_lines = []
    log_lines.append(f"=== STAGE 3 LOG — {now} ===")
    log_lines.append(f"")
    log_lines.append(f"INPUT:  {len(source_files)} source file(s)")
    log_lines.append(f"OUTPUT: {OUTPUT_FILE}")
    log_lines.append(f"")
    log_lines.append(f"RECORD CHAIN:")
    log_lines.append(f"  Loaded:        {total_loaded:>10,}")
    log_lines.append(f"  Deleted:       {total_deleted:>10,}")
    log_lines.append(f"  Online:        {total_online:>10,}")
    log_lines.append(f"  Written:       {total_written:>10,}")
    log_lines.append(f"  Empty bibIds:  {total_empty_bib:>10,}")
    log_lines.append(f"")
    log_lines.append(f"--- END LOG ---")

    with open(LOG_FILE, "w") as f:
        f.write("\n".join(log_lines) + "\n")

    if first_row:
        print(f"\nFirst row sample:", flush=True)
        for key, value in first_row.items():
            val_str = str(value)
            if len(val_str) > 60:
                val_str = val_str[:57] + "..."
            print(f"  {key}: {val_str}", flush=True)

    print(f"\nOutput: {OUTPUT_FILE}")
    print(f"Stage 3 complete.")


if __name__ == "__main__":
    main()
