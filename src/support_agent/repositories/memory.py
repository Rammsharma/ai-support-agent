"""In-memory repository, seeded with demo data. Used for local dev and tests."""

import threading
import time
from collections import defaultdict

from ..data.seed import load_seed
from ..models import Customer, Interaction, Order, Ticket


class InMemoryRepository:
    def __init__(self, customers: list[Customer] | None = None, orders: list[Order] | None = None):
        if customers is None and orders is None:
            customers, orders = load_seed()
        self._customers = {c.customer_id: c for c in customers or []}
        self._orders = {o.order_id: o for o in orders or []}
        self._tickets: dict[str, Ticket] = {}
        self._conversations: dict[str, list[dict]] = {}
        self._interactions: list[Interaction] = []
        self._rate: dict[str, int] = defaultdict(int)
        self._lock = threading.Lock()

    def list_customers(self) -> list[Customer]:
        return [c.model_copy(deep=True) for c in self._customers.values()]

    def seed(self, customers: list[Customer], orders: list[Order]) -> None:
        with self._lock:
            self._customers = {c.customer_id: c for c in customers}
            self._orders = {o.order_id: o for o in orders}

    def hit_rate_limit(self, key: str, window_seconds: int) -> int:
        bucket = f"{key}:{int(time.time() // window_seconds)}"
        with self._lock:
            self._rate[bucket] += 1
            return self._rate[bucket]

    def get_customer(self, customer_id: str) -> Customer | None:
        c = self._customers.get(customer_id)
        return c.model_copy(deep=True) if c else None

    def find_customer_by_email(self, email: str) -> Customer | None:
        email = email.strip().lower()
        for c in self._customers.values():
            if c.email.lower() == email:
                return c.model_copy(deep=True)
        return None

    def get_order(self, order_id: str) -> Order | None:
        o = self._orders.get(order_id)
        return o.model_copy(deep=True) if o else None

    def list_orders(self, customer_id: str) -> list[Order]:
        orders = [o for o in self._orders.values() if o.customer_id == customer_id]
        return [o.model_copy(deep=True) for o in sorted(orders, key=lambda o: o.placed_at, reverse=True)]

    def save_order(self, order: Order) -> None:
        with self._lock:
            self._orders[order.order_id] = order.model_copy(deep=True)

    def save_ticket(self, ticket: Ticket) -> None:
        with self._lock:
            self._tickets[ticket.ticket_id] = ticket.model_copy(deep=True)

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        t = self._tickets.get(ticket_id)
        return t.model_copy(deep=True) if t else None

    def load_conversation(self, session_id: str) -> list[dict]:
        return list(self._conversations.get(session_id, []))

    def save_conversation(self, session_id: str, messages: list[dict]) -> None:
        with self._lock:
            self._conversations[session_id] = list(messages)

    def record_interaction(self, interaction: Interaction) -> None:
        with self._lock:
            self._interactions.append(interaction)

    def list_interactions(self, limit: int = 1000) -> list[Interaction]:
        return list(self._interactions[-limit:])
