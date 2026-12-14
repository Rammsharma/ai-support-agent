"""Ticket triage: intent, sentiment and priority for every incoming message.

Uses the LLM with structured output when available and falls back to deterministic
keyword rules, so a triage failure never blocks a customer reply.
"""

import logging
import re
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

log = logging.getLogger(__name__)

Intent = Literal[
    "order_status",
    "shipping",
    "refund",
    "cancellation",
    "account_access",
    "billing",
    "product_question",
    "complaint",
    "human_request",
    "other",
]


class Triage(BaseModel):
    intent: Intent = Field(description="Primary reason for contacting support")
    sentiment: Literal["positive", "neutral", "negative", "angry"]
    priority: Literal["low", "normal", "high", "urgent"]
    summary: str = Field(description="One-sentence summary of the customer's request, max 25 words")


TRIAGE_PROMPT = """You triage customer-support messages for an e-commerce company.
Classify the latest customer message.
- human_request: the customer explicitly asks for a person/agent/supervisor.
- complaint: dissatisfaction is the main point and no concrete action is requested.
- priority: urgent = safety, fraud, account takeover or a customer threatening to churn/chargeback;
  high = money involved or angry customer; low = general questions.
Return only the structured result."""

_INTENT_RULES: list[tuple[str, re.Pattern]] = [
    (
        "human_request",
        re.compile(
            r"\b(talk|speak|connect|transfer)\b.{0,25}\b(human|person|agent|representative|someone|manager|supervisor)\b"
            r"|\breal (person|human)\b|\bhuman agent\b",
            re.I,
        ),
    ),
    ("cancellation", re.compile(r"\bcancel", re.I)),
    ("refund", re.compile(r"\b(refund|money back|reimburse|return (it|this|my))", re.I)),
    ("account_access", re.compile(r"\b(password|log ?in|sign ?in|locked|2fa|two.factor|reset)\b", re.I)),
    (
        "billing",
        re.compile(r"\b(charged?|invoice|bill(ing)?|payment|subscription|plan|pro membership)\b", re.I),
    ),
    (
        "shipping",
        re.compile(r"\b(track|tracking|ship(ping|ment|ped)?|deliver|arriv|courier|package|parcel)", re.I),
    ),
    ("order_status", re.compile(r"\b(order|ord-\d+)\b", re.I)),
    ("product_question", re.compile(r"\b(does|is|can) (it|this|the)\b|\bwarranty\b|\bcompatible\b", re.I)),
]
_ANGRY = re.compile(
    r"\b(terrible|awful|worst|unacceptable|furious|ridiculous|scam|disgusting|fed up)\b|!!", re.I
)
_NEGATIVE = re.compile(
    r"\b(late|delay(ed)?|broken|damaged|wrong|missing|still (not|haven)|never|problem|issue)\b", re.I
)
_POSITIVE = re.compile(r"\b(thanks|thank you|great|awesome|love)\b", re.I)
_URGENT = re.compile(r"\b(urgent|asap|immediately|fraud|hacked|chargeback|stolen)\b", re.I)


def heuristic_triage(text: str) -> Triage:
    intent = next((name for name, rx in _INTENT_RULES if rx.search(text)), "other")
    if _ANGRY.search(text):
        sentiment = "angry"
    elif _NEGATIVE.search(text):
        sentiment = "negative"
    elif _POSITIVE.search(text):
        sentiment = "positive"
    else:
        sentiment = "neutral"
    if _URGENT.search(text):
        priority = "urgent"
    elif sentiment == "angry" or intent in ("refund", "billing", "account_access"):
        priority = "high"
    else:
        priority = "normal"
    if intent == "other" and sentiment == "angry":
        intent = "complaint"
    summary = " ".join(text.split()[:25])
    return Triage(intent=intent, sentiment=sentiment, priority=priority, summary=summary)


class TriageClassifier:
    def __init__(self, llm: BaseChatModel | None = None):
        self._structured = None
        if llm is not None:
            try:
                self._structured = llm.with_structured_output(Triage)
            except NotImplementedError:
                log.warning("Model has no structured output support; using keyword triage")

    def classify(self, text: str) -> Triage:
        if self._structured is not None:
            try:
                result = self._structured.invoke([SystemMessage(TRIAGE_PROMPT), HumanMessage(text)])
                if isinstance(result, Triage):
                    return result
            except Exception:  # noqa: BLE001 - triage must never break the turn
                log.exception("LLM triage failed; falling back to keyword triage")
        return heuristic_triage(text)
