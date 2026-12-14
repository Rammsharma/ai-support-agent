import mongomock
import pytest

from support_agent.models import Interaction, Order, OrderStatus, Resolution, Ticket
from support_agent.repositories.mongodb import MongoRepository


@pytest.fixture
def mongo_repo() -> MongoRepository:
    return MongoRepository(database=mongomock.MongoClient().support_agent)


def test_auto_seeds_empty_database(mongo_repo):
    assert [c.customer_id for c in mongo_repo.list_customers()] == ["C-1001", "C-1002", "C-1003"]
    assert mongo_repo.find_customer_by_email(" Sara@Example.com ").customer_id == "C-1002"


def test_orders_round_trip_newest_first(mongo_repo):
    assert [o.order_id for o in mongo_repo.list_orders("C-1001")] == ["ORD-1003", "ORD-1001", "ORD-1002"]
    order = mongo_repo.get_order("ORD-1002")
    order.status, order.refunded_amount = OrderStatus.REFUNDED, order.total
    mongo_repo.save_order(order)
    assert mongo_repo.get_order("ORD-1002").status == OrderStatus.REFUNDED


def test_seed_resets_demo_state(mongo_repo):
    mongo_repo.save_order(
        Order.model_validate({**mongo_repo.get_order("ORD-1003").model_dump(), "status": "cancelled"})
    )
    from support_agent.data.seed import load_seed

    mongo_repo.seed(*load_seed())
    assert mongo_repo.get_order("ORD-1003").status == OrderStatus.PROCESSING


def test_tickets_conversations_metrics(mongo_repo):
    mongo_repo.save_ticket(Ticket(ticket_id="TCK-1", subject="s", summary="x", category="refund"))
    assert mongo_repo.get_ticket("TCK-1").category == "refund"
    mongo_repo.save_conversation("s1", [{"type": "human", "data": {"content": "hi"}}])
    assert mongo_repo.load_conversation("s1")[0]["data"]["content"] == "hi"
    for ms in (900, 1200):
        mongo_repo.record_interaction(
            Interaction(session_id="s1", intent="refund", resolution=Resolution.AUTOMATED, latency_ms=ms)
        )
    assert [i.latency_ms for i in mongo_repo.list_interactions()] == [1200, 900]


def test_rate_limit_counts_per_key(mongo_repo):
    assert [mongo_repo.hit_rate_limit("ip:1", 3600) for _ in range(3)] == [1, 2, 3]
    assert mongo_repo.hit_rate_limit("ip:2", 3600) == 1
