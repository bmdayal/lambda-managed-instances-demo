"""Monthly cost of one workload on Lambda (default), Provisioned Concurrency and Managed Instances.

Prices are facts (prices.json). The workload and sizing numbers below are ASSUMPTIONS:
replace them with your own measurements.
"""
import dataclasses
import json
import math
import pathlib

P = json.loads((pathlib.Path(__file__).parent / "prices.json").read_text())
HOURS = 730
SECONDS = HOURS * 3600


@dataclasses.dataclass(frozen=True)
class Workload:
    requests: float               # per month
    duration_s: float = 0.120     # wall time per request, mostly waiting on DynamoDB
    cpu_s: float = 0.010          # CPU time per request
    peak_factor: float = 2.0      # busiest hours vs monthly average
    peak_hours_share: float = 1 / 3


@dataclasses.dataclass(frozen=True)
class Sizing:
    lambda_gb: float = 1.0
    vcpu_per_instance: int = 4    # m7g.xlarge
    envs_per_instance: int = 3    # 4 GB / 1 vCPU each, leaving room for the OS and agent
    concurrency: int = 16         # Python default per vCPU
    target_utilization: float = 0.5   # headroom so traffic can grow before scaling catches up
    min_instances: int = 3        # one per Availability Zone


def lambda_duration_cost(gb_seconds):
    total, left = 0.0, gb_seconds
    for size, rate in P["lambda_gbs_arm_tiers"]:
        used = left if size is None else min(left, size)
        total += used * rate
        left -= used
    return total


def lambda_default(w, s=Sizing(), savings_plan=False):
    gbs = w.requests * w.duration_s * s.lambda_gb
    duration = gbs * P["lambda_gbs_arm_csp_1yr_no_upfront"] if savings_plan else lambda_duration_cost(gbs)
    return w.requests * P["request"] + duration


def provisioned_concurrency(w, s=Sizing()):
    """Enough pre-warmed environments for the peak, all month, on-demand rates."""
    average_rps = w.requests / SECONDS
    environments = math.ceil(average_rps * w.peak_factor * w.duration_s / 0.8)
    reserved = environments * s.lambda_gb * SECONDS * P["pc_gbs_arm"]
    duration = w.requests * w.duration_s * s.lambda_gb * P["pc_duration_gbs_arm"]
    return reserved + duration + w.requests * P["request"]


def rps_per_instance(w, s=Sizing()):
    cpu_bound = s.vcpu_per_instance * s.target_utilization / w.cpu_s
    slot_bound = s.envs_per_instance * s.concurrency * s.target_utilization / w.duration_s
    return min(cpu_bound, slot_bound)


def instance_hours(w, s=Sizing()):
    """Two-level day: peak hours, and off-peak hours carrying the rest of the traffic."""
    average = w.requests / SECONDS
    share = w.peak_hours_share
    peak = average * w.peak_factor
    off_peak = max(average * (1 - share * w.peak_factor) / (1 - share), 0)
    per_instance = rps_per_instance(w, s)
    count = lambda rps: max(s.min_instances, math.ceil(rps / per_instance))
    return HOURS * (share * count(peak) + (1 - share) * count(off_peak))


def managed_instances(w, s=Sizing(), rate="m7g_xlarge_on_demand"):
    hours = instance_hours(w, s)
    logs_gb = w.requests * 1e-6      # ~1 KB of logs per request through the endpoint
    endpoint = 3 * HOURS * P["vpc_endpoint_az_hour"] + logs_gb * P["vpc_endpoint_gb"]
    return (w.requests * P["request"]
            + hours * P[rate]
            + hours * P["m7g_xlarge_management"]   # never discounted
            + endpoint)


def burst_plan(rps, w=Workload(0), s=Sizing()):
    """Capacity that must ALREADY be running to take a jump to `rps` without scaling."""
    per_env = min(s.target_utilization / w.cpu_s, s.concurrency * s.target_utilization / w.duration_s)
    envs = max(s.min_instances, math.ceil(rps / per_env))
    instances = max(s.min_instances, math.ceil(envs / s.envs_per_instance))
    writes = rps * 4   # one transaction, two items up to 1 KB, 2 write units each
    return {"environments": envs, "instances": instances,
            "vcpus": instances * s.vcpu_per_instance, "dynamodb_writes_per_s": round(writes)}


def scheduled_burst_extra(rps, hours, w=Workload(0), s=Sizing()):
    """Extra monthly cost of raising the floor only around known peaks (on-demand rates).

    `hours` includes the warm-up lead time. Request charges are not included.
    """
    plan = burst_plan(rps, w, s)
    extra_instances = plan["instances"] - s.min_instances
    managed = extra_instances * hours * (P["m7g_xlarge_on_demand"] + P["m7g_xlarge_management"])
    # Provisioned Concurrency: reservation only; its cheaper duration rate offsets some of this.
    environments = math.ceil(rps * w.duration_s / 0.8)
    provisioned = environments * s.lambda_gb * hours * 3600 * P["pc_gbs_arm"]
    return {"managed_instances": managed, "provisioned_concurrency": provisioned}


