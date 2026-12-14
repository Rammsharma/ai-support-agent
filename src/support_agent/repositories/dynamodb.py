"""DynamoDB single-table repository.

Key design (table: PK, SK; GSI1: GSI1PK, GSI1SK)

    Entity        PK                  SK                      GSI1PK              GSI1SK
    Customer      CUSTOMER#<id>       PROFILE                 EMAIL#<email>       CUSTOMER
    Order         ORDER#<id>          META                    CUSTOMER#<id>       ORDER#<placed_at>
    Ticket        TICKET#<id>         META                    CUSTOMER#<id>       TICKET#<created_at>
    Conversation  SESSION#<id>        CONVERSATION            -                   -        (TTL)
    Interaction   METRICS#<yyyy-mm>   INTERACTION#<ts>#<sid>  -                   -
"""

import json
import time
from decimal import Decimal
from typing import Any

import boto3
from boto3.dynamodb.conditions import Key

from ..models import Customer, Interaction, Order, Ticket

MAX_STORED_MESSAGES = 60  # keeps the conversation item well under DynamoDB's 400 KB limit


def _to_item(model) -> dict[str, Any]:
    return json.loads(model.model_dump_json(), parse_float=Decimal)


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


class DynamoDBRepository:
    def __init__(
        self,
        table_name: str,
        region: str,
        endpoint_url: str | None = None,
        conversation_ttl_days: int = 7,
        table=None,
    ):
        self._table = table or boto3.resource(
            "dynamodb", region_name=region, endpoint_url=endpoint_url
        ).Table(table_name)
        self._ttl_seconds = conversation_ttl_days * 86400

    # ---- customers ----------------------------------------------------------
    def list_customers(self) -> list[Customer]:
        resp = self._table.scan(
            FilterExpression="SK = :p", ExpressionAttributeValues={":p": "PROFILE"}
        )  # demo-sized data only; production would page through a GSI
        return [Customer.model_validate(_plain(i)) for i in resp.get("Items", [])]

    def save_customer(self, customer: Customer) -> None:
        self._table.put_item(
            Item={
                "PK": f"CUSTOMER#{customer.customer_id}",
                "SK": "PROFILE",
                "GSI1PK": f"EMAIL#{customer.email.lower()}",
                "GSI1SK": "CUSTOMER",
                **_to_item(customer),
            }
        )

    def get_customer(self, customer_id: str) -> Customer | None:
        item = self._table.get_item(Key={"PK": f"CUSTOMER#{customer_id}", "SK": "PROFILE"}).get("Item")
        return Customer.model_validate(_plain(item)) if item else None

    def find_customer_by_email(self, email: str) -> Customer | None:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(f"EMAIL#{email.strip().lower()}")
            & Key("GSI1SK").eq("CUSTOMER"),
            Limit=1,
        )
        items = resp.get("Items", [])
        return Customer.model_validate(_plain(items[0])) if items else None

    # ---- orders -------------------------------------------------------------
    def get_order(self, order_id: str) -> Order | None:
        item = self._table.get_item(Key={"PK": f"ORDER#{order_id}", "SK": "META"}).get("Item")
        return Order.model_validate(_plain(item)) if item else None

    def list_orders(self, customer_id: str) -> list[Order]:
        resp = self._table.query(
            IndexName="GSI1",
            KeyConditionExpression=Key("GSI1PK").eq(f"CUSTOMER#{customer_id}")
            & Key("GSI1SK").begins_with("ORDER#"),
            ScanIndexForward=False,
        )
        return [Order.model_validate(_plain(i)) for i in resp.get("Items", [])]

    def save_order(self, order: Order) -> None:
        self._table.put_item(
            Item={
                "PK": f"ORDER#{order.order_id}",
                "SK": "META",
                "GSI1PK": f"CUSTOMER#{order.customer_id}",
                "GSI1SK": f"ORDER#{order.placed_at.isoformat()}",
                **_to_item(order),
            }
        )

    # ---- tickets ------------------------------------------------------------
    def save_ticket(self, ticket: Ticket) -> None:
        item = {"PK": f"TICKET#{ticket.ticket_id}", "SK": "META", **_to_item(ticket)}
        if ticket.customer_id:
            item["GSI1PK"] = f"CUSTOMER#{ticket.customer_id}"
            item["GSI1SK"] = f"TICKET#{ticket.created_at.isoformat()}"
        self._table.put_item(Item=item)

    def get_ticket(self, ticket_id: str) -> Ticket | None:
        item = self._table.get_item(Key={"PK": f"TICKET#{ticket_id}", "SK": "META"}).get("Item")
        return Ticket.model_validate(_plain(item)) if item else None

    # ---- conversation memory -----------------------------------------------
    def load_conversation(self, session_id: str) -> list[dict]:
        item = self._table.get_item(Key={"PK": f"SESSION#{session_id}", "SK": "CONVERSATION"}).get("Item")
        return json.loads(item["messages"]) if item else []

    def save_conversation(self, session_id: str, messages: list[dict]) -> None:
        self._table.put_item(
            Item={
                "PK": f"SESSION#{session_id}",
                "SK": "CONVERSATION",
                "messages": json.dumps(messages[-MAX_STORED_MESSAGES:]),
                "expires_at": int(time.time()) + self._ttl_seconds,
            }
        )

    # ---- analytics ----------------------------------------------------------
    def record_interaction(self, interaction: Interaction) -> None:
        ts = interaction.created_at
        self._table.put_item(
            Item={
                "PK": f"METRICS#{ts:%Y-%m}",
                "SK": f"INTERACTION#{ts.isoformat()}#{interaction.session_id}",
                **_to_item(interaction),
            }
        )

    def list_interactions(self, limit: int = 1000) -> list[Interaction]:
        # Current month only: enough for the dashboard. Long-range analytics should
        # come from a DynamoDB Stream -> S3 -> Athena pipeline, not from this table.
        month = time.strftime("%Y-%m", time.gmtime())
        resp = self._table.query(
            KeyConditionExpression=Key("PK").eq(f"METRICS#{month}") & Key("SK").begins_with("INTERACTION#"),
            ScanIndexForward=False,
            Limit=limit,
        )
        return [Interaction.model_validate(_plain(i)) for i in resp.get("Items", [])]

    # ---- demo + abuse protection --------------------------------------------
    def seed(self, customers: list[Customer], orders: list[Order]) -> None:
        for c in customers:
            self.save_customer(c)
        for o in orders:
            self.save_order(o)

    def hit_rate_limit(self, key: str, window_seconds: int) -> int:
        window = int(time.time() // window_seconds)
        resp = self._table.update_item(
            Key={"PK": f"RATE#{key}", "SK": str(window)},
            UpdateExpression="ADD hits :one SET expires_at = :exp",
            ExpressionAttributeValues={":one": 1, ":exp": (window + 2) * window_seconds},
            ReturnValues="UPDATED_NEW",
        )
        return int(resp["Attributes"]["hits"])
