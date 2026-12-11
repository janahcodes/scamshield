#!/usr/bin/env bash
# After a deploy: the site answers, and one known-bad demo link comes back "dangerous".
#   scripts/smoke-test.sh http://<app-url> http://<demo-site-url>
set -euo pipefail
BASE="${1:?app url}"; DEMO="${2:?demo site url}"

curl -fsS "$BASE/healthz" >/dev/null && echo "healthz ok"
curl -fsS "$BASE/readyz"  >/dev/null && echo "readyz ok"

ID=$(curl -fsS -X POST "$BASE/api/checks" -H 'content-type: application/json' \
  -d "{\"text\":\"ParcelPoint: pay your redelivery fee $DEMO/track.html?smoke=$(date +%s)\"}" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["checks"][0]["id"])')
echo "submitted check $ID"

for _ in $(seq 1 40); do
  OUT=$(curl -fsS "$BASE/api/checks/$ID")
  STATUS=$(echo "$OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')
  if [ "$STATUS" = "done" ]; then
    LEVEL=$(echo "$OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["verdict"]["level"])')
    echo "verdict: $LEVEL"
    [ "$LEVEL" = "dangerous" ] && { echo "SMOKE TEST PASSED"; exit 0; }
    echo "SMOKE TEST FAILED: expected dangerous"; exit 1
  fi
  sleep 3
done
echo "SMOKE TEST FAILED: no verdict within 2 minutes"; exit 1
