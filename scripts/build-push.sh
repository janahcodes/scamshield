#!/usr/bin/env bash
# Build the three images for linux/amd64 (Fargate) and push them to ECR.
#   scripts/build-push.sh <tag>        (CI passes the git SHA)
set -euo pipefail
TAG="${1:-latest}"
REGION=${AWS_REGION:-us-east-2}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"
cd "$(dirname "$0")/../services"
for svc in api sandbox verdict; do
  # In AWS the API reads screenshots with Textract, so it ships without Tesseract.
  docker buildx build --platform linux/amd64 --build-arg WITH_TESSERACT=0 \
    -f "$svc/Dockerfile" -t "$REGISTRY/scamshield/$svc:$TAG" --push .
done
