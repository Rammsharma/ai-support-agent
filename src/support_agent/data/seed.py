"""Demo data loader. Dates in seed.json are relative ("days_ago") so the data never goes stale."""

import json
from datetime import datetime, timedelta
from importlib import resources

from ..models import Customer, Order, OrderItem, TrackingEvent, utcnow


def load_seed(now: datetime | None = None) -> tuple[list[Customer], list[Order]]:
    now = now or utcnow()
    raw = json.loads(resources.files(__package__).joinpath("seed.json").read_text("utf-8"))

    def ago(days: float | None) -> datetime | None:
        return None if days is None else now - timedelta(days=days)

    customers = []
    for c in raw["customers"]:
        created = (now - timedelta(days=c.pop("created_days_ago"))).date()
        customers.append(Customer(**c, created_at=created))

    orders = []
    for o in raw["orders"]:
        eta_days = o.pop("eta_in_days", None)
        events = [
            TrackingEvent(timestamp=ago(e["days_ago"]), status=e["status"], location=e["location"])
            for e in o.pop("tracking_events", [])
        ]
        items = [OrderItem(**i) for i in o.pop("items")]
        placed_at = ago(o.pop("placed_days_ago"))
        delivered_at = ago(o.pop("delivered_days_ago", None))
        orders.append(
            Order(
                **o,
                items=items,
                placed_at=placed_at,
                delivered_at=delivered_at,
                estimated_delivery=(now + timedelta(days=eta_days)).date() if eta_days is not None else None,
                tracking_events=events,
            )
        )
    return customers, orders
