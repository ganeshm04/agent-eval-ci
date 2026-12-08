import asyncio
import operator
import os
from typing import Annotated, Any, Literal
from typing_extensions import TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field


class OrchestratorState(TypedDict):
    ticket: dict[str, Any]
    classification: str
    classification_reason: str
    retrieved_passages: list[str]
    proposed_action: dict[str, Any] | None
    approval_decision: str | None
    budget_used: float
    nodes_executed: Annotated[list[str], operator.add]
    final_response: str
    status: str


class ClassificationResult(BaseModel):
    route: Literal["retrieve", "propose_action", "escalate"] = Field(
        description="retrieve for FAQ/policy questions, propose_action for refunds/order edits, escalate for anger/legal/abuse/unsupported issues"
    )
    reason: str = Field(description="Short one-sentence justification for this route")


def _extract_text(content: Any) -> str:
    """Normalize string or Gemini content-block list outputs to plain text."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b["text"] if isinstance(b, dict) and "text" in b else str(b)
            for b in content
        ]
        return "".join(parts)
    return str(content)


def _get_llm() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(
        model=os.getenv("LLM_MODEL", "gemini-3.5-flash-lite"),
    )


async def classify(state: OrchestratorState) -> dict[str, Any]:
    """Classify the incoming ticket into retrieve, propose_action, or escalate."""
    ticket = state["ticket"]
    structured = _get_llm().with_structured_output(ClassificationResult)
    result = await structured.ainvoke(
        [
            SystemMessage(
                content=(
                    "You triage customer support tickets for an electronics store. "
                    "Choose 'retrieve' for policy or product questions, "
                    "'propose_action' for refund or order change requests, "
                    "and 'escalate' for legal threats, safety issues, or severe complaints."
                )
            ),
            HumanMessage(
                content=f"Subject: {ticket['subject']}\nBody: {ticket['body']}"
            ),
        ]
    )
    return {
        "classification": result.route,
        "classification_reason": result.reason,
        "nodes_executed": ["classify"],
    }


async def respond(state: OrchestratorState) -> dict[str, Any]:
    """Draft a provisional support response (supports optional delay for crash drills)."""
    delay = float(os.getenv("RESPOND_DELAY_SEC", "0"))
    if delay > 0:
        await asyncio.sleep(delay)

    ticket = state["ticket"]
    msg = await _get_llm().ainvoke(
        [
            SystemMessage(
                content="Write a concise, polite 2-sentence support reply acknowledging the ticket route."
            ),
            HumanMessage(
                content=(
                    f"Subject: {ticket['subject']}\n"
                    f"Body: {ticket['body']}\n"
                    f"Route: {state['classification']} ({state['classification_reason']})"
                )
            ),
        ]
    )
    return {
        "final_response": _extract_text(msg.content),
        "status": "resolved",
        "nodes_executed": ["respond"],
    }


async def escalate(state: OrchestratorState) -> dict[str, Any]:
    """Escalate the ticket to human support."""
    return {
        "final_response": f"Escalated to human specialist: {state['classification_reason']}",
        "status": "escalated",
        "nodes_executed": ["escalate"],
    }


def route_after_classify(state: OrchestratorState) -> Literal["respond", "escalate"]:
    """Route escalated tickets to escalate; all other routes to respond in Day 3 skeleton."""
    if state["classification"] == "escalate":
        return "escalate"
    return "respond"


def build_graph(checkpointer=None):
    """Compile the Day 3 orchestrator StateGraph with an optional checkpointer."""
    builder = StateGraph(OrchestratorState)
    builder.add_node("classify", classify)
    builder.add_node("respond", respond)
    builder.add_node("escalate", escalate)

    builder.add_edge(START, "classify")
    builder.add_conditional_edges(
        "classify",
        route_after_classify,
        {"respond": "respond", "escalate": "escalate"},
    )
    builder.add_edge("respond", END)
    builder.add_edge("escalate", END)
    return builder.compile(checkpointer=checkpointer)