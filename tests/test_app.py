import json
import multiprocessing as mp

import app


class Context:
    aws_request_id = "test-request"

    def __init__(self, remaining_ms=10_000):
        self.remaining_ms = remaining_ms

    def get_remaining_time_in_millis(self):
        return self.remaining_ms


def event(order_id="o-1", customer="c-1", amount=4000, country="us"):
    return {"body": json.dumps({"orderId": order_id, "customerId": customer,
                                "amountCents": amount, "country": country})}


def call(evt, ctx=None):
    out = app.handler(evt, ctx or Context())
    return out["statusCode"], json.loads(out["body"])


def velocity(client, customer="c-1"):
    items = client.scan(TableName="risk-test")["Items"]
    return sum(int(i["orders"]["N"]) for i in items if i["pk"]["S"].startswith(f"VEL#{customer}#"))


def test_score_rules():
    profile = {"homeCountry": "US", "avgOrderCents": 5000}
    order = {"country": "US", "amountCents": 4000}
    assert app.score(order, profile, 0) == ("APPROVE", [])
    assert app.score({"country": "BR", "amountCents": 90000}, profile, 0)[0] == "DECLINE"
    assert app.score(order, profile, 5) == ("REVIEW", ["high-velocity"])
    assert app.score(order, None, 0) == ("APPROVE", ["unknown-customer"])


def test_bad_requests():
    for bad in ({"body": None}, {"body": "[]"}, event(amount=-1), event(country="USA")):
        assert call(bad)[0] == 400


def test_retry_returns_same_decision_and_counts_once(table):
    first = call(event())
    second = call(event())
    assert first == (200, {"orderId": "o-1", "decision": "APPROVE", "reasons": [], "replayed": False})
    assert second[1]["replayed"] is True
    assert velocity(table) == 1


def test_same_order_id_different_body_is_rejected(table):
    call(event())
    assert call(event(amount=999999))[0] == 409


def test_no_write_when_deadline_is_close(table):
    status, _ = call(event(), Context(remaining_ms=500))
    assert status == 503
    assert velocity(table) == 0


def _worker(order_id):
    # A separate process with its own client, like the Python runtime on Managed Instances.
    return call(event(order_id=order_id))


def test_concurrent_duplicates_across_processes(table):
    with mp.get_context("spawn").Pool(16) as pool:
        results = pool.map(_worker, ["o-dup"] * 64, chunksize=1)
    assert {status for status, _ in results} == {200}
    assert sum(1 for _, body in results if not body["replayed"]) == 1
    assert velocity(table) == 1


def test_concurrent_distinct_orders_same_customer(table):
    with mp.get_context("spawn").Pool(16) as pool:
        results = pool.map(_worker, [f"o-{i}" for i in range(64)], chunksize=1)
    written = sum(1 for status, _ in results if status == 200)
    assert all(status in (200, 503) for status, _ in results)
    assert written > 0 and velocity(table) == written
