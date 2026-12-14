"""FastAPI application. Runs under uvicorn locally and under Mangum on AWS Lambda."""

import logging
import secrets

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .. import __version__
from ..config import Settings, get_settings
from ..metrics import compute_metrics
from ..service import ChatResult, SupportService

SESSION_ID = r"^[A-Za-z0-9_-]{1,64}$"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, pattern=SESSION_ID)
    # In production this comes from the API Gateway JWT authorizer (see _customer_id below),
    # the body field only exists for local demos.
    customer_id: str | None = Field(default=None, max_length=64)


def create_app(service: SupportService | None = None, settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    app = FastAPI(
        title="AI Customer Support Agent",
        version=__version__,
        description="LangGraph function-calling agent for Tier-1 support.",
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"]
    )
    app.state.service = service

    def get_service() -> SupportService:
        if app.state.service is None:  # lazy: keeps cold starts and /health fast
            app.state.service = SupportService.from_settings(settings)
        return app.state.service

    def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
        if settings.api_key and not secrets.compare_digest(x_api_key or "", settings.api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")

    def _customer_id(request: Request, body: ChatRequest) -> str | None:
        # API Gateway HTTP API + JWT authorizer puts verified claims in the Lambda event.
        event = request.scope.get("aws.event") or {}
        claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
        return claims.get("custom:customer_id") or claims.get("sub") or body.customer_id

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.post("/v1/chat", response_model=ChatResult, dependencies=[Depends(require_api_key)])
    def chat(body: ChatRequest, request: Request, svc: SupportService = Depends(get_service)) -> ChatResult:
        return svc.handle(body.message, session_id=body.session_id, customer_id=_customer_id(request, body))

    @app.get("/v1/sessions/{session_id}", dependencies=[Depends(require_api_key)])
    def session_history(session_id: str, svc: SupportService = Depends(get_service)) -> dict:
        return {"session_id": session_id, "messages": svc.history(session_id)}

    @app.get("/v1/tickets/{ticket_id}", dependencies=[Depends(require_api_key)])
    def get_ticket(ticket_id: str, svc: SupportService = Depends(get_service)) -> dict:
        ticket = svc.repo.get_ticket(ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found")
        return ticket.model_dump(mode="json")

    @app.get("/v1/metrics", dependencies=[Depends(require_api_key)])
    def metrics(svc: SupportService = Depends(get_service)) -> dict:
        return compute_metrics(svc.repo.list_interactions())

    return app
