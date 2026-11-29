# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Fixtures for the harness_core tests.

harness_core lives at infra-cdk/lambdas/harness-core (it's packaged next to
the Lambdas that use it), so put that directory on sys.path.
"""

import sys
from pathlib import Path

import pytest

_CORE_DIR = (
    Path(__file__).resolve().parents[3] / "infra-cdk" / "lambdas" / "harness-core"
)
if str(_CORE_DIR) not in sys.path:
    sys.path.insert(0, str(_CORE_DIR))

TABLE_NAME = "test-harness"


@pytest.fixture
def aws_env(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")


@pytest.fixture
def ddb(aws_env):
    """A moto DynamoDB client with the harness table created.

    The table definition mirrors infra-cdk/lib/harness-construct.ts.
    """
    import boto3
    from moto import mock_aws

    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName=TABLE_NAME,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": name, "AttributeType": "S"}
                for name in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield client


@pytest.fixture
def repo(ddb):
    from harness_core import HarnessRepository

    return HarnessRepository(TABLE_NAME, client=ddb)


@pytest.fixture
def alice():
    from harness_core import Principal

    return Principal(type="human", id="alice-sub")


@pytest.fixture
def bob():
    from harness_core import Principal

    return Principal(type="human", id="bob-sub")
