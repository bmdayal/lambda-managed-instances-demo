#!/usr/bin/env bash
# ./loadtest.sh standard|managed [load_test.py options]
set -euo pipefail
cd "$(dirname "$0")"
source scripts/common.sh
route="${1:?usage: ./loadtest.sh standard|managed [options]}"; shift

[ -x .venv/bin/python ] || { python3 -m venv .venv && .venv/bin/pip install -q boto3==1.45.9; } >&2
url=$(aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" --output text)
# Use whatever credentials the CLI is using (SSO, login, profiles).
eval "$(aws configure export-credentials --format env)"
.venv/bin/python loadtest/load_test.py --url "$url/$route/orders" --region "$REGION" "$@"
