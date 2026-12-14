import json

from support_agent.models import OrderStatus, TicketStatus


def run(tool, args: dict, config: dict) -> dict:
    return json.loads(tool.invoke(args, config=config))


def test_order_status_for_owner(tools, ctx):
    out = run(tools["get_order_status"], {"order_id": "ord-1001"}, ctx("C-1001"))
    assert out["ok"] and out["order"]["status"] == "shipped"


def test_other_customers_order_is_hidden(tools, ctx):
    out = run(tools["get_order_status"], {"order_id": "ORD-1004"}, ctx("C-1001"))
    assert not out["ok"]
    assert "No order ORD-1004 found" in out["error"]  # same message as a missing order


def test_track_shipment_flags_overdue(tools, ctx):
    out = run(tools["track_shipment"], {"order_id": "ORD-1006"}, ctx("C-1003"))
    assert out["overdue"] is True
    assert out["events"][0]["status"].startswith("Delayed")


def test_small_refund_is_auto_approved(tools, repo, ctx):
    out = run(tools["process_refund"], {"order_id": "ORD-1002", "reason": "changed mind"}, ctx("C-1001"))
    assert out["status"] == "refunded" and out["refund_id"].startswith("RF-")
    assert repo.get_order("ORD-1002").status == OrderStatus.REFUNDED


def test_refund_cannot_be_issued_twice(tools, ctx):
    run(tools["process_refund"], {"order_id": "ORD-1002", "reason": "x"}, ctx("C-1001"))
    out = run(tools["process_refund"], {"order_id": "ORD-1002", "reason": "x"}, ctx("C-1001"))
    assert not out["ok"] and "already" in out["error"]


def test_large_refund_needs_approval(tools, repo, ctx):
    out = run(tools["process_refund"], {"order_id": "ORD-1004", "reason": "defective"}, ctx("C-1002"))
    assert out["status"] == "pending_approval"
    ticket = repo.get_ticket(out["ticket_id"])
    assert ticket.status == TicketStatus.PENDING_APPROVAL and ticket.assigned_team == "billing-ops"
    assert repo.get_order("ORD-1004").refunded_amount == 0  # money not moved


def test_refund_outside_window_needs_approval(tools, ctx):
    out = run(tools["process_refund"], {"order_id": "ORD-1005", "reason": "late"}, ctx("C-1002"))
    assert out["status"] == "pending_approval" and "window" in out["review_reason"]


def test_partial_refund_amount_is_validated(tools, ctx):
    out = run(tools["process_refund"], {"order_id": "ORD-1002", "reason": "x", "amount": 500}, ctx("C-1001"))
    assert not out["ok"]


def test_cancel_only_while_processing(tools, ctx):
    assert run(tools["cancel_order"], {"order_id": "ORD-1003"}, ctx("C-1001"))["status"] == "cancelled"
    assert not run(tools["cancel_order"], {"order_id": "ORD-1001"}, ctx("C-1001"))["ok"]


def test_password_reset_does_not_reveal_accounts(tools, ctx):
    known = run(tools["send_password_reset"], {"email": "aarav@example.com"}, ctx(None))
    unknown = run(tools["send_password_reset"], {"email": "nobody@example.com"}, ctx(None))
    assert known == unknown


def test_locked_account_goes_to_trust_and_safety(tools, repo, ctx):
    out = run(tools["send_password_reset"], {"email": "daniel@example.com"}, ctx(None))
    assert repo.get_ticket(out["ticket_id"]).assigned_team == "trust-and-safety"


def test_knowledge_base_finds_policy(tools, ctx):
    out = run(tools["search_knowledge_base"], {"query": "how long do refunds take to my card"}, ctx(None))
    assert out["results"][0]["article"] == "Returns and Refunds"


def test_tool_schemas_hide_injected_config(tools):
    for t in tools.values():
        assert "config" not in t.tool_call_schema.model_json_schema().get("properties", {})
