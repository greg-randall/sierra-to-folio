"""
Stage 2b: Export bibliographic MARC records from the Sierra REST API.

Pulls individual bib MARCXML via GET /bibs/{id}/marc with threaded
connection pooling. No 100-file cap, no server-side batch generation.
Converts MARCXML to MARC21 binary for FOLIO compatibility.
"""

import argparse
import csv
import json
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv
from pymarc import parse_xml_to_array
from tqdm import tqdm

from sierra_client import SierraClient

load_dotenv()

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
CACHE_DIR = DATA_DIR / "cache-marc-requests"
CACHE_DIR.mkdir(exist_ok=True)
SUBDIRS = 100

BATCH_SIZE = 500
DEFAULT_WORKERS = 8


def _cache_path_xml(bid):
    """Path for a single bib's raw MARCXML cache file."""
    try:
        int(bid)
    except ValueError:
        raise ValueError(f"Non-numeric bib ID: {bid}")
    subdir = CACHE_DIR / f"{int(bid) % SUBDIRS:02d}"
    subdir.mkdir(exist_ok=True)
    return subdir / f"bib_{bid}.xml"

def _atomic_write(path, data):
    """Write data to path atomically (temp file + rename)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(path)  # replace not rename — overwrites on Windows
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        raise  # Let caller handle — this is a real failure


def load_bib_ids(path):
    """Extract unique bib IDs from items TSV or raw JSON."""
    ids = set()
    if path.suffix == ".json":
        with open(path) as f:
            data = json.load(f)
        for entry in data.get("entries", []):
            for raw in entry.get("bibIds", []):
                ids.add(raw)
    else:
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter="\t"):
                for raw in row.get("bib_ids", "").split(";"):
                    raw = raw.strip()
                    if raw.startswith(".b"):
                        ids.add(raw[2:])
    return sorted(ids)


def pull_bib(client, base, headers, bid, debug=False):
    """Pull MARCXML for a single bib.

    Returns (bid, xml_bytes, error_reason).
    error_reason is None on success, or a string like "404", "timeout", "5xx".
    """
    try:
        r = client.get(f"{base}bibs/{bid}/marc", headers=headers, timeout=25)
        if r.status_code == 200:
            if debug:
                tqdm.write(f"  bib {bid}: 200 {len(r.content)}B")
            return bid, r.content, None
        reason = str(r.status_code)
        if debug:
            tqdm.write(f"  bib {bid}: {reason}")
        return bid, None, reason
    except httpx.TimeoutException:
        if debug:
            tqdm.write(f"  bib {bid}: timeout")
        return bid, None, "timeout"
    except httpx.NetworkError:
        if debug:
            tqdm.write(f"  bib {bid}: network")
        return bid, None, "network"
    except Exception:
        if debug:
            tqdm.write(f"  bib {bid}: error")
        return bid, None, "error"


def refresh_token(c):
    """Check/refresh SierraClient token. Returns fresh auth headers."""
    if c._token_expired:
        c.authenticate()
    return {
        "Authorization": f"Bearer {c._token_info['access_token']}",
        "Accept": "application/marc-xml",
    }


def xml_to_marc(xml_bytes, bib_id):
    """Convert MARCXML bytes to MARC21 binary, injecting 035$a with bib ID."""
    import tempfile
    tmp_path = None
    try:
        tag = (
            f'<marcxml:datafield tag="035" ind1=" " ind2=" ">'
            f'<marcxml:subfield code="a">.b{bib_id}</marcxml:subfield>'
            f'</marcxml:datafield>'
        )
        injected = xml_bytes.decode("utf-8").replace("</marcxml:record>",
                                                      tag + "</marcxml:record>")
        # Validate injection succeeded
        if f".b{bib_id}" not in injected:
            return None
        with tempfile.NamedTemporaryFile(suffix=".xml", delete=False) as tmp:
            tmp.write(injected.encode())
            tmp_path = tmp.name
        records = parse_xml_to_array(tmp_path)
        if records:
            return records[0].as_marc()
    except Exception:
        pass
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)
    return None


def _find_input():
    """Auto-discover the latest items data file."""
    for pattern in ["*_items_*.tsv", "*_items_raw_*.json"]:
        candidates = sorted(DATA_DIR.glob(pattern))
        if candidates:
            return candidates[-1]
    return None


def main():
    parser = argparse.ArgumentParser(
        description="Stage 2b: Export MARC records (individual pulls, threaded)"
    )
    parser.add_argument("--input", type=str, default=None,
                        help="Items file (default: auto-discover)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                        help=f"Thread count (default: {DEFAULT_WORKERS})")
    parser.add_argument("--limit", type=int, default=0,
                        help="Cap total bib IDs")
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--debug", action="store_true",
                        help="Log per-request status")
    parser.add_argument("--max-cache-age", type=float, default=24,
                        help="Ignore cached XML older than N hours (default: 24)")
    args = parser.parse_args()

    folio_domain = os.getenv("OUTPUT_PREFIX", "unknown")
    date_str = datetime.now().strftime("%Y-%m-%d")
    OUTPUT_FILE = DATA_DIR / f"{folio_domain}_bibs_{date_str}.mrc"
    LOG_FILE = DATA_DIR / f"{folio_domain}_stage2b_{date_str}_log.txt"

    # Load IDs
    input_path = Path(args.input) if args.input else _find_input()
    if not input_path or not input_path.exists():
        sys.exit("ERROR: No items file found. Run stage2a first.")
    print(f"=== Stage 2b: MARC Bibliographic Export ===\n")
    print(f"Source: {input_path}")
    print(f"Workers: {args.workers}")
    print(f"Method: individual bib MARCXML pulls (no file cap)")

    all_ids = load_bib_ids(input_path)
    print(f"Bib IDs: {len(all_ids):,}")
    if args.limit:
        all_ids = all_ids[:args.limit]
        print(f"Capped at --limit {args.limit:,}: {len(all_ids):,} IDs")

    # Handle --no-cache
    if args.no_cache:
        shutil.rmtree(CACHE_DIR, ignore_errors=True)
        CACHE_DIR.mkdir(exist_ok=True)

    # Clean up .tmp files from crashed runs
    for tmp_file in CACHE_DIR.glob("**/*.tmp"):
        tmp_file.unlink(missing_ok=True)

    # Filter expired + already-cached (use glob instead of 230K stat calls)
    now = time.time()
    age_cutoff = now - (args.max_cache_age * 3600) if args.max_cache_age else 0
    to_fetch = []
    already_cached = 0
    expired = 0

    # Build set of cached bids from filesystem in one pass
    cached_bids = set()
    for cf in CACHE_DIR.glob("**/bib_*.xml"):
        try:
            bid = cf.stem.removeprefix("bib_")
            if args.max_cache_age and cf.stat().st_mtime < age_cutoff:
                cf.unlink()
            else:
                cached_bids.add(bid)
        except (ValueError, OSError):
            continue

    for bid in all_ids:
        if bid in cached_bids:
            already_cached += 1
        else:
            to_fetch.append(bid)

    print(f"To fetch: {len(all_ids):,}")
    if already_cached:
        print(f"  Cached: {already_cached:,}")
    if expired:
        print(f"  Expired (> {args.max_cache_age}h): {expired:,}")
    print(f"  Remaining: {len(to_fetch):,}")
    if to_fetch:
        print(f"\nEstimated: {len(to_fetch) / 109 / 60:.0f} min "
              f"(at ~109 rec/s with {args.workers} workers)\n")

    def _safe_auth(sierra_client):
        """Refresh token with retry. Exits on persistent failure."""
        for retry_attempt in range(5):
            try:
                sierra_client.authenticate()
                return
            except Exception:
                if retry_attempt < 4:
                    time.sleep(2 ** retry_attempt)
                else:
                    sys.exit("ERROR: Token refresh failed after 5 attempts. "
                             "Check network and credentials.")

    # Auth (guarded with retry)
    c = SierraClient()
    _safe_auth(c)

    # Shared httpx client with connection pooling
    client = httpx.Client(
        timeout=30,
        limits=httpx.Limits(max_keepalive_connections=args.workers * 2,
                            max_connections=args.workers * 4),
    )

    # Progress
    pbar = tqdm(total=len(all_ids), desc="Fetching MARC", unit=" recs",
                initial=already_cached)
    total_ok = already_cached
    total_miss = 0
    failed_ids = []
    error_counts = {"404": 0, "401": 0, "timeout": 0, "network": 0, "error": 0, "5xx": 0}

    # Single executor for all chunks
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        for chunk_start in range(0, len(to_fetch), BATCH_SIZE):
            chunk = to_fetch[chunk_start:chunk_start + BATCH_SIZE]

            # Refresh token periodically (every 30 min)
            if time.time() - c._token_info.get("_fetched_at", 0) > 1800:
                _safe_auth(c)

            headers = refresh_token(c)
            futures = {ex.submit(pull_bib, client, c.base_url, headers, bid,
                                 args.debug): bid
                       for bid in chunk}

            for f in as_completed(futures):
                bid, xml_bytes, reason = f.result()
                if xml_bytes:
                    try:
                        # Convert to MARC21 binary now (parallelized across threads)
                        marc_bin = xml_to_marc(xml_bytes, bid)
                        if marc_bin:
                            _atomic_write(_cache_path_xml(bid), marc_bin)
                            total_ok += 1
                        else:
                            total_miss += 1
                            failed_ids.append(bid)
                            error_counts["error"] += 1
                    except Exception:
                        total_miss += 1
                        failed_ids.append(bid)
                        error_counts["error"] += 1
                        if args.debug:
                            tqdm.write(f"  bib {bid}: cache write failed")
                else:
                    total_miss += 1
                    failed_ids.append(bid)
                    if reason:
                        if reason == "401":
                            error_counts["401"] += 1
                        elif reason == "404":
                            error_counts["404"] += 1
                        elif reason == "timeout":
                            error_counts["timeout"] += 1
                        elif reason == "network":
                            error_counts["network"] += 1
                        elif reason.startswith("5"):
                            error_counts["5xx"] += 1
                        else:
                            error_counts["error"] += 1
                pbar.update(1)

    pbar.close()
    client.close()

    # Combine: only include cached files for bib IDs in the current ID list
    combined = 0
    bid_set = set(all_ids)
    marc_files = [cf for cf in CACHE_DIR.glob("**/bib_*.xml")
                  if cf.stem.removeprefix("bib_") in bid_set]
    print(f"\nCombining {len(marc_files):,} cached records "
          f"(of {len(all_ids):,} bib IDs)...")
    with open(OUTPUT_FILE, "wb") as out:
        for cf in marc_files:
            out.write(cf.read_bytes())
            combined += 1

    missing = len(all_ids) - combined
    print(f"Wrote {combined:,} records to {OUTPUT_FILE}")
    if missing > 0:
        print(f"WARNING: {missing} bib IDs have no cached MARC. "
              f"Re-run to fetch them.")

    # Summary
    print(f"\n{'='*60}")
    print(f"COMPLETE:")
    print(f"  Found: {total_ok:,}")
    print(f"  Missed: {total_miss:,}")
    print(f"  Combined: {combined:,}")
    if total_ok != combined:
        print(f"  WARNING: found {total_ok:,} but only combined {combined:,} "
              f"({total_ok - combined:,} missing from cache)")
    if failed_ids:
        print(f"  Failed IDs (first 10): {failed_ids[:10]}")
    if any(error_counts.values()):
        print(f"  Error breakdown:")
        for reason, count in sorted(error_counts.items()):
            if count:
                print(f"    {reason}: {count:,}")
    print(f"  Output: {OUTPUT_FILE}")

    now_ts = datetime.now(timezone.utc).isoformat()
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write(f"=== STAGE 2b LOG {now_ts} ===\n\n")
        f.write(f"SOURCE:   {input_path}\n")
        f.write(f"METHOD:   Individual bib MARCXML pulls\n")
        f.write(f"WORKERS:  {args.workers}\n")
        f.write(f"FOUND:    {total_ok:,}\n")
        f.write(f"MISSED:   {total_miss:,}\n")
        f.write(f"COMBINED: {combined:,}\n")
        f.write(f"ERRORS:   {dict(error_counts)}\n")
        if failed_ids:
            f.write(f"FAILED_IDS: {failed_ids[:100]}\n")
        f.write(f"OUTPUT:   {OUTPUT_FILE}\n")
        f.write(f"\n--- END LOG ---\n")

    print(f"Log: {LOG_FILE}")
    print(f"Stage 2b complete.")


if __name__ == "__main__":
    main()
