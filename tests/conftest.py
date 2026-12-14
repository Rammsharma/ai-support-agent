from collections.abc import Iterator

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from support_agent.agent import TriageClassifier
from support_agent.config import Settings
from support_agent.knowledge_base import KnowledgeBase
from support_agent.repositories import InMemoryRepository
from support_agent.service import SupportService
from support_agent.tools import build_tools


class FakeToolCallingModel(GenericFakeChatModel):
    """Replays scripted AIMessages (including tool calls) and accepts bind_tools()."""

    def bind_tools(self, tools, **kwargs):
        return self


def call(name: str, call_id: str = "call_1", **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, llm_triage=False, openai_api_key="test", api_key=None)


@pytest.fixture
def repo() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture
def kb() -> KnowledgeBase:
    return KnowledgeBase.from_package()


@pytest.fixture
def tools(repo, settings, kb) -> dict:
    return {t.name: t for t in build_tools(repo, settings, kb)}


@pytest.fixture
def make_service(repo, settings, kb):
    def _make(script: list[AIMessage]) -> SupportService:
        llm = FakeToolCallingModel(messages=iter(script))
        return SupportService(repo, llm, settings, classifier=TriageClassifier(None), knowledge_base=kb)

    return _make


def as_customer(customer_id: str | None, session_id: str = "s-test") -> dict:
    return {"configurable": {"customer_id": customer_id, "session_id": session_id}}


@pytest.fixture
def ctx():
    return as_customer


Script = Iterator[AIMessage]
