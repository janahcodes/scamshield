#!/usr/bin/env bash
# Runs the isolation self-test (services/sandbox/sandbox/selftest.py) as a
# one-off task with the sandbox's own role, subnet and security group, and
# saves the result to evidence/. Run from the repository root after deploying.
set -euo pipefail
cd "$(dirname "$0")/../infra/live"
CLUSTER=$(terraform output -raw cluster)
SUBNETS=$(terraform output -json sandbox_subnets | python3 -c 'import json,sys; print(",".join(json.load(sys.stdin)))')
SG=$(terraform output -raw sandbox_security_group)
REGION=${AWS_REGION:-us-east-2}

# A running API task's private address: the sandbox must NOT be able to reach it.
API_TASK=$(aws ecs list-tasks --cluster "$CLUSTER" --service-name api --query 'taskArns[0]' --output text --region "$REGION")
API_IP=$(aws ecs describe-tasks --cluster "$CLUSTER" --tasks "$API_TASK" --region "$REGION" \
  --query 'tasks[0].attachments[0].details[?name==`privateIPv4Address`].value' --output text)

OVERRIDES=$(cat <<JSON
{"containerOverrides":[{"name":"sandbox","command":["python3","-m","sandbox.selftest"],
  "environment":[{"name":"SELFTEST_INTERNAL_TARGETS","value":"$API_IP:8000,10.50.1.1:80"}]}]}
JSON
)
TASK=$(aws ecs run-task --cluster "$CLUSTER" --task-definition scamshield-sandbox --launch-type FARGATE \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNETS],securityGroups=[$SG],assignPublicIp=ENABLED}" \
  --overrides "$OVERRIDES" --region "$REGION" --query 'tasks[0].taskArn' --output text)
echo "started $TASK; waiting for it to finish..."
aws ecs wait tasks-stopped --cluster "$CLUSTER" --tasks "$TASK" --region "$REGION"

TASK_ID=${TASK##*/}
mkdir -p ../../evidence
aws logs get-log-events --log-group-name /scamshield/sandbox --log-stream-name "sandbox/sandbox/$TASK_ID" \
  --region "$REGION" --query 'events[].message' --output text | tee ../../evidence/isolation-selftest.txt
