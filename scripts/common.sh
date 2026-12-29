# shellcheck shell=bash disable=SC2034
# Shared settings. Override with: STACK=name REGION=region ./deploy.sh
STACK="${STACK:-risk-check}"
REGION="${REGION:-us-east-1}"
[[ "$STACK" =~ ^[a-z][a-z0-9-]{1,24}$ ]] || { echo "STACK must be lowercase letters, digits, hyphens (2-25)"; exit 1; }
export AWS_PAGER=""
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="$STACK-artifacts-$ACCOUNT-$REGION"

confirm() {   # skip with ASSUME_YES=1
  [ "${ASSUME_YES:-0}" = "1" ] && return 0
  read -r -p "$1 Type yes to continue: " answer
  [ "$answer" = "yes" ] || { echo "Cancelled."; exit 1; }
}
