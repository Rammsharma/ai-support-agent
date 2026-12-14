from ..config import Settings
from .base import SupportRepository
from .memory import InMemoryRepository


def build_repository(settings: Settings) -> SupportRepository:
    if settings.storage_backend == "mongodb":
        from .mongodb import MongoRepository

        if not settings.mongodb_uri:
            raise RuntimeError("MONGODB_URI is not set")
        return MongoRepository(
            uri=settings.mongodb_uri,
            db_name=settings.mongodb_db,
            conversation_ttl_days=settings.conversation_ttl_days,
        )
    if settings.storage_backend == "dynamodb":
        from .dynamodb import DynamoDBRepository

        return DynamoDBRepository(
            table_name=settings.dynamodb_table,
            region=settings.aws_region,
            endpoint_url=settings.dynamodb_endpoint_url,
            conversation_ttl_days=settings.conversation_ttl_days,
        )
    return InMemoryRepository()


__all__ = ["SupportRepository", "InMemoryRepository", "build_repository"]
