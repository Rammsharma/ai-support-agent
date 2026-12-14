"""AWS Lambda entry point (API Gateway HTTP API -> Mangum -> FastAPI)."""

from mangum import Mangum

from .api import create_app

app = create_app()  # created once per container, reused across warm invocations
handler = Mangum(app, lifespan="off")
