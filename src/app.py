"""Checkout risk check. The same file runs on Lambda (default) and Managed Instances."""
import datetime
import hashlib
import json
import logging
import os
import random
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

TABLE_NAME = os.environ["TABLE_NAME"]

# Module level = init code. On Managed Instances, Python runs one process per
# concurrent request, so every process creates (and keeps) its own client.
ddb = boto3.client(
    "dynamodb",
    config=Config(
        connect_timeout=1,
        read_timeout=1,
        retries={"mode": "standard", "max_attempts": 2},
    ),
)

# Managed Instances does NOT stop your code when an invocation times out.
# Never start a write that cannot finish inside the deadline.
MIN_WRITE_BUDGET_MS = 3000
MAX_WRITE_ATTEMPTS = 5


class BadRequest(Exception):
    pass


def parse_order(event):
    try:
        body = json.loads(event.get("body") or "")
        order = {
            "orderId": str(body["orderId"]),
            "customerId": str(body["customerId"]),
            "amountCents": int(body["amountCents"]),
            "country": str(body["country"]).upper(),
        }
    except (ValueError, KeyError, TypeError) as exc:
        raise BadRequest("body needs orderId, customerId, amountCents, country") from exc
    if not (0 < len(order["orderId"]) <= 64 and 0 < len(order["customerId"]) <= 64):
        raise BadRequest("orderId and customerId must be 1-64 characters")
    if order["amountCents"] <= 0 or len(order["country"]) != 2:
        raise BadRequest("amountCents must be positive and country a 2-letter code")
    return order


def score(order, profile, orders_this_hour):
    """Pure business rules. Returns (decision, reasons)."""
    reasons = []
    points = 0
    if profile is None:
        points += 30
        reasons.append("unknown-customer")
    else:
        if order["country"] != profile["homeCountry"]:
            points += 30
            reasons.append("country-mismatch")
        if order["amountCents"] > 5 * profile["avgOrderCents"]:
            points += 40
            reasons.append("unusual-amount")
    if orders_this_hour >= 5:
        points += 40
        reasons.append("high-velocity")
    if points >= 70:
        return "DECLINE", reasons
    if points >= 40:
        return "REVIEW", reasons
    return "APPROVE", reasons


def get_item(pk):
    return ddb.get_item(TableName=TABLE_NAME, Key={"pk": {"S": pk}}, ConsistentRead=True).get("Item")


def load_profile(customer_id):
    item = get_item(f"CUST#{customer_id}")
    if not item:
        return None
    return {
        "homeCountry": item["homeCountry"]["S"],
        "avgOrderCents": int(item["avgOrderCents"]["N"]),
    }


def stored_result(item, fingerprint):
    if item["fingerprint"]["S"] != fingerprint:
        return response(409, {"error": "orderId was already used with a different order"})
    return response(200, {**json.loads(item["result"]["S"]), "replayed": True})


def handler(event, context):
    try:
        order = parse_order(event)
    except BadRequest as exc:
        return response(400, {"error": str(exc)})

    order_key = f"ORDER#{order['orderId']}"
    fingerprint = hashlib.sha256(json.dumps(order, sort_keys=True).encode()).hexdigest()

    existing = get_item(order_key)
    if existing:
        return stored_result(existing, fingerprint)

    now = datetime.datetime.now(datetime.timezone.utc)
    velocity_key = f"VEL#{order['customerId']}#{now:%Y%m%d%H}"
    profile = load_profile(order["customerId"])
    velocity = get_item(velocity_key)
    orders_this_hour = int(velocity["orders"]["N"]) if velocity else 0

    decision, reasons = score(order, profile, orders_this_hour)
    result = {"orderId": order["orderId"], "decision": decision, "reasons": reasons}
    expires = str(int(now.timestamp()) + 86400)

    for attempt in range(MAX_WRITE_ATTEMPTS):
        if context.get_remaining_time_in_millis() < MIN_WRITE_BUDGET_MS:
            break
        try:
            # One transaction: store the decision once and count the order once.
            ddb.transact_write_items(TransactItems=[
                {"Put": {
                    "TableName": TABLE_NAME,
                    "Item": {
                        "pk": {"S": order_key},
                        "fingerprint": {"S": fingerprint},
                        "result": {"S": json.dumps(result)},
                        "ttl": {"N": expires},
                    },
                    "ConditionExpression": "attribute_not_exists(pk)",
                }},
                {"Update": {
                    "TableName": TABLE_NAME,
                    "Key": {"pk": {"S": velocity_key}},
                    "UpdateExpression": "ADD orders :one SET #ttl = :ttl",
                    "ExpressionAttributeNames": {"#ttl": "ttl"},
                    "ExpressionAttributeValues": {":one": {"N": "1"}, ":ttl": {"N": expires}},
                }},
            ])
            logger.info("decision %s order=%s request=%s",
                        decision, order["orderId"], context.aws_request_id)
            return response(200, {**result, "replayed": False})
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "TransactionCanceledException":
                raise
            # Either another request already wrote this order, or two writes collided.
            existing = get_item(order_key)
            if existing:
                return stored_result(existing, fingerprint)
            time.sleep(random.uniform(0, 0.025 * 2 ** attempt))

    return response(503, {"error": "busy, retry with the same orderId"})


def response(status, body):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body),
    }
