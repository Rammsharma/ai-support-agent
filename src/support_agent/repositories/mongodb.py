"""MongoDB repository: runs on a free MongoDB Atlas M0 cluster (used by the live demo).

Collections: customers, orders, tickets, conversations (TTL), interactions, rate_limits (TTL).
Documents are the domain models dumped in JSON mode with the entity id as `_id`.
"""

import logging
from datetime import UTC, datetime, timedelta

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.database import Database

from ..data.seed import load_seed
from ..models import Customer, Interaction, Order, Ticket

log = logging.getLogger(__name__)
MAX_STORED_MESSAGES = 60


def _doc(model, id_field: str) -> dict:
    data = model.model_dump(mode="json")
    return {"_id": data[id_field], **data}


class MongoRepository:
    def __init__(
        self,
        uri: str | None = None,
        db_name: str = "support_agent",
        conversation_ttl_days: int = 7,
        database: Database | None = None,
        auto_seed: bool = True,
    ):
        if database is None:
            # Small pool + short timeouts suit serverless functions (one client per warm instance).
            client = MongoClient(
                uri, appname="ai-support-agent", maxPoolSize=5, serverSelectionTimeoutMS=5000
            )
            database = client[db_name]
        self.db = database
        self._ttl = timedelta(days=conversation_ttl_days)
        self._ensure_indexes()
        if auto_seed and self.db.customers.estimated_document_count() == 0:
            log.info("Empty database: loading demo customers and orders")
            self.seed(*load_seed())

    def _ensure_indexes(self) -> None:
        try:
            self.db.customers.create_index([("email", ASCENDING)], unique=True)
            self.db.orders.create_index([("customer_id", ASCENDING), ("placed_at", DESCENDING)])
            self.db.tickets.create_index([("customer_id", ASCENDING), ("created_at", DESCENDING)])
            self.db.conversations.create_index("expires_at", expireAfterSeconds=0)
            self.db.interactions.create_index([("created_at", DESCENDING)])
            self.db.rate_limits.create_index("expires_at", expireAfterSeconds=0)
        except Exception:  # indexes are an optimisation; never block startup on them
            log.exception("Could not ensure MongoDB indexes")

    # ---- customers ----------------------------------------------------------
    def list_customers(self) -> list[Customer]:
        return [Customer.model_validate(d) for d in self.db.customers.find().sort("_id", ASCENDING)]

    def get_customer(self, customer_id: str) -> Customer | None:
        d = self.db.customers.find_one({"_id": customer_id})
        return Customer.model_validate(d) if d else None

    def find_customer_by_email(self, email: str) -> Customer | None:
        d = self.db.customers.find_one({"email": email.strip().lower()})
        return Customer.model_validate(d) if d else None

    # ---- orders -------------------------------------------------------------
    def get_order(self, order_id: str) -> Order | None:
        d = self.db.orders.find_one({"_id": order_id})
        return Order.model_validate(d) if d else None

    def list_orders(self, customer_id: str) -> list[Order]:
        cursor = self.db.orders.find({"customer_id": customer_id}).sort("placed_at", DESCENDING)
        return [Order.model_validate(d) for d in cursor]

    def save_order(self, order: Order) -> None:
        self.db.orders.replace_one({"_id": order.order_id}, _doc(order, "order_id"), upsert=True)

    # ---- tickets ------------------------------------------------------------
    def save_ticket(self, ticket: Ticket) -> None:
        self.db.tickets.replace_one({"_id": ticket.ticket_id}, _doc(ticket, "ticket_id"), upsert=True)

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        d = self.db.tickets.find_one({"_id": ticket_id})
        return Ticket.model_validate(d) if d else None

    # ---- conversation memory -----------------------------------------------
    def load_conversation(self, session_id: str) -> list[dict]:
        d = self.db.conversations.find_one({"_id": session_id})
        return d["messages"] if d else []

    def save_conversation(self, session_id: str, messages: list[dict]) -> None:
        self.db.conversations.replace_one(
            {"_id": session_id},
            {
                "_id": session_id,
                "messages": messages[-MAX_STORED_MESSAGES:],
                "expires_at": datetime.now(UTC) + self._ttl,
            },
            upsert=True,
        )

    # ---- analytics ----------------------------------------------------------
    def record_interaction(self, interaction: Interaction) -> None:
        self.db.interactions.insert_one(interaction.model_dump(mode="json"))

    def list_interactions(self, limit: int = 1000) -> list[Interaction]:
        cursor = self.db.interactions.find({}, {"_id": 0}).sort("created_at", DESCENDING).limit(limit)
        return [Interaction.model_validate(d) for d in cursor]

    # ---- demo + abuse protection --------------------------------------------
    def seed(self, customers: list[Customer], orders: list[Order]) -> None:
        self.db.customers.delete_many({})
        self.db.orders.delete_many({})
        if customers:
            docs = [_doc(c, "customer_id") for c in customers]
            for d in docs:
                d["email"] = d["email"].lower()
            self.db.customers.insert_many(docs)
        if orders:
            self.db.orders.insert_many([_doc(o, "order_id") for o in orders])

    def hit_rate_limit(self, key: str, window_seconds: int) -> int:
        now = datetime.now(UTC)
        window = int(now.timestamp() // window_seconds)
        doc = self.db.rate_limits.find_one_and_update(
            {"_id": f"{key}:{window}"},
            {
                "$inc": {"hits": 1},
                "$setOnInsert": {"expires_at": now + timedelta(seconds=2 * window_seconds)},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return int(doc["hits"])
