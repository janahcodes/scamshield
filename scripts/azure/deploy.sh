#!/usr/bin/env bash
# One-command deploy of ScamShield to the Azure subscription you're signed in to.
#
#   az login
#   scripts/azure/deploy.sh you@example.com
#   LOCATION=westus2 scripts/azure/deploy.sh you@example.com   (another region)
#
# Steps: check tools -> register providers -> registry -> build images (in
# Azure with ACR Tasks, or locally if Tasks aren't allowed) -> everything else
# -> wait -> smoke test -> package the extension. Safe to run again.
set -euo pipefail
EMAIL="${1:?usage: scripts/azure/deploy.sh <alert-email>}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TF="$ROOT/infra/azure"
TAG="${IMAGE_TAG:-$(date +%Y%m%d%H%M%S)}"
say() { printf '\n==> %s\n' "$*"; }

say "Checking tools"
for t in az terraform docker python3 curl; do command -v "$t" >/dev/null || { echo "missing: $t"; exit 1; }; done
SUB=$(az account show --query id -o tsv 2>/dev/null) || { echo "Not signed in. Run: az login"; exit 1; }
echo "Subscription: $(az account show --query name -o tsv) ($SUB)"
export ARM_SUBSCRIPTION_ID="$SUB"

say "1/6 Registering resource providers (first time takes a few minutes)"
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.ContainerRegistry Microsoft.Storage \
         Microsoft.Insights Microsoft.ManagedIdentity Microsoft.AlertsManagement Microsoft.Consumption; do
  az provider register --namespace "$p" --wait >/dev/null 2>&1 || echo "  (could not register $p; continuing)"
done

say "2/6 Settings (infra/azure/terraform.tfvars)"
cd "$TF"
if [ ! -f terraform.tfvars ]; then
  cat > terraform.tfvars <<VARS
subscription_id      = "$SUB"
location             = "${LOCATION:-eastus2}"
alert_email          = "$EMAIL"
sandbox_min_replicas = 0  # browsers scale to zero when idle
monthly_budget_usd   = 30
VARS
  echo "wrote terraform.tfvars"
else
  echo "keeping existing terraform.tfvars"
fi
terraform init -input=false >/dev/null

say "3/6 Resource group and container registry"
terraform apply -input=false -auto-approve -var "image_tag=$TAG" \
  -target=azurerm_container_registry.main -target=azurerm_resource_group.main
ACR=$(terraform output -raw registry_name 2>/dev/null || terraform state show -no-color azurerm_container_registry.main | awk '/^ *name /{gsub(/"/,"",$3); print $3; exit}')
REG="$ACR.azurecr.io"

say "4/6 Building images ($TAG)"
cd "$ROOT/services"
build_cloud() { az acr build --registry "$ACR" --platform linux/amd64 --image "scamshield/$1:$TAG" -f "$1/Dockerfile" . --only-show-errors; }
build_local() {
  az acr login --name "$ACR" >/dev/null
  docker buildx build --platform linux/amd64 -f "$1/Dockerfile" -t "$REG/scamshield/$1:$TAG" --push .
}
for svc in api sandbox verdict; do
  echo "--- $svc"
  if [ "${LOCAL_BUILD:-0}" != "1" ] && build_cloud "$svc"; then continue; fi
  echo "ACR Tasks unavailable; building locally (slower on Apple Silicon)"
  LOCAL_BUILD=1
  build_local "$svc"
done

say "5/6 Everything else (storage, identities, apps, jobs, alerts, dashboard)"
cd "$TF"
terraform apply -input=false -auto-approve -var "image_tag=$TAG"
APP_URL=$(terraform output -raw app_url)
DEMO_URL=$(terraform output -raw demo_site_url)

say "Waiting for the API"
for _ in $(seq 1 60); do curl -fsS "$APP_URL/readyz" >/dev/null 2>&1 && break; sleep 5; done
curl -fsS "$APP_URL/readyz" >/dev/null || { echo "API not ready; see: az containerapp logs show -g scamshield-rg -n scamshield-api"; exit 1; }

say "6/6 Smoke test (a known scam demo page must come back dangerous; the first browser cold-starts)"
SMOKE_TRIES=100 "$ROOT/scripts/smoke-test.sh" "$APP_URL" "$DEMO_URL"
"$ROOT/scripts/package-extension.sh" "$APP_URL"

cat <<OUT

DEPLOYED (image tag $TAG)
  App:         $APP_URL
  Live wall:   $APP_URL/wall
  Trends:      $APP_URL/insights
  Demo pages:  $DEMO_URL/chat.html
  Dashboard:   $(terraform output -raw dashboard_url)
  App Insights:$(terraform output -raw app_insights_url)
  Extension:   $ROOT/dist/scamshield-extension.zip

Check $EMAIL for the Azure Monitor alert-group email.
Evidence: scripts/azure/isolation-test.sh, scripts/azure/loadtest.sh
When grading is over: scripts/azure/teardown.sh
OUT