BURSTS = [300, 600, 1000, 2000]


def api_gateway_rest(requests):
    """Same on both compute types, so it is left out of the comparison tables."""
    total, left = 0.0, requests
    for size, rate in P["apigw_rest_tiers"]:
        used = left if size is None else min(left, size)
        total += used * rate
        left -= used
    return total


SCENARIOS = {
    "Lambda, on-demand": lambda w: lambda_default(w),
    "Lambda, 1-yr Compute SP": lambda w: lambda_default(w, savings_plan=True),
    "Lambda + Provisioned Concurrency": provisioned_concurrency,
    "Managed Instances, on-demand": lambda w: managed_instances(w),
    "Managed Instances, 1-yr Compute SP": lambda w: managed_instances(w, rate="m7g_xlarge_compute_sp_1yr_no_upfront"),
    "Managed Instances, 3-yr Compute SP": lambda w: managed_instances(w, rate="m7g_xlarge_compute_sp_3yr_all_upfront"),
}
VOLUMES = [10e6, 50e6, 100e6, 250e6, 500e6, 1e9, 3e9]


def break_even(managed, default=lambda_default, **workload):
    """Smallest monthly volume (to 1M) from which Managed Instances stays cheaper up to 5B."""
    last_loss = 0
    for millions in range(1, 5001):
        w = Workload(requests=millions * 1e6, **workload)
        if managed(w) >= default(w):
            last_loss = millions
    return None if last_loss == 5000 else last_loss + 1


def label(v):
    return f"{v / 1e9:g}B" if v >= 1e9 else f"{v / 1e6:g}M"


if __name__ == "__main__":
    print("Monthly USD, us-east-1, arm64. 120 ms wall, 10 ms CPU, peak = 2x average\n")
    print(f"{'requests per month':36}" + "".join(f"{label(v):>9}" for v in VOLUMES))
    for name, fn in SCENARIOS.items():
        print(f"{name:36}" + "".join(f"{fn(Workload(v)):9,.0f}" for v in VOLUMES))

    print("\nBreak-even against on-demand Lambda (million requests per month)")
    for name, fn in list(SCENARIOS.items())[3:]:
        print(f"  {name:36}{break_even(fn)}")

    print("\nBreak-even sensitivity, Managed on-demand vs Lambda on-demand")
    for cpu in (0.005, 0.010, 0.020, 0.040):
        for duration in (0.050, 0.120, 0.500):
            if cpu > duration:
                continue
            result = break_even(SCENARIOS["Managed Instances, on-demand"], cpu_s=cpu, duration_s=duration)
            print(f"  cpu {cpu * 1000:3.0f} ms, wall {duration * 1000:3.0f} ms: {result if result else 'never (up to 5B)'}")

    print("\nBreak-even by memory size of the standard function (10 ms CPU, 120 ms wall)")
    for gb in (0.5, 1.0, 2.0):
        sizing = Sizing(lambda_gb=gb)
        result = break_even(lambda w: managed_instances(w, sizing),
                            default=lambda w: lambda_default(w, sizing))
        print(f"  {gb * 1024:4.0f} MB: {result}")

    print("\nBurst with no scale-up: what must already be running")
    print(f"  {'req/s':>6}{'envs':>6}{'instances':>11}{'vCPUs':>7}{'DDB writes/s':>14}{'$/month if always on':>22}")
    for rps in BURSTS:
        plan = burst_plan(rps)
        monthly = plan["instances"] * HOURS * (P["m7g_xlarge_on_demand"] + P["m7g_xlarge_management"])
        print(f"  {rps:6}{plan['environments']:6}{plan['instances']:11}{plan['vcpus']:7}"
              f"{plan['dynamodb_writes_per_s']:14,}{monthly:22,.0f}")

    print("\nFour scheduled 2,000 req/s peaks a month, 3 h each plus 15 min lead (13 h), extra cost")
    for name, cost in scheduled_burst_extra(2000, 13).items():
        print(f"  {name:28}${cost:,.2f}")

    print("\nAPI Gateway REST API, monthly (same on both compute types)")
    for v in (10e6, 100e6, 1e9):
        print(f"  {label(v):>5}: ${api_gateway_rest(v):,.0f}")

    print("\nAWS pricing-page example (100M requests, 2,000 m7g.xlarge hours)")
    for title, hourly in (("as printed: $0.0457/h", 0.0457), ("3-yr Compute SP from price list", 0.0751)):
        total = 100 * 0.20 + 2000 * hourly + 2000 * P["m7g_xlarge_management"]
        print(f"  {title:36}${total:,.2f}")
