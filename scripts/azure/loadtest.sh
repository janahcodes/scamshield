#!/usr/bin/env bash
# Load test against the deployed app; watch the sandbox replicas scale in the dashboard.
#   scripts/azure/loadtest.sh [count] [rate-per-second]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT/infra/azure"
APP=$(terraform output -raw app_url); DEMO=$(terraform output -raw demo_site_url)
TOKEN=$(terraform output -raw loadtest_token)
mkdir -p "$ROOT/evidence"
python3 "$ROOT/scripts/loadtest.py" --base "$APP" --target "$DEMO/track.html" \
  --count "${1:-200}" --rate "${2:-5}" --token "$TOKEN" --timeout 900 --out "$ROOT/evidence/loadtest-azure"
