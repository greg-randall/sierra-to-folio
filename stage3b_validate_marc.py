"""
Stage 3b: Validate concatenated MARC output from Stage 2b.

Reads the combined .mrc file, validates with pymarc, and reports
statistics: record count, bib ID range, 035$a coverage, OCLC numbers,
date ranges, and file size.
"""

import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from pymarc import MARCReader

load_dotenv()

DATA_DIR = Path("data")


def main():
    parser = argparse.ArgumentParser(
        description="Stage 3b: Validate MARC output"
    )
    parser.add_argument("--input", help="Input .mrc file (default: auto-discover)")
    parser.add_argument("--date", help="Date stamp for output filename (default: today)")
    parser.add_argument("--verbose", action="store_true", help="Show per-record detail")
    args = parser.parse_args()

    folio_domain = os.getenv("OUTPUT_PREFIX", "unknown")
    date_str = args.date or datetime.now().strftime("%Y-%m-%d")
    STATS_FILE = DATA_DIR / f"{folio_domain}_bibs_stats_{date_str}.txt"
    LOG_FILE = DATA_DIR / f"{folio_domain}_stage3b_{date_str}_log.txt"

    # Auto-discover input
    if args.input:
        input_file = Path(args.input)
    else:
        candidates = sorted(DATA_DIR.glob("*_bibs_*.mrc"))
        if not candidates:
            sys.exit("ERROR: No .mrc file found. Run stage2b_marc.py first.")
        input_file = candidates[-1]

    print(f"=== Stage 3b: MARC Validation ===\n")
    print(f"Input: {input_file}")

    # ---- PARSE ----
    total = 0
    missing_035a = 0
    malformed_035a = 0
    missing_001 = 0
    bib_ids = []
    oclc_numbers = []
    earliest_date = None
    latest_date = None
    errors = []

    with open(input_file, "rb") as f:
        reader = MARCReader(f, to_unicode=True)
        for rec in reader:
            if rec is None:
                errors.append(f"record {total}: pymarc returned None (corrupt)")
                continue
            total += 1

            # 035$a — Sierra bib ID (may be in any 035, not just the first)
            found_sierra = False
            for f035 in rec.get_fields("035"):
                subs = f035.get_subfields("a")
                if not subs:
                    continue
                val = subs[0]
                if val.startswith(".b"):
                    val = val[2:]  # strip .b prefix
                    val = val.rstrip("x")  # strip optional check digit
                    try:
                        bid = int(val)
                        bib_ids.append(bid)
                        found_sierra = True
                        break
                    except ValueError:
                        malformed_035a += 1
            if not found_sierra:
                missing_035a += 1

            # 001 — OCLC number
            try:
                f001 = rec["001"]
            except KeyError:
                f001 = None
            if f001 and f001.data:
                try:
                    oclc_numbers.append(int(f001.data))
                except ValueError:
                    pass
            else:
                missing_001 += 1

            # 008 — date (positions 00-05 = YYMMDD)
            try:
                f008 = rec["008"]
            except KeyError:
                f008 = None
            if f008 and f008.data and len(f008.data) >= 6:
                date_str_marc = f008.data[:6]
                try:
                    yr = int(date_str_marc[:2])
                    yr = 1900 + yr if yr > 50 else 2000 + yr  # MARC century
                    mo = int(date_str_marc[2:4])
                    dy = int(date_str_marc[4:6])
                    if 1 <= mo <= 12 and 1 <= dy <= 31:
                        if earliest_date is None or (yr, mo, dy) < earliest_date:
                            earliest_date = (yr, mo, dy)
                        if latest_date is None or (yr, mo, dy) > latest_date:
                            latest_date = (yr, mo, dy)
                except ValueError:
                    pass

            if args.verbose and total <= 5:
                bid_str = f".b{bib_ids[-1]}" if bib_ids else "?"
                oclc_str = str(oclc_numbers[-1]) if oclc_numbers else "?"
                print(f"  {total}: bib={bid_str}  oclc={oclc_str}")

    # ---- STATS ----
    file_size = input_file.stat().st_size

    print(f"\n{'='*60}")
    print(f"VALIDATION RESULTS:")
    print(f"  File:              {input_file}")
    print(f"  File size:         {file_size:,} bytes ({file_size/1024/1024:.1f} MB)")
    print(f"  Total records:     {total:,}")
    print(f"  With 035$a:       {len(bib_ids):,}")
    print(f"  Missing 035$a:    {missing_035a:,}")
    print(f"  Malformed 035$a:  {malformed_035a:,}")
    print(f"  With 001 (OCLC):   {len(oclc_numbers):,}")
    print(f"  Missing 001:       {missing_001:,}")
    if bib_ids:
        print(f"  Bib ID range:      {min(bib_ids):,} — {max(bib_ids):,}")
    if oclc_numbers:
        print(f"  OCLC range:        {min(oclc_numbers):,} — {max(oclc_numbers):,}")
    if earliest_date:
        print(f"  Date range (008):  {earliest_date[0]}-{earliest_date[1]:02d}-{earliest_date[2]:02d}"
              f" — {latest_date[0]}-{latest_date[1]:02d}-{latest_date[2]:02d}")
    if errors:
        print(f"  Corrupt records:   {len(errors):,}")
    print(f"  Coverage (035$a): {len(bib_ids)/total*100:.1f}%" if total else "  Coverage: N/A")

    # ---- WRITE LOGS ----
    now = datetime.now(timezone.utc).isoformat()
    lines = []
    lines.append(f"=== STAGE 3b MARC VALIDATION — {now} ===")
    lines.append(f"")
    lines.append(f"INPUT:  {input_file}")
    lines.append(f"FILE SIZE: {file_size:,} bytes ({file_size/1024/1024:.1f} MB)")
    lines.append(f"")
    lines.append(f"RESULTS:")
    lines.append(f"  Total records:     {total:,}")
    lines.append(f"  With 035$a:       {len(bib_ids):,}")
    lines.append(f"  Missing 035$a:    {missing_035a:,}")
    lines.append(f"  Malformed 035$a:  {malformed_035a:,}")
    lines.append(f"  With 001:          {len(oclc_numbers):,}")
    lines.append(f"  Missing 001:       {missing_001:,}")
    if bib_ids:
        lines.append(f"  Bib ID range:      {min(bib_ids):,} — {max(bib_ids):,}")
    if oclc_numbers:
        lines.append(f"  OCLC range:        {min(oclc_numbers):,} — {max(oclc_numbers):,}")
    if earliest_date:
        lines.append(f"  Date range (008):  {earliest_date[0]}-{earliest_date[1]:02d}-{earliest_date[2]:02d}"
                     f" — {latest_date[0]}-{latest_date[1]:02d}-{latest_date[2]:02d}")
    if errors:
        lines.append(f"  Corrupt records:   {len(errors):,}")
    lines.append(f"  Coverage (035$a): {len(bib_ids)/total*100:.1f}%" if total else "  Coverage: N/A")
    lines.append(f"")
    lines.append(f"--- END LOG ---")

    with open(STATS_FILE, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    for line in lines:
        print(line, file=sys.stderr if line.startswith("=") else sys.stdout)
    # Re-print line by line to stdout for visibility
    print(f"\nStats: {STATS_FILE}")
    print(f"Stage 3b complete.")


if __name__ == "__main__":
    main()
