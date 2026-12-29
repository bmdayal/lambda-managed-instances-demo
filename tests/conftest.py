import os
import pathlib
import sys

import boto3
import pytest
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
