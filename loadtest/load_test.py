"""Open-loop load test: sends at a fixed rate and does not slow down when the API does.

  python load_test.py --url "$API_URL/standard/orders" --rps 50 --seconds 300
  python load_test.py --url "$API_URL/managed/orders"  --rps 50 --seconds 300

Burst: give rate:seconds stages; the rate jumps between them with no ramp.

  python load_test.py --url "$API_URL/managed/orders" --stages 50:300,800:120,50:120
  python load_test.py --url "$API_URL/managed/orders" --stages 50:300,800:120 --retries 4

Requests are SigV4-signed with your AWS credentials. Needs boto3.
No retries by default, so throttles stay visible (a REST API returns them as 500). Run it from the same Region.
Latency counts from the scheduled send time, so a slow generator cannot hide queueing.
If late_starts is above zero, this machine could not keep up: use more generators.
"""
import argparse
import collections
import concurrent.futures as cf
import http.client
import json
import multiprocessing as mp
import random
import threading
import time
import urllib.parse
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


_local = threading.local()
# A REST API reports a Lambda throttle as 500. Retrying is safe: the orderId is idempotent.
RETRYABLE = (429, 500, 502, 503)


def post(url, body, headers):
    """POST over a kept-alive connection, one per thread. Returns the status, or 0 on a network error."""
    target = urllib.parse.urlsplit(url)
    for fresh in (False, True):
        conn = getattr(_local, "conn", None)
        if fresh or conn is None or _local.netloc != target.netloc:
            kind = http.client.HTTPSConnection if target.scheme == "https" else http.client.HTTPConnection
            conn = _local.conn = kind(target.netloc, timeout=29)
            _local.netloc = target.netloc
        reused = conn.sock is not None
        try:
            conn.request("POST", target.path, body, headers)
            reply = conn.getresponse()
            reply.read()
            return reply.status
        except (OSError, http.client.HTTPException):
            conn.close()
            _local.conn = None
            if not reused:      # a stale kept-alive connection gets one more try
                break
    return 0


def send(url, credentials, region, due=None, retries=0):
    """One order. Retries reuse the orderId, which the handler makes safe."""
    due = time.perf_counter() if due is None else due
    late = time.perf_counter() - due > 0.1
    body = json.dumps({"orderId": str(uuid.uuid4()), "customerId": f"c-{uuid.uuid4().hex[:6]}",
                       "amountCents": 4200, "country": "US"})
    failed = 0
    for attempt in range(retries + 1):
        signed = AWSRequest(method="POST", url=url, data=body, headers={"content-type": "application/json"})
        SigV4Auth(credentials, "execute-api", region).add_auth(signed)
        status = post(url, body.encode(), dict(signed.headers))
        failed += status != 200
        if status not in RETRYABLE or attempt == retries:
            break
        time.sleep(random.uniform(0, min(5.0, 0.2 * 2 ** attempt)))   # full jitter
    return status, (time.perf_counter() - due) * 1000, failed, late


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
        "failed_attempts": sum(f for _, _, f, _ in results),
        "late_starts": sum(late for *_, late in results),
        "p50_ms": round(percentile(ok, 50), 1) if ok else None,
        "p99_ms": round(percentile(ok, 99), 1) if ok else None,
        "p999_ms": round(percentile(ok, 99.9), 1) if ok else None,
        "max_ms": round(ok[-1], 1) if ok else None,
    }


def generate(url, stages, region, retries=0, workers=400, start_at=None, offset=0.0, step=1):
    """Send this process's share (1/step of each rate). Returns the raw results per stage."""
    credentials = boto3.Session().get_credentials().get_frozen_credentials()
    with cf.ThreadPoolExecutor(workers) as pool:
        if start_at:
            time.sleep(max(0, start_at - time.time()))
        due = time.perf_counter() + offset
        submitted = []
        for rps, seconds in stages:
            futures = []
            for _ in range(int(rps * seconds / step)):
                time.sleep(max(0, due - time.perf_counter()))
                futures.append(pool.submit(send, url, credentials, region, due, retries))
                due += step / rps
            submitted.append(futures)
        return [[f.result() for f in futures] for futures in submitted]


def run(url, stages, region, retries=0, processes=1):
    if processes == 1:
        parts = [generate(url, stages, region, retries)]
    else:
        start_at = time.time() + 3      # let every process start first
        jobs = [(url, stages, region, retries, 400, start_at, i / stages[0][0], processes)
                for i in range(processes)]
        with mp.get_context("spawn").Pool(processes) as pool:
            parts = pool.starmap(generate, jobs)
    return [summarize(rps, [r for part in parts for r in part[n]]) for n, (rps, _) in enumerate(stages)]


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("--url", required=True)
    args.add_argument("--rps", type=float, default=50)
    args.add_argument("--seconds", type=int, default=300)
    args.add_argument("--stages", type=parse_stages, help="rate:seconds,... overrides --rps/--seconds")
    args.add_argument("--retries", type=int, default=0)
    args.add_argument("--processes", type=int, default=1, help="split the rate; use for high rates")
    args.add_argument("--region", default=boto3.Session().region_name or "us-east-1")
    a = args.parse_args()
    print(json.dumps(run(a.url, a.stages or [(a.rps, a.seconds)], a.region, a.retries, a.processes), indent=2))
