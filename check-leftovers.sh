#!/usr/bin/env bash
# Lists anything from this experiment that still exists. Exit 0 means nothing was found.
# An AWS error stops the script: a failed check is never reported as clean.
set -euo pipefail
cd "$(dirname "$0")"
source scripts/common.sh

found=0
report() {   # report <label> <output>
  if [ -n "$2" ] && [ "$2" != "None" ]; then
    printf 'LEFT: %s\n%s\n' "$1" "$2"; found=1
  else
    echo "ok:   no $1"
  fi
}

# Managed instances are hidden from normal listings, hence --include-managed-resources.
instances=$(aws ec2 describe-instances --region "$REGION" --include-managed-resources \
  --filters Name=tag-key,Values=aws:lambda:capacity-provider \
            Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down \
  --query "Reservations[].Instances[].[InstanceId,State.Name,Tags[?Key=='aws:lambda:capacity-provider']|[0].Value]" \
  --output text)
mine="[:/]$STACK-cp([^a-z0-9-]|$)"
report "EC2 managed instances" "$(echo "$instances" | grep -E "$mine" || true)"
others=$(echo "$instances" | grep -vE "$mine" | grep -v '^$' || true)
if [ -n "$others" ]; then
  echo "WARNING: other Managed Instances in $REGION. Check that none are from this experiment:"
  echo "$others"
fi

report "capacity provider" "$(aws lambda list-capacity-providers --region "$REGION" \
  --query "CapacityProviders[?ends_with(CapacityProviderArn, ':$STACK-cp')].CapacityProviderArn" --output text)"
report "VPC (and its endpoints)" "$(aws ec2 describe-vpcs --region "$REGION" \
  --filters "Name=tag:aws:cloudformation:stack-name,Values=$STACK" --query 'Vpcs[].VpcId' --output text)"
report "load generator" "$(aws ec2 describe-instances --region "$REGION" \
  --filters "Name=tag:aws:cloudformation:stack-name,Values=$STACK-loadgen" \
            Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down \
  --query 'Reservations[].Instances[].InstanceId' --output text)"
report "load generator VPC" "$(aws ec2 describe-vpcs --region "$REGION" \
  --filters "Name=tag:aws:cloudformation:stack-name,Values=$STACK-loadgen" --query 'Vpcs[].VpcId' --output text)"
report "log groups" "$(aws logs describe-log-groups --region "$REGION" \
  --log-group-name-prefix "/aws/lambda/$STACK-" --query 'logGroups[].logGroupName' --output text)"
report "DynamoDB tables" "$(aws dynamodb list-tables --region "$REGION" \
  --query "TableNames[?starts_with(@, '$STACK-')]" --output text)"
report "S3 bucket" "$(aws s3api list-buckets --query "Buckets[?Name=='$BUCKET'].Name" --output text)"

if [ "$found" = 0 ]; then echo "Nothing left from stack $STACK."; else echo "Resources remain."; exit 1; fi
