"""Function-calling tools exposed to the LLM.

Every tool:
  * returns a JSON string, so the model always sees structured, unambiguous results;
  * reads the signed-in customer from the RunnableConfig (never from the model's arguments),
    so the model cannot be talked into reading or changing another customer's data;
  * enforces business rules itself (refund limits, refund window, cancellable states),
    instead of trusting the prompt to do it.
"""

import json
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool

from ..config import Settings
from ..knowledge_base import KnowledgeBase
from ..models import Order, OrderStatus, TicketPriority, TicketStatus, utcnow
from ..repositories.base import SupportRepository
from ..tickets import open_ticket


def _ok(**data) -> str:
    return json.dumps({"ok": True, **data}, default=str)


def _err(message: str, **data) -> str:
    return json.dumps({"ok": False, "error": message, **data}, default=str)


def _ctx(config: RunnableConfig | None) -> tuple[str | None, str | None]:
    c = (config or {}).get("configurable", {})
    return c.get("session_id"), c.get("customer_id")


def _order_summary(o: Order) -> dict:
    return {
        "order_id": o.order_id,
        "status": o.status.value,
        "items": [f"{i.quantity} x {i.name}" for i in o.items],
        "total": f"{o.total:.2f} {o.currency}",
        "placed_on": o.placed_at.date().isoformat(),
        "delivered_on": o.delivered_at.date().isoformat() if o.delivered_at else None,
        "estimated_delivery": o.estimated_delivery.isoformat() if o.estimated_delivery else None,
        "refunded": f"{o.refunded_amount:.2f} {o.currency}" if o.refunded_amount else None,
    }


