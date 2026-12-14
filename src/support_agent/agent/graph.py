"""LangGraph state machine for one support turn.

START ─► triage ─┬─► agent ◄──► tools        (function-calling loop)
                 │     │
                 │     ├─► END              (answer ready)
                 │     └─► handoff ─► END   (loop budget exceeded)
                 └─► handoff ─► END         (customer asked for a human / urgent + angry)
"""

from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage, trim_messages
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from ..config import Settings
from ..models import TicketPriority, utcnow
from ..repositories.base import SupportRepository
from ..tickets import open_ticket
from .classifier import TriageClassifier
from .prompts import SYSTEM_PROMPT

SKIPPED_TOOL_RESULT = '{"ok": false, "error": "skipped: escalated to human"}'


class SupportState(MessagesState):
    intent: str
    sentiment: str
    priority: str
    summary: str
    tool_iterations: int
    escalated: bool
    ticket_id: str | None


def _latest_human_text(state: SupportState) -> str:
    for message in reversed(state["messages"]):
        if isinstance(message, HumanMessage):
            return str(message.text)
    return ""


def build_support_graph(
    llm: BaseChatModel,
    tools: list[BaseTool],
    repo: SupportRepository,
    settings: Settings,
    classifier: TriageClassifier,
):
    # Retry only the model call on transient provider errors (disconnects, 5xx, timeouts).
    # Tools are not retried here, so side effects such as refunds can never run twice.
    llm_with_tools = llm.bind_tools(tools).with_retry(
        stop_after_attempt=3,
        wait_exponential_jitter=True,
        exponential_jitter_params={"initial": 0.5, "max": 4},
    )

    def triage(state: SupportState) -> dict:
        result = classifier.classify(_latest_human_text(state))
        return {
            "intent": result.intent,
            "sentiment": result.sentiment,
            "priority": result.priority,
            "summary": result.summary,
            "tool_iterations": 0,
            "escalated": False,
            "ticket_id": None,
        }

    def route_after_triage(state: SupportState) -> Literal["agent", "handoff"]:
        if state["intent"] == "human_request":
            return "handoff"
        if state["sentiment"] == "angry" and state["priority"] == "urgent":
            return "handoff"
        return "agent"

    def agent(state: SupportState, config: RunnableConfig) -> dict:
        customer_id = config.get("configurable", {}).get("customer_id")
        customer = repo.get_customer(customer_id) if customer_id else None
        system = SystemMessage(
            SYSTEM_PROMPT.format(
                company=settings.company_name,
                customer=f"{customer.name} ({customer.customer_id}, {customer.plan} plan)"
                if customer
                else "not signed in",
                intent=state.get("intent", "other"),
                sentiment=state.get("sentiment", "neutral"),
                priority=state.get("priority", "normal"),
                today=utcnow().date().isoformat(),
            )
        )
        # Bound the context window; start_on="human" keeps tool-call/result pairs intact.
        history = trim_messages(
            state["messages"],
            max_tokens=settings.max_history_messages,
            token_counter=len,
            strategy="last",
            start_on="human",
            include_system=False,
        )
        response = llm_with_tools.invoke([system, *history], config)
        iterations = state.get("tool_iterations", 0) + (1 if response.tool_calls else 0)
        return {"messages": [response], "tool_iterations": iterations}

    def route_after_agent(state: SupportState) -> Literal["tools", "handoff", "__end__"]:
        last = state["messages"][-1]
        if isinstance(last, AIMessage) and last.tool_calls:
            if state.get("tool_iterations", 0) > settings.max_tool_iterations:
                return "handoff"
            return "tools"
        return END

    def handoff(state: SupportState, config: RunnableConfig) -> dict:
        configurable = config.get("configurable", {})
        messages: list = []
        last = state["messages"][-1]
        # Close any dangling tool calls so the stored history stays valid for the next turn.
        if isinstance(last, AIMessage) and last.tool_calls:
            messages.extend(
                ToolMessage(content=SKIPPED_TOOL_RESULT, tool_call_id=call["id"], name=call["name"])
                for call in last.tool_calls
            )
        reason = (
            "Customer requested a human agent"
            if state.get("intent") == "human_request"
            else "Automatic escalation from AI agent"
        )
        priority = state.get("priority", "normal")
        ticket = open_ticket(
            repo,
            subject=reason,
            summary=state.get("summary") or _latest_human_text(state),
            category=state.get("intent", "general"),
            priority=TicketPriority(priority),
            session_id=configurable.get("session_id"),
            customer_id=configurable.get("customer_id"),
        )
        messages.append(
            AIMessage(
                content=(
                    f"I've passed this to our {ticket.assigned_team.replace('-', ' ')} team "
                    f"(ticket {ticket.ticket_id}). A specialist will reply within 2 business hours, "
                    f"and you won't need to repeat anything: they'll see this conversation."
                )
            )
        )
        return {"messages": messages, "escalated": True, "ticket_id": ticket.ticket_id}

    graph = StateGraph(SupportState)
    graph.add_node("triage", triage)
    graph.add_node("agent", agent)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors=True))
    graph.add_node("handoff", handoff)

    graph.add_edge(START, "triage")
    graph.add_conditional_edges("triage", route_after_triage, ["agent", "handoff"])
    graph.add_conditional_edges("agent", route_after_agent, ["tools", "handoff", END])
    graph.add_edge("tools", "agent")
    graph.add_edge("handoff", END)
    return graph.compile()
