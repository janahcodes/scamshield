#!/usr/bin/env bash
# One-command deploy of ScamShield to the AWS account you are signed in to.
#
#   scripts/deploy.sh you@example.com            (default AWS credentials)
#   AWS_PROFILE=myprofile scripts/deploy.sh you@example.com
#
# Steps: check tools and credentials -> bootstrap (state bucket + CI role)
# -> create the image repositories -> build and push images -> apply the rest
# -> wait for services -> smoke test -> package the extension.
# Safe to run again: every step picks up where the last run stopped.
set -euo pipefail
EMAIL="${1:?usage: scripts/deploy.sh <alert-email>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AWS_REGION="${AWS_REGION:-us-east-2}"
export AWS_DEFAULT_REGION="$AWS_REGION"
GITHUB_REPO="${GITHUB_REPO:-janahcodes/scamshield}"

say() { printf '\n==> %s\n' "$*"; }

say "Checking tools"
for t in aws terraform docker python3 curl; do command -v "$t" >/dev/null || { echo "missing: $t"; exit 1; }; done
docker info >/dev/null 2>&1 || { echo "Docker is installed but not running. Start Docker Desktop and run again."; exit 1; }

say "Checking AWS credentials"
# Turn whatever the CLI is signed in with (aws login, SSO, keys) into plain
# environment credentials, so Terraform and Docker see the same account.
if CREDS=$(aws configure export-credentials --format env 2>/dev/null); then eval "$CREDS"; fi
ACCOUNT=$(aws sts get-caller-identity --query Account --output text) || {
  echo "Not signed in to AWS. Run 'aws login' (or 'aws configure') first."; exit 1; }
echo "Deploying to account $ACCOUNT in $AWS_REGION"

say "1/6 Bootstrap: Terraform state bucket and GitHub deploy role"
cd "$ROOT/infra/bootstrap"
terraform init -input=false >/dev/null
terraform apply -input=false -auto-approve -var "github_repo=$GITHUB_REPO" -var "region=$AWS_REGION"

say "2/6 Settings (infra/live/terraform.tfvars)"
cd "$ROOT/infra/live"
if [ ! -f terraform.tfvars ]; then
  cat > terraform.tfvars <<EOF
alert_email        = "$EMAIL"
region             = "$AWS_REGION"
sandbox_min_tasks  = 0   # browsers scale to zero when idle (first check after a quiet spell takes ~1 min)
monthly_budget_usd = 30
ai_provider        = "bedrock" # falls back to rules-only wording if Bedrock is not enabled
EOF
  echo "wrote terraform.tfvars"
else
  echo "keeping existing terraform.tfvars"
fi
terraform init -input=false -reconfigure -backend-config=backend.hcl >/dev/null

say "3/6 Image repositories"
terraform apply -input=false -auto-approve -target=aws_ecr_repository.svc

say "4/6 Build and push images (linux/amd64; first build takes several minutes)"
"$ROOT/scripts/build-push.sh" latest

say "5/6 Everything else (network, load balancer, ECS, queues, database, Lambda, alarms)"
terraform apply -input=false -auto-approve
APP_URL=$(terraform output -raw app_url)
DEMO_URL=$(terraform output -raw demo_site_url)

say "Waiting for the services to become healthy"
aws ecs wait services-stable --cluster scamshield --services api verdict
# The load balancer needs a moment to mark the new tasks healthy.
for _ in $(seq 1 40); do curl -fsS "$APP_URL/healthz" >/dev/null 2>&1 && break; sleep 5; done

say "6/6 Smoke test (a known scam demo page must come back dangerous)"
SMOKE_TRIES=100 "$ROOT/scripts/smoke-test.sh" "$APP_URL" "$DEMO_URL"

"$ROOT/scripts/package-extension.sh" "$APP_URL"

cat <<EOF

DEPLOYED to account $ACCOUNT
  App:        $APP_URL
  Live wall:  $APP_URL/wall
  Trends:     $APP_URL/insights
  Demo site:  $DEMO_URL/chat.html
  Dashboard:  $(terraform output -raw dashboard_url)
  Extension:  $ROOT/dist/scamshield-extension.zip
  CI role:    $(cd "$ROOT/infra/bootstrap" && terraform output -raw deploy_role_arn)
  State:      $(cd "$ROOT/infra/bootstrap" && terraform output -raw state_bucket)

Check $EMAIL for two "AWS Notification - Subscription Confirmation" emails and confirm them.
When grading is over, remove everything with: scripts/teardown.sh
EOF
