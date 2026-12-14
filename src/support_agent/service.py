"""SupportService: the single entry point used by the API, the Lambda handler and the CLI."""

import json
import logging
import time
from uuid import uuid4

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    ToolMessage,
    messages_from_dict,
    messages_to_dict,
)
from pydantic import BaseModel

from .agent import TriageClassifier, build_support_graph, heuristic_triage, redact_pii
from .agent.graph import SKIPPED_TOOL_RESULT
from .config import Settings, get_settings
from .knowledge_base import KnowledgeBase
from .llm import build_chat_model
from .models import Interaction, Resolution, TicketPriority
from .repositories import SupportRepository, build_repository
from .tickets import open_ticket
from .tools import build_tools

log = logging.getLogger(__name__)

FALLBACK_REPLY = (
    "Sorry, I'm having trouble right now. I've created ticket {ticket_id} so a specialist "
    "can pick this up; you'll hear back within 2 business hours."
)


class ChatResult(BaseModel):
    session_id: str
    reply: str
    intent: str
    sentiment: str
    priority: str
    resolution: Resolution
    ticket_id: str | None = None
    tools_used: list[str]
    latency_ms: int


class SupportService:
    def __init__(
        self,
        repo: SupportRepository,
        llm: BaseChatModel,
        settings: Settings | None = None,
        classifier: TriageClassifier | None = None,
        knowledge_base: KnowledgeBase | None = None,
    ):
        self.settings = settings or get_settings()
        self.repo = repo
        self.kb = knowledge_base or KnowledgeBase.from_package()
        self.tools = build_tools(repo, self.settings, self.kb)
        self.classifier = classifier or TriageClassifier(llm if self.settings.llm_triage else None)
        self.graph = build_support_graph(llm, self.tools, repo, self.settings, self.classifier)

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "SupportService":
        settings = settings or get_settings()
        return cls(build_repository(settings), build_chat_model(settings), settings)

    def handle(
        self, message: str, session_id: str | None = None, customer_id: str | None = None
    ) -> ChatResult:
        started = time.perf_counter()
        session_id = session_id or uuid4().hex
        history = messages_from_dict(self.repo.load_conversation(session_id))
        inputs = [*history, HumanMessage(redact_pii(message))]
        config = {
            "configurable": {"session_id": session_id, "customer_id": customer_id},
            "recursion_limit": 4 * self.settings.max_tool_iterations + 10,
            "run_name": "support_turn",
            "tags": ["support-agent"],
            "metadata": {"session_id": session_id},
        }

        try:
            state = self.graph.invoke({"messages": inputs}, config)
        except Exception:
            log.exception("Agent turn failed", extra={"session_id": session_id})
            return self._fallback(message, session_id, customer_id, inputs, started)

        new_messages = state["messages"][len(inputs) :]
        tools_used = [
            m.name
            for m in new_messages
            if isinstance(m, ToolMessage) and m.name and m.content != SKIPPED_TOOL_RESULT
        ]
        ticket_id = state.get("ticket_id") or _ticket_from_tools(new_messages)
        reply = next(
            (str(m.text) for m in reversed(new_messages) if isinstance(m, AIMessage) and m.text),
            "Could you tell me a bit more so I can help?",
        )
        resolution = Resolution.ESCALATED if ticket_id else Resolution.AUTOMATED

        self.repo.save_conversation(session_id, messages_to_dict(state["messages"]))
        result = ChatResult(
            session_id=session_id,
            reply=reply,
            intent=state.get("intent", "other"),
            sentiment=state.get("sentiment", "neutral"),
            priority=state.get("priority", "normal"),
            resolution=resolution,
            ticket_id=ticket_id,
            tools_used=tools_used,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        self._record(result, customer_id)
        log.info(
            "turn handled",
            extra={
                "session_id": session_id,
                "intent": result.intent,
                "resolution": resolution.value,
                "latency_ms": result.latency_ms,
            },
        )
        return result

    def _fallback(self, message, session_id, customer_id, inputs, started) -> ChatResult:
        triage = heuristic_triage(redact_pii(message))  # no LLM needed, so it works during outages
        ticket = open_ticket(
            self.repo,
            subject="AI agent failure: needs manual handling",
            summary=redact_pii(message),
            category=triage.intent,
            priority=TicketPriority.HIGH,
            session_id=session_id,
            customer_id=customer_id,
        )
        reply = FALLBACK_REPLY.format(ticket_id=ticket.ticket_id)
        self.repo.save_conversation(session_id, messages_to_dict([*inputs, AIMessage(reply)]))
        result = ChatResult(
            session_id=session_id,
            reply=reply,
            intent=triage.intent,
            sentiment=triage.sentiment,
            priority="high",
            resolution=Resolution.ESCALATED,
            ticket_id=ticket.ticket_id,
            tools_used=[],
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        self._record(result, customer_id)
        return result

    def _record(self, result: ChatResult, customer_id: str | None) -> None:
        try:
            self.repo.record_interaction(
                Interaction(
                    session_id=result.session_id,
                    customer_id=customer_id,
                    intent=result.intent,
                    resolution=result.resolution,
                    tools_used=result.tools_used,
                    ticket_id=result.ticket_id,
                    latency_ms=result.latency_ms,
                )
            )
        except Exception:  # analytics must never fail a customer reply
            log.exception("Failed to record interaction")

    def history(self, session_id: str) -> list[dict]:
        """Customer-visible transcript (human + assistant text only)."""
        out = []
        for m in messages_from_dict(self.repo.load_conversation(session_id)):
            if isinstance(m, HumanMessage):
                out.append({"role": "customer", "content": str(m.text)})
            elif isinstance(m, AIMessage) and m.text:
                out.append({"role": "agent", "content": str(m.text)})
        return out


def _ticket_from_tools(messages) -> str | None:
    for m in messages:
        if isinstance(m, ToolMessage):
            try:
                payload = json.loads(m.content) if isinstance(m.content, str) else {}
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and payload.get("ticket_id"):
                return payload["ticket_id"]
    return None
