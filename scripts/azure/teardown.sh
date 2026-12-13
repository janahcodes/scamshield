#!/usr/bin/env bash
# Delete everything deploy.sh created (the whole scamshield-rg resource group).
#   scripts/azure/teardown.sh [--yes]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
SUB=$(az account show --query id -o tsv)
if [ "${1:-}" != "--yes" ]; then
  read -r -p "Delete ALL ScamShield resources in subscription $SUB? Type yes: " ok
  [ "$ok" = "yes" ] || { echo "cancelled"; exit 1; }
fi
cd "$ROOT/infra/azure"
export ARM_SUBSCRIPTION_ID="$SUB"
terraform destroy -input=false -auto-approve || { az group delete --name scamshield-rg --yes; az group delete --name scamshield-sandbox-rg --yes; }
echo "Deleted."
