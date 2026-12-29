#!/usr/bin/env bash
# Delete everything deploy.sh created, then verify nothing is left.
set -euo pipefail
cd "$(dirname "$0")"
source scripts/common.sh

echo "This deletes stack $STACK (including its table and logs) and bucket $BUCKET in $ACCOUNT / $REGION."
confirm "Destroy?"

# shellcheck disable=SC2016  # $LATEST.PUBLISHED is a literal qualifier
if aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" >/dev/null 2>&1; then
  # Stop the instances first. Harmless if it fails on a half-created stack.
  aws lambda put-function-scaling-config --region "$REGION" --function-name "$STACK-managed" \
    --qualifier '$LATEST.PUBLISHED' \
    --function-scaling-config MinExecutionEnvironments=0,MaxExecutionEnvironments=0 >/dev/null 2>&1 || true
  aws cloudformation delete-stack --region "$REGION" --stack-name "$STACK"
  echo "Deleting the stack. This can take a while..."
  if ! aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$STACK"; then
    echo "STACK DELETE FAILED. You may still be paying. Failed resources:"
    aws cloudformation describe-stack-events --region "$REGION" --stack-name "$STACK" \
      --query "StackEvents[?ResourceStatus=='DELETE_FAILED'].[LogicalResourceId,ResourceStatusReason]" --output text
    echo "Fix the cause and run ./destroy.sh again."
    exit 1
  fi
fi
if aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK-loadgen" >/dev/null 2>&1; then
  ./loadtest-aws.sh down
fi
if aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  aws s3 rb "s3://$BUCKET" --force --region "$REGION"
fi
rm -f packaged.yaml
./check-leftovers.sh
