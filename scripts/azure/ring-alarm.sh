#!/usr/bin/env bash
# Ring the alarm on purpose: dead-letter one message so the "dead-letter"
# alert emails the operator. Run it about 5 minutes before the demo.
#
# How: put a deliberately broken message on the verdict queue and read it
# 3 times without deleting it (as if a worker had failed it 3 times). The
# verdict worker scales up for it, sees it has been tried too often, parks it
# in "verdict-poison" and records the DeadLettered metric. The alert rule
# checks every 5 minutes, so the email arrives within about 5-10 minutes.
#
#   scripts/azure/ring-alarm.sh          ring it
#   scripts/azure/ring-alarm.sh --clear  empty the dead-letter queue afterwards
set -euo pipefail
cd "$(dirname "$0")/../.."

RG=$(terraform -chdir=infra/azure output -raw resource_group)
SA=$(terraform -chdir=infra/azure output -raw storage_account)
KEY=$(az storage account keys list -n "$SA" -g "$RG" --query "[0].value" -o tsv)
q() { az storage message "$@" --account-name "$SA" --account-key "$KEY" -o none --only-show-errors; }

if [[ "${1:-}" == "--clear" ]]; then
  q clear -q verdict-poison
  echo "Dead-letter queue emptied."
  exit 0
fi

q put -q verdict --content '{"b": {"alarm_test": true}, "t": null}'
for i in 1 2 3; do
  q get -q verdict --visibility-timeout 1
  sleep 2
done

echo "Alarm rung: a broken message is on the verdict queue, already failed 3 times."
echo "The verdict worker will dead-letter it within about a minute;"
echo "the alert email should arrive within 5-10 minutes."
