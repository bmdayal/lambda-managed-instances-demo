# Test report, 2026-12-28 (macOS, Python 3.14.8; Lambda runtime in template is 3.13)
- pytest: 13 passed (handler tests repeated 5 more times, 7 passed each time). 2026-12-29, after adding burst sizing and staged load test: 17 passed. DynamoDB is emulated by moto 5.2.7.
- cfn-lint 1.64.0: only W3002 (local code path, resolved by `cloudformation package`).
- verify_prices.py --savings-plans: all 13 checks OK (output of the run without SP is in review/).
- NOT RUN: AWS deploy, real load test, real DynamoDB, Python 3.13 locally. No AWS credentials on this machine.

2026-12-29: added deploy/destroy/leftover scripts, auto-stop, log groups. 24 tests passed (6 of them run the scripts against a fake aws command); shellcheck and cfn-lint clean except W3002. STILL NOT DEPLOYED.

2026-12-29: switched to API Gateway REST API. 25 tests passed; cfn-lint clean except W3002; prices verified. Not deployed.

2026-12-29: CI caught a lost counter update in test_concurrent_distinct_orders_same_customer. Reproduced with no app code: moto does not isolate concurrent transactions (8 of 20 rounds). The test server now serializes TransactWriteItems, as DynamoDB does (0 of 20; 8 stressed test runs passed). Real DynamoDB behaviour still untested.
