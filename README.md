# Lambda (default) vs Lambda Managed Instances: a checkout risk check

The same Python handler behind one API Gateway REST API, on standard Lambda and on Lambda Managed
Instances. Deploy it, load test it, destroy it. The scenario and data are synthetic.

![Architecture](docs/architecture.png)

**Status:** deployed, smoke-tested, auto-stopped and destroyed once in us-east-1 (29 December 2026). Load tested once (see `test-report.md`).

## When does Managed Instances cost less?

![Cost at 1 billion requests a month, for 120 ms and 30 ms requests](docs/cost-comparison.png)

It depends on volume and time per request. Modelled from us-east-1 list prices at 1 billion
requests a month, on-demand, 10 ms CPU: at 120 ms per request Managed Instances costs $689
against $1,800 (break-even about 273M requests); at 30 ms, what this demo's function measured,
standard Lambda costs $600 against $689 (break-even about 1.6B). Put your own numbers into
`cost/cost_model.py`. Measured load test results are in [test-report.md](test-report.md).

## Cost of running the demo
About **$0.59 an hour** with defaults (three m7g.xlarge instances, their management fee, and a
CloudWatch Logs endpoint), plus per-request charges for load tests. us-east-1 list prices,
December 2026. Set an AWS Budgets alert as well.

## Run the experiment
Needs an AWS account with permission to create IAM, VPC, EC2, Lambda, DynamoDB, API Gateway,
EventBridge Scheduler and CloudFormation resources; AWS CLI v2 (a recent version); Python 3.13+.

    ./deploy.sh                                   # asks first; smoke-tests both routes
    ./loadtest.sh standard --rps 50 --seconds 300
    ./loadtest.sh managed  --rps 50 --seconds 300
    ./loadtest.sh managed  --stages 50:300,800:120,50:120 --retries 4
    ./destroy.sh                                  # asks first; then verifies

`loadtest.sh` sends from your machine, so latency includes your network. To send from inside the
Region instead, use a temporary c7g.xlarge (about $0.15 an hour, no inbound access, terminates
itself after `TTL_MINUTES`, default 90, and is removed by `./destroy.sh`):

    ./loadtest-aws.sh up
    ./loadtest-aws.sh standard --rps 50 --seconds 300
    ./loadtest-aws.sh managed  --stages 50:300,800:120,50:120 --processes 4

Settings: `STACK` (default `risk-check`), `REGION` (default `us-east-1`, needs three
Availability Zones and Managed Instances), `TTL_HOURS` (default 4; `0` disables auto-stop).

## Not paying after you finish
- `./destroy.sh` deletes the stack, table, log groups and the code bucket.
- It ends with `./check-leftovers.sh`, which also looks for managed EC2 instances (hidden from
  the console by default). Run it again any time.
- **Auto-stop** deactivates the managed function after `TTL_HOURS`, which removes its instances.
  It is a safety net, not teardown: the logs endpoint (about $0.03 an hour, $22 a month), the
  table and the logs remain until you destroy.
- A service-linked role for Lambda stays in the account. It costs nothing.
- Confirm in Cost Explorer a day later.

## Local checks (no AWS account)

    python3 -m venv .venv && . .venv/bin/activate
    pip install -r requirements-dev.txt
    pytest tests
    cfn-lint infra/template.yaml        # expect only W3002
    python cost/cost_model.py
    python cost/verify_prices.py        # internet; --savings-plans downloads ~440 MB

## Limitations
- Tests use moto and a fake `aws` command, not AWS.
- Sizing figures in `cost/cost_model.py` are assumptions.
- A demo: no alarms, dead-letter queue or custom domain.
