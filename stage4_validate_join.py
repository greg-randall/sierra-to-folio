"""
Stage 4: Validate that every bib ID in the items TSV has a matching
MARC record in the bibs output. This is the join check — FOLIO needs
every item's .b number to resolve to a MARC record.
"""

import csv
import sys
from pathlib import Path

from pymarc import MARCReader

DATA_DIR = Path("data")


def _find_latest(pattern):
    candidates = sorted(DATA_DIR.glob(pattern))
    return candidates[-1] if candidates else None


def main():
    items_file = _find_latest("*_items_*.tsv")
    marc_file = _find_latest("*_bibs_*.mrc")

    if not items_file:
        sys.exit("ERROR: No items TSV found. Run stage3a first.")
    if not marc_file:
        sys.exit("ERROR: No MARC output found. Run stage2b first.")

    print(f"=== Stage 4: Join Validation ===\n")
    print(f"Items:  {items_file}")
    print(f"MARC:   {marc_file}\n")

    # Extract bib IDs from items TSV (split semicolons for multi-bib)
    item_bibs = set()
    item_rows = 0
    with open(items_file, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            item_rows += 1
            raw = row.get("bib_ids", "")
            if raw and raw.startswith(".b"):
                for part in raw.split(";"):
                    part = part.strip()
                    if part.startswith(".b"):
                        item_bibs.add(part[2:])

    # Extract bib IDs from MARC — collect ALL .b-prefixed 035$a values
    marc_bibs = set()
    marc_records = 0
    with open(marc_file, "rb") as f:
        for rec in MARCReader(f):
            marc_records += 1
            for f035 in rec.get_fields("035"):
                subs = f035.get_subfields("a")
                if subs and subs[0].startswith(".b"):
                    marc_bibs.add(subs[0][2:].rstrip("x"))

    # Cross-reference
    in_both = item_bibs & marc_bibs
    items_only = item_bibs - marc_bibs
    marc_only = marc_bibs - item_bibs

    pct = len(in_both) / len(item_bibs) * 100 if item_bibs else 0

    print(f"{'='*60}")
    print(f"Item rows:          {item_rows:,}")
    print(f"Unique bibs in TSV: {len(item_bibs):,}")
    print(f"MARC records:       {marc_records:,}")
    print(f"Bibs in MARC:       {len(marc_bibs):,}")
    print(f"")
    print(f"In both:            {len(in_both):,}  ({pct:.1f}%)")
    print(f"Items only (no MARC): {len(items_only):,}")
    print(f"MARC only (no items): {len(marc_only):,}")

    if items_only:
        print(f"\nMISSING MARC — {len(items_only):,} bib IDs in items but not in MARC:")
        for bid in sorted(items_only)[:20]:
            print(f"  .b{bid}")
        if len(items_only) > 20:
            print(f"  ... and {len(items_only) - 20:,} more")

    print(f"\nJoin coverage: {pct:.1f}%")
    if pct >= 99.9:
        print("Ready for FOLIO.")
    elif pct >= 95:
        print(f"WARNING: {len(items_only):,} bibs missing MARC. "
              f"These items won't join in FOLIO.")
    else:
        print(f"CRITICAL: {len(items_only):,} bibs missing MARC. "
              f"Investigate before sending to Hope.")


if __name__ == "__main__":
    main()
