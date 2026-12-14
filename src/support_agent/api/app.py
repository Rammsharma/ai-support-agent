"""FastAPI application. Runs under uvicorn locally, on Vercel (Python runtime) or on AWS Lambda."""

import logging
import secrets
from functools import cache
from importlib import resources

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .. import __version__
from ..config import Settings, get_settings
from ..data.seed import load_seed
from ..metrics import compute_metrics
from ..service import ChatResult, SupportService

SESSION_ID = r"^[A-Za-z0-9_-]{1,64}$"


@cache
def _demo_page() -> str:
    return resources.files("support_agent.web").joinpath("index.html").read_text("utf-8")


def _client_ip(request: Request) -> str:
    # Vercel / API Gateway / most proxies put the original client first in X-Forwarded-For.
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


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
            try:
                app.state.service = SupportService.from_settings(settings)
            except RuntimeError as exc:  # missing API key / database URI
                logging.getLogger(__name__).error("Agent not configured: %s", exc)
                raise HTTPException(status_code=503, detail=f"Agent not configured: {exc}") from exc
        return app.state.service

    def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
        if settings.api_key and not secrets.compare_digest(x_api_key or "", settings.api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")

    def _customer_id(request: Request, body: ChatRequest) -> str | None:
        # API Gateway HTTP API + JWT authorizer puts verified claims in the Lambda event.
        event = request.scope.get("aws.event") or {}
        claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
        return claims.get("custom:customer_id") or claims.get("sub") or body.customer_id

    def rate_limited(bucket: str, limit: int):
        def check(request: Request, svc: SupportService = Depends(get_service)) -> None:
            if limit <= 0:
                return
            if svc.repo.hit_rate_limit(f"{bucket}:{_client_ip(request)}", 3600) > limit:
                raise HTTPException(
                    status_code=429,
                    detail="Demo limit reached for this hour. Please try again later.",
                )

        return check

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def demo_page() -> str:
        return _demo_page()

    @app.get("/v1/config")
    def public_config() -> dict:
        """Non-secret runtime info the UI renders (company, model, storage)."""
        model = {
            "gemini": settings.gemini_model,
            "openai": settings.openai_model,
            "groq": settings.groq_model,
        }[settings.llm_provider]
        return {
            "company_name": settings.company_name,
            "llm_provider": settings.llm_provider,
            "model": model,
            "storage_backend": settings.storage_backend,
            "auto_refund_limit": settings.auto_refund_limit,
            "refund_window_days": settings.refund_window_days,
        }

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "version": __version__}

    @app.post(
        "/v1/chat",
        response_model=ChatResult,
        dependencies=[
            Depends(require_api_key),
            Depends(rate_limited("chat", settings.rate_limit_per_hour)),
        ],
    )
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

    # ---- demo helpers (DEMO_MODE=true): power the customer switcher in the UI ----------
    if settings.demo_mode:

        @app.get("/v1/demo/customers", tags=["demo"])
        def demo_customers(svc: SupportService = Depends(get_service)) -> list[dict]:
            return [
                {
                    "customer_id": c.customer_id,
                    "name": c.name,
                    "email": c.email,
                    "plan": c.plan,
                    "account_status": c.account_status,
                    "orders": [
                        {
                            "order_id": o.order_id,
                            "status": o.status.value,
                            "items": ", ".join(i.name for i in o.items),
                            "total": f"{o.total:.2f} {o.currency}",
                        }
                        for o in svc.repo.list_orders(c.customer_id)
                    ],
                }
                for c in svc.repo.list_customers()
            ]

        @app.post("/v1/demo/reset", tags=["demo"], dependencies=[Depends(rate_limited("reset", 20))])
        def demo_reset(svc: SupportService = Depends(get_service)) -> dict:
            customers, orders = load_seed()
            svc.repo.seed(customers, orders)
            return {"status": "reset", "customers": len(customers), "orders": len(orders)}

    return app
