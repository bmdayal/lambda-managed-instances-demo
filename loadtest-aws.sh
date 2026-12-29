#!/usr/bin/env bash
# Run the load test from an EC2 instance in the same Region, so home-network latency is not measured.
#   ./loadtest-aws.sh up
#   ./loadtest-aws.sh standard|managed [load_test.py options]
#   ./loadtest-aws.sh down            (destroy.sh does this too)
set -euo pipefail
cd "$(dirname "$0")"
source scripts/common.sh
GEN="$STACK-loadgen"
action="${1:?usage: ./loadtest-aws.sh up|down|standard|managed [options]}"; shift

output() {   # output <stack> <key>
  aws cloudformation describe-stacks --region "$REGION" --stack-name "$1" \
    --query "Stacks[0].Outputs[?OutputKey=='$2'].OutputValue" --output text
}

case "$action" in
  up)
    api=$(output "$STACK" ApiUrl); api_id=${api#https://}; api_id=${api_id%%.*}
    confirm "Start a c7g.xlarge load generator (about \$0.15 per hour, ends after ${TTL_MINUTES:-90} minutes)?"
    aws cloudformation deploy --region "$REGION" --stack-name "$GEN" --template-file infra/loadgen.yaml \
      --capabilities CAPABILITY_IAM --parameter-overrides \
      "ApiArnPrefix=arn:aws:execute-api:$REGION:$ACCOUNT:$api_id" "TtlMinutes=${TTL_MINUTES:-90}"
    ;;
  down)
    aws cloudformation delete-stack --region "$REGION" --stack-name "$GEN"
    aws cloudformation wait stack-delete-complete --region "$REGION" --stack-name "$GEN"
    echo "Load generator deleted."
    ;;
  standard|managed)
    id=$(output "$GEN" InstanceId)
    url="$(output "$STACK" ApiUrl)/$action/orders"
    code=$(gzip -9 < loadtest/load_test.py | base64 | tr -d '\n')
    args=""; for a in "$@"; do args+=" $(printf '%q' "$a")"; done
    run="for i in \$(seq 60); do [ -f /opt/load/ready ] && break; sleep 5; done; ulimit -n 65535; echo $code | base64 -d | gunzip > /opt/load/load_test.py && /opt/load/bin/python /opt/load/load_test.py --url $url --region $REGION$args"
    for _ in $(seq 60); do
      online=$(aws ssm describe-instance-information --region "$REGION" \
        --filters "Key=InstanceIds,Values=$id" --query 'InstanceInformationList[0].PingStatus' --output text)
      [ "$online" = Online ] && break; sleep 5
    done
    command_id=$(aws ssm send-command --region "$REGION" --instance-ids "$id" --document-name AWS-RunShellScript \
      --parameters "$(python3 -c 'import json,sys; print(json.dumps({"commands":[sys.argv[1]],"executionTimeout":["3600"]}))' "$run")" \
      --query Command.CommandId --output text)
    status=Pending
    while [[ "$status" =~ ^(Pending|InProgress|Delayed)$ ]]; do
      sleep 10
      status=$(aws ssm get-command-invocation --region "$REGION" --command-id "$command_id" --instance-id "$id" \
        --query Status --output text 2>/dev/null || echo Pending)
    done
    aws ssm get-command-invocation --region "$REGION" --command-id "$command_id" --instance-id "$id" \
      --query StandardOutputContent --output text
    if [ "$status" != Success ]; then
      aws ssm get-command-invocation --region "$REGION" --command-id "$command_id" --instance-id "$id" \
        --query StandardErrorContent --output text >&2
      echo "Load test $status" >&2; exit 1
    fi
    ;;
  *) echo "unknown action: $action" >&2; exit 1 ;;
esac
