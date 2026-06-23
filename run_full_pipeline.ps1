# Full Sierra - FOLIO extraction pipeline
# Run from project root after moving old data/ folder

$ErrorActionPreference = "Continue"
$startTime = Get-Date

Write-Host "============================================" -ForegroundColor Cyan
Write-Host " FULL PIPELINE: Sierra - FOLIO Extraction" -ForegroundColor Cyan
Write-Host " Started: $($startTime.ToString('yyyy-MM-dd HH:mm:ss'))" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""

# Stage 1: Auth
Write-Host "--- Stage 1: Authenticate ---" -ForegroundColor Yellow
python3 stage1_auth.py
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 1 FAILED" -ForegroundColor Red; exit 1 }
Write-Host ""

# Stage 2a: Items (full pull, no limit)
Write-Host "--- Stage 2a: Fetch All Items ---" -ForegroundColor Yellow
python3 stage2a_items.py --max-cache-age 168 --limit 10000
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 2a FAILED" -ForegroundColor Red; exit 1 }
Write-Host ""

# Stage 3a: Transform items JSON - TSV (run before 2b — 2b reads bib IDs from TSV)
Write-Host "--- Stage 3a: Transform Items - TSV ---" -ForegroundColor Yellow
python3 stage3a_transform_items.py
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 3a FAILED" -ForegroundColor Red; exit 1 }
Write-Host ""

# Stage 2b: MARC (ID-list from items TSV, only active bibs)
Write-Host "--- Stage 2b: Fetch MARC Records ---" -ForegroundColor Yellow
python3 stage2b_marc_requests.py --max-cache-age 168 --limit 10000
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 2b FAILED" -ForegroundColor Red; exit 1 }
Write-Host ""

# Stage 3b: Validate MARC
Write-Host "--- Stage 3b: Validate MARC Output ---" -ForegroundColor Yellow
python3 stage3b_validate_marc.py
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 3b FAILED" -ForegroundColor Red }
Write-Host ""

# Stage 4: Validate items-to-MARC join
Write-Host "--- Stage 4: Validate Join Coverage ---" -ForegroundColor Yellow
python3 stage4_validate_join.py
if ($LASTEXITCODE -ne 0) { Write-Host "Stage 4 FAILED" -ForegroundColor Red }
Write-Host ""

# Summary
$endTime = Get-Date
$elapsed = $endTime - $startTime
Write-Host "============================================" -ForegroundColor Cyan
Write-Host " PIPELINE COMPLETE" -ForegroundColor Green
Write-Host " Elapsed: $($elapsed.ToString('hh\:mm\:ss'))" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Output files:" -ForegroundColor Yellow
Get-ChildItem data/*_items_*.tsv, data/*_bibs_*.mrc -Name | ForEach-Object { Write-Host "  $_" }
