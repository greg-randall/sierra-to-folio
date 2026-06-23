"""
Stage 2a: Fetch all item records from the Sierra REST API.

Uses ID-range pagination (recommended by Sierra docs over offset).
Fetches in batches of 2000 (API system maximum) until the collection
is exhausted or --limit cap is reached.

Each batch is cached to data/cache-items/ as a JSON file, keyed by
start_id. Interrupted runs resume from the last cached batch.
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from tqdm import tqdm

from sierra_client import SierraClient

load_dotenv()

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
CACHE_DIR = DATA_DIR / "cache-items"
CACHE_DIR.mkdir(exist_ok=True)

# Sierra API system maximum per request
BATCH_SIZE = 2000
BIBIDS_THRESHOLD = 0.95
START_ID = 1000001  # Lowest known item ID in this system


def batch_filename(start_id):
    """Cache file path for a batch starting at the given ID."""
    return CACHE_DIR / f"batch_{start_id:07d}.json"


def load_cached_batches(max_age_hours=None):
    """Scan cache directory for existing batch files.

    Args:
        max_age_hours: If set, ignore files older than this many hours.

    Returns:
        (cached_batches, next_start_id, cached_record_count)
    """
    cached = sorted(CACHE_DIR.glob("batch_*.json"))
    if not cached:
        return [], START_ID, 0

    now = time.time()
    age_cutoff = now - (max_age_hours * 3600) if max_age_hours else 0

    batches = []
    total = 0
    highest_seen = START_ID - 1

    for cf in cached:
        if max_age_hours and cf.stat().st_mtime < age_cutoff:
            continue  # Expired
        try:
            with open(cf) as f:
                data = json.load(f)
            start = data.get("_start_id", 0)
            count = len(data.get("entries", []))
            batches.append({"start": start, "count": count, "file": cf})
            total += count
            if start > highest_seen:
                highest_seen = start
        except Exception:
            continue

    next_id = highest_seen + BATCH_SIZE if batches else START_ID
    return batches, next_id, total


def fetch_batch(client, start_id, limit, debug=False):
    """Fetch one batch of items using ID-range pagination.

    Uses raw httpx when debugging to capture server timing and response size.
    """
    import json as _json
    import httpx

    id_range = f"[{start_id},]"

    t0 = time.monotonic()

    # Authenticate and make request directly to capture response metadata
    if client._token_expired:
        client.authenticate()
    headers = {"Authorization": f"Bearer {client._token_info['access_token']}"}
    url = f"{client.base_url}items"

    try:
        resp = client._http.get(url, params={"id": id_range, "limit": limit},
                                headers=headers)
        if resp.status_code == 401:
            client.authenticate()
            headers["Authorization"] = f"Bearer {client._token_info['access_token']}"
            resp = client._http.get(url, params={"id": id_range, "limit": limit},
                                    headers=headers)
        resp.raise_for_status()
    except Exception as e:
        t_total = time.monotonic() - t0
        print(f"  [{start_id:>8}] ERROR  time={t_total:.2f}s  {e}")
        return None

    t_total = time.monotonic() - t0
    server_s = f"{resp.elapsed.total_seconds():.2f}s" if resp.elapsed else "?"
    data = resp.json()
    entries = data.get("entries", [])
    n = len(entries)
    size = len(resp.content)
    truncated = n < limit

    if debug:
        print(f"  [{start_id:>8}] {n:>5} recs  "
              f"total={t_total:.2f}s  server={server_s}  "
              f"size={size:,}B  truncated={truncated}")

    if "entries" not in data:
        print(f"\n  ERROR: response missing 'entries' key")
        return None

    return entries


def save_batch(start_id, entries):
    """Save a batch to its cache file."""
    data = {
        "_start_id": start_id,
        "_batch_size": BATCH_SIZE,
        "_fetched_at": datetime.now(timezone.utc).isoformat(),
        "entries": entries,
    }
    cf = batch_filename(start_id)
    with open(cf, "w") as f:
        json.dump(data, f)


def combine_cached(cached_batches):
    """Combine all cached batch files into a single list of entries,
    deduplicating and computing stats.

    Returns:
        (all_entries, total_deleted, active_with_bib, active_without_bib)
    """
    all_entries = []
    seen_ids = set()
    total_deleted = 0
    active_with_bib = 0
    active_without_bib = 0

    for cb in cached_batches:
        try:
            with open(cb["file"]) as f:
                data = json.load(f)
        except Exception:
            continue
        for e in data.get("entries", []):
            eid = e.get("id")
            if eid and eid not in seen_ids:
                seen_ids.add(eid)
                all_entries.append(e)
                if e.get("deleted"):
                    total_deleted += 1
                elif e.get("bibIds"):
                    active_with_bib += 1
                else:
                    active_without_bib += 1

    return all_entries, total_deleted, active_with_bib, active_without_bib


def main():
    parser = argparse.ArgumentParser(
        description="Stage 2a: Fetch all item records from Sierra API"
    )
    parser.add_argument("--limit", type=int, default=0,
                        help="Cap total records (default: no limit, pull everything)")
    parser.add_argument("--no-cache", action="store_true",
                        help="Ignore cached batches and start fresh")
    parser.add_argument("--verbose", action="store_true",
                        help="Show per-batch detail")
    parser.add_argument("--debug", action="store_true",
                        help="Show full URL, timing, and response metadata per request")
    parser.add_argument("--delay", type=float, default=0.1,
                        help="Seconds between API requests (default: 0.1)")
    parser.add_argument("--max-cache-age", type=float, default=24,
                        help="Ignore cached files older than N hours (default: 24)")
    args = parser.parse_args()

    folio_domain = os.getenv("OUTPUT_PREFIX", "unknown")
    date_str = datetime.now().strftime("%Y-%m-%d")
    OUTPUT_FILE = DATA_DIR / f"{folio_domain}_items_raw_{date_str}.json"
    LOG_FILE = DATA_DIR / f"{folio_domain}_stage2a_{date_str}_log.txt"

    print("=== Stage 2a: Fetch All Item Records ===\n")
    print(f"Batch size: {BATCH_SIZE} (Sierra API max)")
    print(f"Pagination: ID-range (id=[start,])")
    print(f"Request delay: {args.delay}s")
    print(f"Cache max age: {args.max_cache_age}h")
    print(f"Cache: {CACHE_DIR}")
    limit_str = f"{args.limit:,}" if args.limit else "no limit"
    print(f"Record cap: {limit_str}")
    print(f"Output: {OUTPUT_FILE}\n")

    # Load cached batches
    if args.no_cache:
        # Clear cache
        import shutil
        shutil.rmtree(CACHE_DIR, ignore_errors=True)
        CACHE_DIR.mkdir(exist_ok=True)
        cached_batches, next_id, cached_count = [], START_ID, 0
        print("Cache cleared (--no-cache). Starting fresh.\n")
    else:
        cached_batches, next_id, cached_count = load_cached_batches(args.max_cache_age)
        if cached_batches:
            print(f"Resuming from cached state: {len(cached_batches)} batches, "
                  f"{cached_count:,} records cached.")
            print(f"Next start ID: {next_id:,}\n")

    client = SierraClient()

    # Collection size estimate (independent of batch cache).
    # Probed once via binary search, saved to data/.collection_size.
    SIZE_FILE = DATA_DIR / ".collection_size"
    if SIZE_FILE.exists():
        estimated_total = int(SIZE_FILE.read_text().strip())
    else:
        print("Estimating collection size...", end=" ", flush=True)

        def _has_records(cid):
            """Quick check: does an ID return records? 404 = no records."""
            try:
                r = client.get("items", {"id": f"[{cid},]", "limit": 1})
                return bool(r.get("entries"))
            except Exception:
                return False

        # Fixed checkpoints then doubling after 10M.
        # Use the first probe that FAILS as the upper bound (over-estimate
        # is better for a progress bar than under-estimate).
        upper_bound = None
        checkpoints = [
            1_025_000, 1_050_000, 1_100_000, 1_250_000,
            1_500_000, 1_750_000, 2_000_000, 2_500_000,
            3_000_000, 4_000_000, 5_000_000, 7_500_000,
            10_000_000,
        ]
        idx = 0
        while idx < len(checkpoints):
            probe = checkpoints[idx]
            if _has_records(probe):
                idx += 1
            else:
                upper_bound = probe
                break
        # If we exhausted checkpoints, double from 10M
        if upper_bound is None:
            probe = 20_000_000
            while _has_records(probe):
                probe *= 2
            upper_bound = probe
        estimated_total = max(upper_bound - START_ID, cached_count)
        SIZE_FILE.write_text(str(estimated_total))
        print(f"~{estimated_total:,} IDs (upper bound {upper_bound:,})")

    start_id = next_id
    t_start = time.time()
    pbar = tqdm(desc="Fetching items", unit=" records", unit_scale=True,
                total=estimated_total, initial=cached_count)

    errors_in_a_row = 0
    while True:
        if args.limit and cached_count >= args.limit:
            break

        entries = fetch_batch(client, start_id, BATCH_SIZE, debug=args.debug)

        if entries is None:
            errors_in_a_row += 1
            if errors_in_a_row >= 5:
                print(f"\n5 consecutive errors — end of collection.")
                break
            start_id += BATCH_SIZE
            continue

        errors_in_a_row = 0

        if not entries:
            break

        # Save immediately to cache
        save_batch(start_id, entries)
        cached_batches.append({
            "start": start_id,
            "count": len(entries),
            "file": batch_filename(start_id),
        })
        cached_count += len(entries)
        pbar.update(len(entries))

        if args.verbose:
            active_in = sum(1 for e in entries if not e.get("deleted"))
            deleted_in = sum(1 for e in entries if e.get("deleted"))
            print(f"  batch start={start_id}: {len(entries)} records "
                  f"({active_in} active, {deleted_in} deleted) "
                  f"total cached: {cached_count:,}")

        if len(entries) < BATCH_SIZE:
            break

        start_id += BATCH_SIZE
        time.sleep(args.delay)

    pbar.close()

    # Save actual collection size for future runs
    if start_id > START_ID:
        SIZE_FILE.write_text(str(start_id - START_ID))

    # Combine cached batches into final output
    print(f"\nCombining {len(cached_batches)} cached batches...")
    all_entries, total_deleted, active_with_bib, active_without_bib = \
        combine_cached(cached_batches)

    combined = {
        "entries": all_entries,
        "_fetched_at": datetime.now(timezone.utc).isoformat(),
        "_total": len(all_entries),
        "_batches": len(cached_batches),
        "_deleted": total_deleted,
    }
    with open(OUTPUT_FILE, "w") as f:
        json.dump(combined, f, indent=2)

    total_active = len(all_entries) - total_deleted
    bibids_pct = active_with_bib / total_active if total_active else 0

    elapsed = time.time() - t_start
    rate = len(all_entries) / elapsed if elapsed > 0 else 0

    print(f"\n{'='*60}")
    print(f"COMPLETE:")
    print(f"  Cached batches: {len(cached_batches)}")
    print(f"  Total records: {len(all_entries):,}")
    print(f"  Active: {total_active:,}")
    print(f"  Deleted: {total_deleted:,}")
    print(f"  Active with bibIds: {active_with_bib:,} ({bibids_pct:.1%})")
    print(f"  Active without bibIds: {active_without_bib:,}")
    print(f"  Elapsed: {elapsed:.0f}s  ({rate:.0f} records/s)")

    if bibids_pct < BIBIDS_THRESHOLD:
        print(f"\nWARNING: bibIds coverage below {BIBIDS_THRESHOLD:.0%} threshold!")
    else:
        print(f"bibIds coverage meets {BIBIDS_THRESHOLD:.0%} threshold.")

    print(f"\nOutput: {OUTPUT_FILE}")
    print(f"Cache: {CACHE_DIR} ({len(cached_batches)} files)")

    now = datetime.now(timezone.utc).isoformat()
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write(f"=== STAGE 2a LOG {now} ===\n\n")
        f.write(f"PAGINATION: ID-range, batch size {BATCH_SIZE}\n")
        f.write(f"LIMIT: {args.limit if args.limit else 'none'}\n\n")
        f.write(f"RESULTS:\n")
        f.write(f"  Cached batches:        {len(cached_batches)}\n")
        f.write(f"  Total records:         {len(all_entries):,}\n")
        f.write(f"  Active:                {total_active:,}\n")
        f.write(f"  Deleted:               {total_deleted:,}\n")
        f.write(f"  Active with bibIds:    {active_with_bib:,}\n")
        f.write(f"  Active without bibIds: {active_without_bib:,}\n")
        f.write(f"  bibIds coverage:       {bibids_pct:.1%}\n")
        f.write(f"  Elapsed:               {elapsed:.0f}s\n")
        f.write(f"  Rate:                  {rate:.0f} records/s\n")
        f.write(f"  Output:                {OUTPUT_FILE}\n")
        f.write(f"\n--- END LOG ---\n")

    print(f"Log: {LOG_FILE}")
    print(f"Stage 2a complete. Ready for Stage 3.")


if __name__ == "__main__":
    main()
