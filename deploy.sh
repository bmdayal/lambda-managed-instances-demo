#!/usr/bin/env bash
# Deploy the experiment, then smoke-test both routes. Extra arguments are CloudFormation
# parameters, for example:  ./deploy.sh MaxEnvironments=60 MaxVCpus=64 ApiRateLimit=2500
set -euo pipefail
cd "$(dirname "$0")"
source scripts/common.sh

TTL_HOURS="${TTL_HOURS:-4}"
MIN_ENVS=3 MAX_ENVS=30
for arg in "$@"; do
  case "$arg" in
    MinEnvironments=*) MIN_ENVS="${arg#*=}" ;;
    MaxEnvironments=*) MAX_ENVS="${arg#*=}" ;;
  esac
done

AUTO_STOP_AT=""
if [ "$TTL_HOURS" != "0" ]; then
  AUTO_STOP_AT=$(python3 -c "import datetime as d,sys; print((d.datetime.now(d.timezone.utc)+d.timedelta(hours=float(sys.argv[1]))).strftime('%Y-%m-%dT%H:%M:%S'))" "$TTL_HOURS")
fi

echo "Account $ACCOUNT, region $REGION, stack $STACK"
echo "COST: about \$0.59 per hour with default settings (3 x m7g.xlarge + log endpoint)."
echo "Auto-stop of the instances: ${AUTO_STOP_AT:-DISABLED} ${AUTO_STOP_AT:+UTC}"
confirm "Deploy?"

aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null || aws s3 mb "s3://$BUCKET" --region "$REGION"
aws cloudformation package --region "$REGION" --template-file infra/template.yaml \
  --s3-bucket "$BUCKET" --output-template-file packaged.yaml >/dev/null
aws cloudformation deploy --region "$REGION" --template-file packaged.yaml --stack-name "$STACK" \
  --capabilities CAPABILITY_IAM --no-fail-on-empty-changeset --tags "Project=$STACK" \
  --parameter-overrides "AutoStopAt=$AUTO_STOP_AT" "$@"

# $LATEST.PUBLISHED below is a literal qualifier.
# shellcheck disable=SC2016
# A previous auto-stop leaves the function deactivated, and CloudFormation will not undo that.
aws lambda put-function-scaling-config --region "$REGION" --function-name "$STACK-managed" \
  --qualifier '$LATEST.PUBLISHED' \
  --function-scaling-config "MinExecutionEnvironments=$MIN_ENVS,MaxExecutionEnvironments=$MAX_ENVS" >/dev/null

echo "Smoke test (a few minutes may pass before the managed route is ready)..."
for route in standard managed; do
  ok=0
  for _ in $(seq 1 20); do
    if ./loadtest.sh "$route" --stages 1:3 | python3 -c \
      "import json,sys; sys.exit(0 if set(json.load(sys.stdin)[0]['status'])=={'200'} else 1)"; then ok=1; break; fi
    sleep 15
  done
  [ "$ok" = 1 ] || { echo "Route /$route/orders is not returning 200. Run ./destroy.sh if you stop here."; exit 1; }
  echo "  /$route/orders OK"
done
echo "Ready. When finished: ./destroy.sh"
