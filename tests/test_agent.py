from langchain_core.messages import AIMessage

from support_agent.agent import heuristic_triage, redact_pii
from support_agent.metrics import compute_metrics
from support_agent.models import Resolution
from tests.conftest import call


def test_tool_loop_resolves_ticket_automatically(make_service):
    service = make_service(
        [
            call("track_shipment", order_id="ORD-1001"),
            AIMessage(content="Your headphones (ORD-1001) are out for delivery today with BlueDart."),
        ]
    )
    result = service.handle("Where is my order ORD-1001?", customer_id="C-1001")
    assert result.resolution == Resolution.AUTOMATED
    assert result.tools_used == ["track_shipment"]
    assert result.intent in ("shipping", "order_status")
    assert "out for delivery" in result.reply


def test_refund_over_limit_is_escalated(make_service):
    service = make_service(
        [
            call("process_refund", order_id="ORD-1004", reason="stopped working"),
            AIMessage(content="I've sent your refund for review."),
        ]
    )
    result = service.handle("Please refund my smartwatch ORD-1004", customer_id="C-1002")
    assert result.resolution == Resolution.ESCALATED
    assert result.ticket_id and result.ticket_id.startswith("TCK-")


def test_explicit_human_request_skips_the_llm(make_service, repo):
    service = make_service([])  # the model must not be called
    result = service.handle("I want to talk to a real person", customer_id="C-1001")
    assert result.resolution == Resolution.ESCALATED
    assert repo.get_ticket(result.ticket_id).category == "human_request"


def test_conversation_memory_persists_across_turns(make_service):
    service = make_service(
        [
            AIMessage(content="Sure, which order is it?"),
            call("get_order_status", order_id="ORD-1002"),
            AIMessage(content="ORD-1002 was delivered 6 days ago."),
        ]
    )
    first = service.handle("I have a question about an order", customer_id="C-1001")
    second = service.handle("ORD-1002", session_id=first.session_id, customer_id="C-1001")
    transcript = service.history(first.session_id)
    assert [m["role"] for m in transcript] == ["customer", "agent", "customer", "agent"]
    assert second.tools_used == ["get_order_status"]


def test_runaway_tool_loop_is_cut_off(make_service, settings):
    loop = [call("search_knowledge_base", call_id=f"c{i}", query="refund") for i in range(20)]
    service = make_service(loop)
    result = service.handle("refund policy?", customer_id="C-1001")
    assert result.resolution == Resolution.ESCALATED
    assert len(result.tools_used) == settings.max_tool_iterations


def test_llm_failure_degrades_to_ticket(make_service):
    service = make_service([])  # empty script -> the fake model raises on first call
    result = service.handle("What's your return policy?", customer_id="C-1001")
    assert result.resolution == Resolution.ESCALATED
    assert result.ticket_id in result.reply


def test_card_numbers_are_redacted_before_storage(make_service, repo):
    service = make_service([AIMessage(content="Please don't share card details here.")])
    result = service.handle("my card is 4111 1111 1111 1111 cvv 123", customer_id="C-1001")
    stored = str(repo.load_conversation(result.session_id))
    assert "4111 1111 1111 1111" not in stored and "••••1111" in stored
    assert "cvv 123" not in stored


def test_redact_keeps_order_ids_and_phone_like_numbers():
    assert redact_pii("order ORD-1001, call 9876543210") == "order ORD-1001, call 9876543210"


def test_heuristic_triage():
    assert heuristic_triage("Can I speak to a supervisor?").intent == "human_request"
    t = heuristic_triage("This is unacceptable, I was charged twice! Fix it ASAP")
    assert (t.intent, t.sentiment, t.priority) == ("billing", "angry", "urgent")


def test_metrics(make_service):
    service = make_service(
        [
            call("track_shipment", order_id="ORD-1001"),
            AIMessage(content="On its way."),
            AIMessage(content="Glad to help!"),
        ]
    )
    service.handle("track ORD-1001", customer_id="C-1001")
    service.handle("thanks!", customer_id="C-1001")
    service.handle("connect me to a human agent", customer_id="C-1001")
    m = compute_metrics(service.repo.list_interactions())
    assert m["total_interactions"] == 3 and m["automated"] == 2
    assert m["automation_rate_pct"] == 66.7
    assert m["tool_usage"] == {"track_shipment": 1}
