import boto3
import pytest
from moto import mock_aws

from scripts.create_table import TABLE_SPEC
from support_agent.data.seed import load_seed
from support_agent.models import Interaction, Resolution, Ticket
from support_agent.repositories.dynamodb import DynamoDBRepository


@pytest.fixture
def ddb_repo(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        resource = boto3.resource("dynamodb", region_name="ap-south-1")
        table = resource.create_table(TableName="test-support", **TABLE_SPEC)
        repo = DynamoDBRepository("test-support", "ap-south-1", table=table)
        customers, orders = load_seed()
        for c in customers:
            repo.save_customer(c)
        for o in orders:
            repo.save_order(o)
        yield repo


def test_customer_and_email_lookup(ddb_repo):
    assert ddb_repo.get_customer("C-1001").name == "Aarav Mehta"
    assert ddb_repo.find_customer_by_email("SARA@example.com").customer_id == "C-1002"


def test_orders_round_trip_with_decimals(ddb_repo):
    order = ddb_repo.get_order("ORD-1002")
    assert order.total == 89.5 and isinstance(order.total, float)
    assert [o.order_id for o in ddb_repo.list_orders("C-1001")] == ["ORD-1003", "ORD-1001", "ORD-1002"]


def test_tickets_conversation_and_metrics(ddb_repo):
    ddb_repo.save_ticket(
        Ticket(ticket_id="TCK-1", subject="s", summary="x", category="refund", customer_id="C-1001")
    )
    assert ddb_repo.get_ticket("TCK-1").category == "refund"

    ddb_repo.save_conversation("s1", [{"type": "human", "data": {"content": "hi"}}])
    assert ddb_repo.load_conversation("s1")[0]["data"]["content"] == "hi"

    ddb_repo.record_interaction(
        Interaction(session_id="s1", intent="refund", resolution=Resolution.AUTOMATED, latency_ms=1200)
    )
    assert ddb_repo.list_interactions()[0].latency_ms == 1200
