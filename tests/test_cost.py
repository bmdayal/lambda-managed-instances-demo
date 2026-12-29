import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "cost"))
import cost_model as c  # noqa: E402


def test_reproduces_aws_pricing_page_examples():
    # Managed Instances example: $20 + $91.40 + $48.96
    assert round(20 + 2000 * 0.0457 + 2000 * c.P["m7g_xlarge_management"], 2) == 160.36
    assert round(c.P["m7g_xlarge_on_demand"] * 0.15, 5) == c.P["m7g_xlarge_management"]
    # Provisioned Concurrency rate used in AWS's x86 examples has an arm64 equivalent 20% lower
    assert round(c.P["pc_gbs_arm"] / 0.0000041667, 2) == 0.80


def test_lambda_cost_by_hand():
    w = c.Workload(requests=100e6)
    # 100M * 0.12 s * 1 GB = 12M GB-s
    assert round(c.lambda_default(w), 2) == round(12e6 * 0.0000133334 + 20, 2)


def test_tiering():
    assert round(c.lambda_duration_cost(8e9), 2) == round(7.5e9 * 0.0000133334 + 0.5e9 * 0.0000120001, 2)


def test_managed_floor_and_growth():
    quiet = c.Workload(requests=1e6)
    assert c.instance_hours(quiet) == 3 * c.HOURS
    assert c.rps_per_instance(quiet) == 200
    assert c.instance_hours(c.Workload(requests=3e9)) > 3 * c.HOURS
    assert c.managed_instances(quiet) > c.lambda_default(quiet)


def test_burst_plan_by_hand():
    # 1 vCPU env at 50% target and 10 ms CPU = 50 req/s; 3 envs per m7g.xlarge
    assert c.burst_plan(2000) == {"environments": 40, "instances": 14, "vcpus": 56,
                                  "dynamodb_writes_per_s": 8000}
    assert c.burst_plan(10)["instances"] == 3


def test_scheduled_burst_is_far_cheaper_than_always_on():
    extra = c.scheduled_burst_extra(2000, 13)
    assert round(extra["managed_instances"], 2) == round(11 * 13 * (0.1632 + 0.02448), 2)
    assert round(extra["provisioned_concurrency"], 2) == round(300 * 13 * 3600 * 0.0000033334, 2)


def test_rest_api_tiers_by_hand():
    assert round(c.api_gateway_rest(100e6), 2) == 350.00
    assert round(c.api_gateway_rest(1e9), 2) == round(333 * 3.5 + 667 * 2.8, 2)
