"""Ticket creation, shared by the escalation tool, the refund guardrail and the handoff node."""

from uuid import uuid4

from .models import Ticket, TicketPriority, TicketStatus
from .repositories.base import SupportRepository

TEAM_BY_CATEGORY = {
    "refund": "billing-ops",
    "refund_approval": "billing-ops",
    "billing": "billing-ops",
    "account_access": "trust-and-safety",
    "account_security": "trust-and-safety",
    "shipping": "logistics",
    "order_status": "logistics",
    "complaint": "customer-care-leads",
}


def open_ticket(
    repo: SupportRepository,
    *,
    subject: str,
    summary: str,
    category: str,
    priority: TicketPriority | str = TicketPriority.NORMAL,
    status: TicketStatus = TicketStatus.OPEN,
    session_id: str | None = None,
    customer_id: str | None = None,
) -> Ticket:
    ticket = Ticket(
        ticket_id=f"TCK-{uuid4().hex[:8].upper()}",
        session_id=session_id,
        customer_id=customer_id,
        subject=subject[:200],
        summary=summary[:2000],
        category=category,
        priority=TicketPriority(priority),
        status=status,
        assigned_team=TEAM_BY_CATEGORY.get(category, "tier2-support"),
    )
    repo.save_ticket(ticket)
    return ticket
