"""Create the DynamoDB table locally (DynamoDB Local / LocalStack) and load demo data.

    python -m scripts.create_table --endpoint http://localhost:8000

In AWS the table is created by template.yaml; run with --seed-only to just load demo data.
"""

import argparse

import boto3

from support_agent.data.seed import load_seed
from support_agent.repositories.dynamodb import DynamoDBRepository

TABLE_SPEC = {
    "KeySchema": [{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
    "AttributeDefinitions": [
        {"AttributeName": n, "AttributeType": "S"} for n in ("PK", "SK", "GSI1PK", "GSI1SK")
    ],
    "GlobalSecondaryIndexes": [
        {
            "IndexName": "GSI1",
            "KeySchema": [
                {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
            ],
            "Projection": {"ProjectionType": "ALL"},
        }
    ],
    "BillingMode": "PAY_PER_REQUEST",
}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--table", default="ai-support-agent")
    p.add_argument("--region", default="ap-south-1")
    p.add_argument("--endpoint", default=None)
    p.add_argument("--seed-only", action="store_true")
    a = p.parse_args()

    ddb = boto3.resource("dynamodb", region_name=a.region, endpoint_url=a.endpoint)
    if not a.seed_only:
        table = ddb.create_table(TableName=a.table, **TABLE_SPEC)
        table.wait_until_exists()
        print(f"created table {a.table}")

    repo = DynamoDBRepository(a.table, a.region, endpoint_url=a.endpoint)
    customers, orders = load_seed()
    for c in customers:
        repo.save_customer(c)
    for o in orders:
        repo.save_order(o)
    print(f"seeded {len(customers)} customers and {len(orders)} orders")


if __name__ == "__main__":
    main()
