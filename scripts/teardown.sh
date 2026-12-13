#!/usr/bin/env bash
# Delete everything deploy.sh created, so the account stops being billed.
#   scripts/teardown.sh            (asks before deleting)
#   scripts/teardown.sh --yes
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AWS_REGION="${AWS_REGION:-us-east-2}"
export AWS_DEFAULT_REGION="$AWS_REGION"
if CREDS=$(aws configure export-credentials --format env 2>/dev/null); then eval "$CREDS"; fi
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)

if [ "${1:-}" != "--yes" ]; then
  read -r -p "Delete ALL ScamShield resources in account $ACCOUNT ($AWS_REGION)? Type yes: " ok
  [ "$ok" = "yes" ] || { echo "cancelled"; exit 1; }
fi

echo "==> Destroying the live system"
cd "$ROOT/infra/live"
terraform init -input=false -reconfigure -backend-config=backend.hcl >/dev/null
EMAIL=$(sed -n 's/^alert_email *= *"\(.*\)".*/\1/p' terraform.tfvars 2>/dev/null || true)
terraform destroy -input=false -auto-approve -var "alert_email=${EMAIL:-none@example.com}"

echo "==> Emptying the versioned state bucket"
cd "$ROOT/infra/bootstrap"
BUCKET=$(terraform output -raw state_bucket)
python3 - "$BUCKET" <<'PY'
import json, subprocess, sys
b = sys.argv[1]
while True:
    out = json.loads(subprocess.check_output(["aws", "s3api", "list-object-versions", "--bucket", b,
                                              "--max-items", "500", "--output", "json"]) or b"{}")
    objs = [{"Key": o["Key"], "VersionId": o["VersionId"]}
            for o in (out.get("Versions") or []) + (out.get("DeleteMarkers") or [])]
    if not objs:
        break
    subprocess.check_call(["aws", "s3api", "delete-objects", "--bucket", b,
                           "--delete", json.dumps({"Objects": objs, "Quiet": True})])
PY

echo "==> Destroying the bootstrap (state bucket, GitHub role)"
terraform destroy -input=false -auto-approve -var "github_repo=${GITHUB_REPO:-janahcodes/scamshield}"
echo "All ScamShield resources deleted from $ACCOUNT."
