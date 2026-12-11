#!/bin/sh
# Creates the same queues, table and bucket as infra/live, inside the local
# AWS emulator (moto). Used only by docker-compose.yml. Safe to re-run.
set -eu
aws() { command aws --endpoint-url "$AWS_ENDPOINT_URL" "$@"; }

aws dynamodb describe-table --table-name scamshield-checks >/dev/null 2>&1 || \
aws dynamodb create-table --table-name scamshield-checks \
  --attribute-definitions AttributeName=id,AttributeType=S AttributeName=kind,AttributeType=S AttributeName=created_at,AttributeType=N \
  --key-schema AttributeName=id,KeyType=HASH \
  --global-secondary-indexes 'IndexName=recent,KeySchema=[{AttributeName=kind,KeyType=HASH},{AttributeName=created_at,KeyType=RANGE}],Projection={ProjectionType=ALL}' \
  --billing-mode PAY_PER_REQUEST >/dev/null

aws s3api head-bucket --bucket scamshield-screenshots 2>/dev/null || \
  aws s3api create-bucket --bucket scamshield-screenshots --create-bucket-configuration LocationConstraint="$AWS_REGION" >/dev/null

for q in detonate verdict; do
  dlq_url=$(aws sqs create-queue --queue-name "scamshield-$q-dlq" --query QueueUrl --output text)
  dlq_arn=$(aws sqs get-queue-attributes --queue-url "$dlq_url" --attribute-names QueueArn --query Attributes.QueueArn --output text)
  aws sqs create-queue --queue-name "scamshield-$q" --attributes \
    "{\"VisibilityTimeout\":\"90\",\"RedrivePolicy\":\"{\\\"deadLetterTargetArn\\\":\\\"$dlq_arn\\\",\\\"maxReceiveCount\\\":\\\"3\\\"}\"}" >/dev/null
done
echo "local AWS resources ready"
