#!/usr/bin/env bash
# Uploads an output dir to the R2 bucket: every subdir (days/, catalog/) first, then the top-level files that name them
# (days.json, catalog.json), so an index never names a missing file. Needs R2_ACCOUNT_ID, R2_BUCKET, R2_ACCESS_KEY_ID and
# R2_SECRET_ACCESS_KEY; DRY_RUN=1 prints the uploads instead. A subdir's files never change once written, so they
# cache for a year; the top-level files for five minutes.
set -euo pipefail
shopt -s nullglob
indexes=("$1"/*.json)
(( ${#indexes[@]} )) || { echo "nothing to upload"; exit 0; }
export AWS_ACCESS_KEY_ID="$R2_ACCESS_KEY_ID" AWS_SECRET_ACCESS_KEY="$R2_SECRET_ACCESS_KEY" AWS_DEFAULT_REGION=auto
# aws-cli 2.23+ adds checksums by default that R2's docs say to send only when required.
export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
s3() { ${DRY_RUN:+echo} aws s3 cp --endpoint-url "https://$R2_ACCOUNT_ID.r2.cloudflarestorage.com" --content-type application/json "$@"; }
for dir in "$1"/*/; do
  s3 --recursive "${dir%/}" "s3://$R2_BUCKET/$(basename "$dir")" --cache-control "public, max-age=31536000, immutable"
done
for file in "${indexes[@]}"; do
  s3 "$file" "s3://$R2_BUCKET/$(basename "$file")" --cache-control "public, max-age=300"
done