def build_tools(repo: SupportRepository, settings: Settings, kb: KnowledgeBase) -> list[BaseTool]:

    def load_order(order_id: str, config: RunnableConfig) -> tuple[Order | None, str | None]:
        oid = order_id.strip().upper()
        order = repo.get_order(oid)
        _, customer_id = _ctx(config)
        # Same message for "missing" and "someone else's" so order IDs cannot be enumerated.
        if order is None or (customer_id and order.customer_id != customer_id):
            return None, _err(f"No order {oid} found on this account. Ask the customer to check the ID.")
        return order, None

    @tool
    def get_order_status(order_id: str, config: RunnableConfig) -> str:
        """Get the status, items, total and key dates of one order (e.g. ORD-1001)."""
        order, error = load_order(order_id, config)
        return error or _ok(order=_order_summary(order))

    @tool
    def list_recent_orders(config: RunnableConfig, limit: int = 5) -> str:
        """List the signed-in customer's most recent orders. Use when they don't know the order ID."""
        _, customer_id = _ctx(config)
        if not customer_id:
            return _err("Customer is not signed in. Ask for the order ID instead.")
        orders = repo.list_orders(customer_id)[: max(1, min(limit, 10))]
        return _ok(orders=[_order_summary(o) for o in orders])

    @tool
    def track_shipment(order_id: str, config: RunnableConfig) -> str:
        """Get carrier, tracking number, latest tracking events and delivery estimate for an order."""
        order, error = load_order(order_id, config)
        if error:
            return error
        if order.status == OrderStatus.PROCESSING:
            return _ok(
                order_id=order.order_id,
                status="processing",
                note="Not shipped yet.",
                estimated_delivery=order.estimated_delivery,
            )
        events = sorted(order.tracking_events, key=lambda e: e.timestamp, reverse=True)
        overdue = bool(
            order.status == OrderStatus.SHIPPED
            and order.estimated_delivery
            and order.estimated_delivery < utcnow().date()
        )
        return _ok(
            order_id=order.order_id,
            status=order.status.value,
            carrier=order.carrier,
            tracking_number=order.tracking_number,
            estimated_delivery=order.estimated_delivery,
            overdue=overdue,
            events=[
                {
                    "time": e.timestamp.strftime("%Y-%m-%d %H:%M UTC"),
                    "status": e.status,
                    "location": e.location,
                }
                for e in events[:5]
            ],
        )

    @tool
    def cancel_order(order_id: str, config: RunnableConfig) -> str:
        """Cancel an order that has not shipped yet. Only call after the customer asked to cancel."""
        order, error = load_order(order_id, config)
        if error:
            return error
        if order.status != OrderStatus.PROCESSING:
            return _err(
                f"Order is {order.status.value} and can no longer be cancelled.",
                alternative="Customer can refuse delivery or return it after it arrives.",
            )
        order.status = OrderStatus.CANCELLED
        order.refunded_amount = order.total
        repo.save_order(order)
        return _ok(
            order_id=order.order_id,
            status="cancelled",
            refund_amount=f"{order.total:.2f} {order.currency}",
            refund_eta="1-3 business days for UPI/wallet, 5-7 for cards",
        )

    @tool
    def process_refund(
        order_id: str, reason: str, config: RunnableConfig, amount: float | None = None
    ) -> str:
        """Refund a delivered order to the original payment method. Omit amount for a full refund.
        Only call after the customer clearly asked for a refund."""
        order, error = load_order(order_id, config)
        if error:
            return error
        session_id, customer_id = _ctx(config)
        if order.status == OrderStatus.REFUNDED or order.refundable_amount <= 0:
            return _err("This order has already been fully refunded.")
        if order.status == OrderStatus.PROCESSING:
            return _err("Order has not shipped yet; cancel it instead of refunding.")
        if order.status != OrderStatus.DELIVERED:
            return _err(f"Order is {order.status.value}; refunds are possible once it is delivered.")

        amount = order.refundable_amount if amount is None else round(float(amount), 2)
        if amount <= 0 or amount > order.refundable_amount:
            return _err(f"Refund amount must be between 0.01 and {order.refundable_amount:.2f}.")

        days_since_delivery = (utcnow() - order.delivered_at).days if order.delivered_at else 0
        outside_window = days_since_delivery > settings.refund_window_days
        over_limit = amount > settings.auto_refund_limit
        if outside_window or over_limit:
            why = (
                f"delivered {days_since_delivery} days ago (window {settings.refund_window_days} days)"
                if outside_window
                else f"amount {amount:.2f} exceeds auto-approval limit {settings.auto_refund_limit:.2f}"
            )
            ticket = open_ticket(
                repo,
                subject=f"Refund approval: {order.order_id}",
                summary=f"Refund of {amount:.2f} {order.currency} requested. Reason: {reason}. Needs review: {why}.",
                category="refund_approval",
                priority=TicketPriority.HIGH,
                status=TicketStatus.PENDING_APPROVAL,
                session_id=session_id,
                customer_id=customer_id or order.customer_id,
            )
            return _ok(
                status="pending_approval",
                ticket_id=ticket.ticket_id,
                review_reason=why,
                sla="Billing team decides within 24 hours.",
            )

        order.refunded_amount = round(order.refunded_amount + amount, 2)
        if order.refundable_amount <= 0:
            order.status = OrderStatus.REFUNDED
        repo.save_order(order)
        return _ok(
            status="refunded",
            refund_id=f"RF-{uuid4().hex[:8].upper()}",
            order_id=order.order_id,
            amount=f"{amount:.2f} {order.currency}",
            eta=(utcnow() + timedelta(days=7)).date().isoformat(),
            note="5-7 business days for cards, 1-3 for UPI/wallet.",
        )

    @tool
    def get_account_overview(config: RunnableConfig) -> str:
        """Get the signed-in customer's plan, account status and order count."""
        _, customer_id = _ctx(config)
        customer = repo.get_customer(customer_id) if customer_id else None
        if not customer:
            return _err("Customer is not signed in.")
        return _ok(
            name=customer.name,
            plan=customer.plan,
            account_status=customer.account_status,
            member_since=customer.created_at,
            orders=len(repo.list_orders(customer_id)),
        )

    @tool
    def send_password_reset(email: str, config: RunnableConfig) -> str:
        """Email a password-reset link. If the account is locked, routes it to Trust & Safety."""
        session_id, customer_id = _ctx(config)
        customer = repo.find_customer_by_email(email)
        if customer_id and customer and customer.customer_id != customer_id:
            return _err("That email does not belong to the signed-in account.")
        if customer and customer.account_status == "locked":
            ticket = open_ticket(
                repo,
                subject="Locked account: identity verification",
                summary=f"Customer {customer.customer_id} is locked out and requested a reset.",
                category="account_security",
                priority=TicketPriority.HIGH,
                session_id=session_id,
                customer_id=customer.customer_id,
            )
            return _ok(
                status="locked_account_escalated",
                ticket_id=ticket.ticket_id,
                sla="Trust & Safety verifies identity, usually within 4 hours.",
            )
        # Identical answer whether or not the email exists (prevents account enumeration).
        return _ok(
            status="sent",
            message="If an account exists for that email, a reset link was sent. It expires in 30 minutes.",
        )

    @tool
    def search_knowledge_base(query: str) -> str:
        """Search help-center policies (shipping, returns, refunds, billing, plans, account security)."""
        hits = kb.search(query, k=3)
        return _ok(results=hits) if hits else _err("No matching policy found.")

    @tool
    def escalate_to_human(
        reason: str,
        summary: str,
        config: RunnableConfig,
        priority: Literal["low", "normal", "high", "urgent"] = "normal",
        category: str = "general",
    ) -> str:
        """Hand the conversation to a human specialist by opening a support ticket.
        summary must give the specialist everything they need without re-reading the chat."""
        session_id, customer_id = _ctx(config)
        ticket = open_ticket(
            repo,
            subject=reason,
            summary=summary,
            category=category,
            priority=priority,
            session_id=session_id,
            customer_id=customer_id,
        )
        return _ok(
            status="escalated",
            ticket_id=ticket.ticket_id,
            team=ticket.assigned_team,
            sla="A specialist replies within 2 business hours.",
        )

    return [
        get_order_status,
        list_recent_orders,
        track_shipment,
        cancel_order,
        process_refund,
        get_account_overview,
        send_password_reset,
        search_knowledge_base,
        escalate_to_human,
    ]
