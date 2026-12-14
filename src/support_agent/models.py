"""Domain models shared by the repositories, tools, service and API."""

from datetime import UTC, date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(UTC)


class OrderStatus(StrEnum):
    PROCESSING = "processing"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class Customer(BaseModel):
    customer_id: str
    name: str
    email: str
    plan: str
    account_status: str = "active"  # active | locked | suspended
    created_at: date


class OrderItem(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_price: float


class TrackingEvent(BaseModel):
    timestamp: datetime
    status: str
    location: str


class Order(BaseModel):
    order_id: str
    customer_id: str
    items: list[OrderItem]
    total: float
    currency: str = "USD"
    status: OrderStatus
    placed_at: datetime
    delivered_at: datetime | None = None
    estimated_delivery: date | None = None
    carrier: str | None = None
    tracking_number: str | None = None
    tracking_events: list[TrackingEvent] = Field(default_factory=list)
    refunded_amount: float = 0.0

    @property
    def refundable_amount(self) -> float:
        return round(self.total - self.refunded_amount, 2)


class TicketPriority(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class TicketStatus(StrEnum):
    OPEN = "open"
    PENDING_APPROVAL = "pending_approval"
    RESOLVED = "resolved"


class Ticket(BaseModel):
    ticket_id: str
    session_id: str | None = None
    customer_id: str | None = None
    subject: str
    summary: str
    category: str
    priority: TicketPriority = TicketPriority.NORMAL
    status: TicketStatus = TicketStatus.OPEN
    assigned_team: str = "tier2-support"
    created_at: datetime = Field(default_factory=utcnow)


class Resolution(StrEnum):
    AUTOMATED = "automated"  # resolved end-to-end by the agent
    ESCALATED = "escalated"  # handed to a human (ticket created)


class Interaction(BaseModel):
    """One customer turn handled by the agent, used for automation / latency metrics."""

    session_id: str
    customer_id: str | None = None
    intent: str
    resolution: Resolution
    tools_used: list[str] = Field(default_factory=list)
    ticket_id: str | None = None
    latency_ms: int
    created_at: datetime = Field(default_factory=utcnow)
