"""Open-loop load test: sends at a fixed rate and does not slow down when the API does.

  python load_test.py --url "$API_URL/standard/orders" --rps 50 --seconds 300
  python load_test.py --url "$API_URL/managed/orders"  --rps 50 --seconds 300

Burst: give rate:seconds stages; the rate jumps between them with no ramp.

  python load_test.py --url "$API_URL/managed/orders" --stages 50:300,800:120,50:120
  python load_test.py --url "$API_URL/managed/orders" --stages 50:300,800:120 --retries 4

Requests are SigV4-signed with your AWS credentials. Needs boto3.
No retries by default, so throttles stay visible. Run it from the same Region.
Latency counts from the scheduled send time, so a slow generator cannot hide queueing.
If late_starts is above zero, this machine could not keep up: use more generators.
"""
import argparse
import collections
import concurrent.futures as cf
import json
import random
import time
import urllib.error
import urllib.request
import uuid

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest


def percentile(sorted_values, p):
    """Nearest-rank percentile."""
    if not sorted_values:
        return float("nan")
    rank = -(-p * len(sorted_values) // 100)
    return sorted_values[max(int(rank), 1) - 1]


def send(url, credentials, region, due=None, retries=0):
    """One order. Retries reuse the orderId, which the handler makes safe."""
    due = time.perf_counter() if due is None else due
    late = time.perf_counter() - due > 0.1
    body = json.dumps({"orderId": str(uuid.uuid4()), "customerId": f"c-{uuid.uuid4().hex[:6]}",
                       "amountCents": 4200, "country": "US"})
    throttled = 0
    for attempt in range(retries + 1):
        signed = AWSRequest(method="POST", url=url, data=body, headers={"content-type": "application/json"})
        SigV4Auth(credentials, "execute-api", region).add_auth(signed)
        request = urllib.request.Request(url, data=body.encode(), headers=dict(signed.headers), method="POST")
        try:
            with urllib.request.urlopen(request, timeout=29) as reply:
                reply.read()
                status = reply.status
        except urllib.error.HTTPError as err:
            status = err.code
        except OSError:
            status = 0
        throttled += status == 429
        if status not in (429, 503) or attempt == retries:
            break
        time.sleep(random.uniform(0, min(5.0, 0.2 * 2 ** attempt)))   # full jitter
    return status, (time.perf_counter() - due) * 1000, throttled, late


def parse_stages(text):
    stages = [tuple(float(x) for x in part.split(":")) for part in text.split(",")]
    if any(len(s) != 2 or s[0] <= 0 or s[1] <= 0 for s in stages):
        raise ValueError("stages look like 50:300,800:120")
    return stages


def summarize(rps, results):
    ok = sorted(ms for status, ms, _, _ in results if status == 200)
    return {
        "target_rps": rps,
        "sent": len(results),
        "status": dict(collections.Counter(status for status, *_ in results)),
        "throttled_attempts": sum(t for _, _, t, _ in results),
        "late_starts": sum(late for *_, late in results),
        "p50_ms": round(percentile(ok, 50), 1) if ok else None,
        "p99_ms": round(percentile(ok, 99), 1) if ok else None,
        "p999_ms": round(percentile(ok, 99.9), 1) if ok else None,
        "max_ms": round(ok[-1], 1) if ok else None,
    }


def run(url, stages, region, retries=0, workers=1000):
    credentials = boto3.Session().get_credentials().get_frozen_credentials()
    with cf.ThreadPoolExecutor(workers) as pool:
        due = time.perf_counter()
        submitted = []
        for rps, seconds in stages:
            futures = []
            for _ in range(int(rps * seconds)):
                time.sleep(max(0, due - time.perf_counter()))
                futures.append(pool.submit(send, url, credentials, region, due, retries))
                due += 1 / rps
            submitted.append((rps, futures))
        return [summarize(rps, [f.result() for f in futures]) for rps, futures in submitted]


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--url", required=True)
    args.add_argument("--rps", type=float, default=50)
    args.add_argument("--seconds", type=int, default=300)
    args.add_argument("--stages", type=parse_stages, help="rate:seconds,... overrides --rps/--seconds")
    args.add_argument("--retries", type=int, default=0)
    args.add_argument("--region", default=boto3.Session().region_name or "us-east-1")
    a = args.parse_args()
    print(json.dumps(run(a.url, a.stages or [(a.rps, a.seconds)], a.region, a.retries), indent=2))
