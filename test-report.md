# Test report, 2026-12-28 (macOS, Python 3.14.8; Lambda runtime in template is 3.13)
- pytest: 13 passed (handler tests repeated 5 more times, 7 passed each time). 2026-12-29, after adding burst sizing and staged load test: 17 passed. DynamoDB is emulated by moto 5.2.7.
- cfn-lint 1.64.0: only W3002 (local code path, resolved by `cloudformation package`).
- verify_prices.py --savings-plans: all 13 checks OK (output of the run without SP is in review/).
- NOT RUN: AWS deploy, real load test, real DynamoDB, Python 3.13 locally. No AWS credentials on this machine.

2026-12-29: added deploy/destroy/leftover scripts, auto-stop, log groups. 24 tests passed (6 of them run the scripts against a fake aws command); shellcheck and cfn-lint clean except W3002. STILL NOT DEPLOYED.

2026-12-29: switched to API Gateway REST API. 25 tests passed; cfn-lint clean except W3002; prices verified. Not deployed.

2026-12-29: CI caught a lost counter update in test_concurrent_distinct_orders_same_customer. Reproduced with no app code: moto does not isolate concurrent transactions (8 of 20 rounds). The test server now serializes TransactWriteItems, as DynamoDB does (0 of 20; 8 stressed test runs passed). Real DynamoDB behaviour still untested.

## First AWS deployment, 2026-12-29, us-east-1
- deploy.sh: exit 0 in about 6 minutes; both routes 200.
- Both routes: retry replayed, changed body 409, bad input 400, unsigned 403. No errors in logs.
- 3 x m7g.xlarge in 3 AZs; only $LATEST.PUBLISHED on the capacity provider; scaling 3/30 applied.
- Auto-stop (timer moved to 14:45 UTC): 0/0 by 14:47, no instances by 14:48.
- destroy.sh: exit 0; leftover check and extra checks (volumes, ENIs, roles, APIs, schedules) clean.
- Observed, NOT a benchmark: one standard cold start init 477 ms; managed init 746-2290 ms at deploy, before traffic;
  managed memory utilization 13% of 4 GB with no concurrency.
- NOT RUN: load tests, bursts, scale-to-zero, scheduled scaling command.

## Load tests, 2026-12-29, us-east-1 (second deployment)
Generator: c7g.xlarge in the same Region (infra/loadgen.yaml), 4 processes for bursts, late_starts 0 in every stage.
One run of each. Latency in ms, end to end through the REST API, successful requests only.

| run | stage rps | sent | failed | p50 | p99 | p99.9 | max |
|---|---|---|---|---|---|---|---|
| standard steady | 50 | 15000 | 0 | 49.4 | 126.4 | 220.6 | 347.4 |
| managed steady | 50 | 15000 | 0 | 46.5 | 124.7 | 250.4 | 548.7 |
| standard burst | 50/800/50 | 15000/96000/6000 | 0/0/0 | 47.9/48.4/47.8 | 122.6/135.6/113.1 | 236.4/669.2/204.6 | 738.8/1151.9/242.1 |
| managed burst, min 3 | 50/800/50 | 15000/96000/6000 | 3 (502)/8564 (500)/0 | 48.6/50.7/48.0 | 136.5/182.8/110.5 | 724.2/273.3/249.7 | 1998.6/1343.7/299.4 |
| managed burst, --retries 4, ~10 min later | 50/800/50 | 15000/96000/6000 | 0/0/0 | 49.2/47.8/47.4 | 113.8/115.6/114.8 | 224.6/215.2/198.6 | 529.5/758.6/269.2 |
| managed burst, min 15 | 50/800/50 | 15000/96000/6000 | 0/0/0 | 47.3/47.0/46.2 | 120.2/109.1/97.9 | 206.4/207.3/179.4 | 549.4/736.0/210.4 |

- Lambda Throttles in the min-3 burst: 4110 + 4454 = 8564, equal to the 500s. CPUThrottles 3994, ConcurrencyThrottles 2676, memory and disk 0.
- The 3 x 502: function errors in the same window; a logged cause was DynamoDB InternalServerError on GetItem.
- Environments/instances in the min-3 burst: 3/3 -> 8/5..8 -> 15/8 -> 24/8 (MaxVCpus 32). 3 environments per m7g.xlarge.
- The --retries run was NOT a test of retries: about 20 environments were still running, and nothing failed.
- Min-15 run: held at min=max=15 first, then 15/30; 15 environments on 5 instances throughout; average CPU peak about 43%.
- Average function duration about 28-30 ms on both routes (cost model assumes 120 ms).
- Standard ConcurrentExecutions peaked at 323 during its burst.
- The tester now retries 429, 500, 502, 503 and reports failed_attempts (26 tests pass).
- destroy.sh: exit 0; leftover check clean; no instances, volumes, NAT gateways, roles, APIs or schedules left.
- NOT MEASURED: cold start counts (log groups were deleted), scale-to-zero, scheduled scaling command.
