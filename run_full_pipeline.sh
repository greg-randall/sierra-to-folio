#!/usr/bin/env bash
# Full Sierra - FOLIO extraction pipeline
set -e

START_TIME=$(date '+%Y-%m-%d %H:%M:%S')
echo "============================================"
echo " FULL PIPELINE: Sierra - FOLIO Extraction"
echo " Started: $START_TIME"
echo "============================================"
echo ""

# Stage 1: Auth
echo "--- Stage 1: Authenticate ---"
python3 stage1_auth.py
echo ""

# Stage 2a: Items
echo "--- Stage 2a: Fetch All Items ---"
python3 stage2a_items.py --max-cache-age 168 --limit 10000
echo ""

# Stage 3a: Transform Items - TSV (runs before 2b)
echo "--- Stage 3a: Transform Items - TSV ---"
python3 stage3a_transform_items.py
echo ""

# Stage 2b: MARC (from filtered TSV)
echo "--- Stage 2b: Fetch MARC Records ---"
python3 stage2b_marc_requests.py --max-cache-age 168 --limit 10000
echo ""

# Stage 3b: Validate MARC
echo "--- Stage 3b: Validate MARC Output ---"
python3 stage3b_validate_marc.py || true
echo ""

# Stage 4: Join validation
echo "--- Stage 4: Validate Join Coverage ---"
python3 stage4_validate_join.py || true
echo ""

END_TIME=$(date '+%Y-%m-%d %H:%M:%S')
echo "============================================"
echo " PIPELINE COMPLETE"
echo " Started:  $START_TIME"
echo " Ended:    $END_TIME"
echo "============================================"
echo ""
echo "Output files:"
ls data/*_items_*.tsv data/*_bibs_*.mrc 2>/dev/null || true
