import os
import pathlib
import sys
import threading

import boto3
import pytest
from moto.dynamodb.models import DynamoDBBackend
from moto.server import ThreadedMotoServer

SRC = str(pathlib.Path(__file__).resolve().parents[1] / "src")
sys.path.insert(0, SRC)

PORT = 5055
ENDPOINT = f"http://127.0.0.1:{PORT}"
os.environ.update(
    TABLE_NAME="risk-test",
    AWS_ENDPOINT_URL=ENDPOINT,
    AWS_DEFAULT_REGION="us-east-1",
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
)

# moto does not isolate concurrent transactions (they can lose counter updates);
# DynamoDB runs them serializably. Make the emulator do the same.
_transaction_lock = threading.Lock()
_transact_write_items = DynamoDBBackend.transact_write_items


def _serialized_transact_write_items(self, *args, **kwargs):
    with _transaction_lock:
        return _transact_write_items(self, *args, **kwargs)


DynamoDBBackend.transact_write_items = _serialized_transact_write_items


@pytest.fixture(scope="session")
def server():
    srv = ThreadedMotoServer(port=PORT, verbose=False)
    srv.start()
    yield
    srv.stop()


@pytest.fixture
def table(server):
    client = boto3.client("dynamodb")
    client.create_table(
        TableName="risk-test",
        KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
        AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"}],
        BillingMode="PAY_PER_REQUEST",
    )
    client.put_item(TableName="risk-test", Item={
        "pk": {"S": "CUST#c-1"}, "homeCountry": {"S": "US"}, "avgOrderCents": {"N": "5000"}})
    yield client
    client.delete_table(TableName="risk-test")
