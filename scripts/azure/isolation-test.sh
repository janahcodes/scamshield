#!/usr/bin/env bash
# Runs the sandbox isolation self-test as a Container Apps job (sandbox image,
# sandbox identity, sandbox environment) and saves the result to evidence/.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
JOB=scamshield-job-selftest
RG=$(az containerapp job list --query "[?name=='$JOB'].resourceGroup | [0]" -o tsv)
EXEC=$(az containerapp job start -g "$RG" -n "$JOB" --query name -o tsv)
echo "started $EXEC; waiting for it to finish"
for _ in $(seq 1 60); do
  STATUS=$(az containerapp job execution show -g "$RG" -n "$JOB" --job-execution-name "$EXEC" --query properties.status -o tsv)
  case "$STATUS" in Succeeded|Failed) break ;; esac
  sleep 5
done
echo "execution status: $STATUS"
WS=$(az monitor log-analytics workspace show -g scamshield-rg -n scamshield-logs --query customerId -o tsv)
mkdir -p "$ROOT/evidence"
# Logs reach Log Analytics a minute or two after the run.
for _ in $(seq 1 24); do
  OUT=$(az monitor log-analytics query -w "$WS" --analytics-query \
    "ContainerAppConsoleLogs_CL | where ContainerJobName_s == '$JOB' and ContainerGroupName_s startswith '$EXEC' | order by TimeGenerated asc | project Log_s" \
    --query "[].Log_s" -o tsv 2>/dev/null || true)
  [ -n "$OUT" ] && break
  sleep 10
done
printf '%s\n' "$OUT" | tee "$ROOT/evidence/isolation-selftest-azure.txt"
